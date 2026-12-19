"""Validated, local-only static GTFS ingestion for RAILFROST.

This adapter does not download feeds, infer live status, or perform AWS writes.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import hashlib
import io
from pathlib import Path
import re
import stat
import zipfile
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from railfrost.network.models import (
    RailwayAgency,
    RailwayRoute,
    RailwayDataStatus,
    ScheduledTrip,
    ServiceCalendar,
    ServiceCalendarException,
    StopTime,
    TripInstance,
    validate_trip_instance,
    parse_gtfs_time_seconds,
)


_DATE_RE = re.compile(r"^\d{8}$")
_REQUIRED_COLUMNS = {
    "agency.txt": {"agency_name", "agency_timezone"},
    "stops.txt": {"stop_id", "stop_name"},
    "routes.txt": {"route_id", "route_type"},
    "trips.txt": {"route_id", "service_id", "trip_id"},
    "stop_times.txt": {
        "trip_id", "stop_sequence", "stop_id",
        "arrival_time", "departure_time",
    },
    "calendar.txt": {
        "service_id", "monday", "tuesday", "wednesday",
        "thursday", "friday", "saturday", "sunday",
        "start_date", "end_date",
    },
    "calendar_dates.txt": {"service_id", "date", "exception_type"},
}


def _required(row: dict[str, str], name: str, table: str) -> str:
    value = (row.get(name) or "").strip()
    if not value:
        raise ValueError(f"{table}: required field {name!r} is empty.")
    return value


def _integer(value: str | None, field: str, table: str) -> int:
    raw = (value or "").strip()
    if not raw or not raw.isdigit():
        raise ValueError(f"{table}: {field} must be a non-negative integer.")
    return int(raw)


def _optional_integer(
    value: str | None,
    field: str,
    table: str,
    default: int | None = None,
) -> int | None:
    raw = (value or "").strip()
    if not raw:
        return default
    if not raw.isdigit():
        raise ValueError(f"{table}: {field} must be a non-negative integer.")
    return int(raw)


def _date(value: str, table: str, field: str) -> str:
    if not _DATE_RE.fullmatch(value):
        raise ValueError(f"{table}: {field} must use YYYYMMDD.")
    try:
        parsed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError as exc:
        raise ValueError(f"{table}: invalid {field}: {value}") from exc
    return parsed.isoformat()


def _timezone(value: str, table: str) -> None:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"{table}: invalid IANA timezone {value!r}.") from exc


def _table_rows(
    archive: zipfile.ZipFile,
    filename: str,
    required_columns: set[str],
    *,
    max_rows: int,
) -> list[dict[str, str]]:
    try:
        with archive.open(filename, "r") as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
            reader = csv.DictReader(text, strict=True)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)):
                raise ValueError(f"{filename}: duplicate CSV column names.")
            missing = required_columns - set(fields)
            if missing:
                raise ValueError(
                    f"{filename}: missing required columns: {sorted(missing)}"
                )
            rows: list[dict[str, str]] = []
            for row in reader:
                if len(rows) >= max_rows:
                    raise ValueError(f"{filename}: row limit exceeded.")
                if row is None:
                    continue
                normalized = {
                    key: (value or "").strip()
                    for key, value in row.items()
                    if key is not None
                }
                if not any(normalized.values()):
                    continue
                rows.append(normalized)
            return rows
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"{filename}: invalid UTF-8 or CSV structure.") from exc


@dataclass(frozen=True, slots=True)
class GtfsStop:
    stop_id: str
    stop_name: str
    latitude: float | None
    longitude: float | None
    location_type: int
    parent_station: str | None
    timezone: str | None
    wheelchair_boarding: int


@dataclass(frozen=True, slots=True)
class GtfsRoute:
    route: RailwayRoute
    short_name: str | None
    long_name: str | None
    route_type: int


@dataclass(frozen=True, slots=True)
class GtfsStaticFeed:
    source_id: str
    source_name: str
    license_reference: str
    attribution: str
    archive_sha256: str
    schedule_version: str
    agencies: dict[str, RailwayAgency]
    routes: dict[str, GtfsRoute]
    stops: dict[str, GtfsStop]
    calendars: dict[str, ServiceCalendar]
    trips: dict[str, ScheduledTrip]
    stop_times: dict[str, tuple[StopTime, ...]]
    status: str = RailwayDataStatus.SCHEDULED.value
    data_mode: str = "STATIC_SCHEDULE"

    def create_trip_instance(
        self, trip_id: str, service_date: str
    ) -> TripInstance:
        trip = self.trips.get(trip_id)
        if trip is None:
            raise ValueError(f"Unknown GTFS trip_id: {trip_id}")

        calendar = self.calendars.get(trip.service_id)
        if calendar is None or not calendar.is_active_on(service_date):
            raise ValueError(
                f"GTFS service {trip.service_id} is not active on {service_date}."
            )

        route = self.routes[trip.route_id]
        agency = self.agencies[route.route.agency_id]
        stops = self.stop_times[trip_id]

        instance = TripInstance.create(
            trip_id=trip.trip_id,
            service_id=trip.service_id,
            service_date=service_date,
            source_id=self.source_id,
            schedule_version=self.schedule_version,
            timezone=agency.timezone,
            stop_time_ids=tuple(
                item.stop_time_id for item in stops
            ),
            status=RailwayDataStatus.SCHEDULED.value,
        )
        validate_trip_instance(instance, trip, stops)
        return instance


def parse_gtfs_archive(
    archive_path: str | Path,
    *,
    source_id: str,
    source_name: str,
    license_reference: str,
    attribution: str,
    max_archive_bytes: int = 100 * 1024 * 1024,
    max_uncompressed_bytes: int = 500 * 1024 * 1024,
    max_rows_per_table: int = 1_000_000,
) -> GtfsStaticFeed:
    """Read and validate a local GTFS ZIP without extracting files or using AWS.

    Caller must establish and record the provider's current access and reuse terms.
    Passing a license_reference does not itself establish authorization.
    """
    for name, value in (
        ("source_id", source_id),
        ("source_name", source_name),
        ("license_reference", license_reference),
        ("attribution", attribution),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be explicitly provided.")

    path = Path(archive_path)
    if not path.is_file():
        raise ValueError("GTFS archive does not exist as a regular file.")
    if path.stat().st_size > max_archive_bytes:
        raise ValueError("GTFS archive exceeds the configured size limit.")
    if not zipfile.is_zipfile(path):
        raise ValueError("GTFS input is not a valid ZIP archive.")

    archive_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > 128:
            raise ValueError("GTFS archive contains too many entries.")

        total_size = 0
        root_files: set[str] = set()
        for info in infos:
            if info.is_dir():
                continue
            if "\\" in info.filename or info.filename.startswith("/"):
                raise ValueError("GTFS archive contains an unsafe path.")
            parts = Path(info.filename).parts
            if any(part in {"", ".", ".."} for part in parts):
                raise ValueError("GTFS archive contains an unsafe path.")
            if len(parts) != 1:
                raise ValueError("GTFS tables must be in the ZIP root.")
            if (info.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
                raise ValueError("GTFS archive must not contain symbolic links.")
            total_size += info.file_size
            if total_size > max_uncompressed_bytes:
                raise ValueError("GTFS archive exceeds uncompressed-size limit.")
            if info.filename in root_files:
                raise ValueError(f"Duplicate archive entry: {info.filename}")
            root_files.add(info.filename)

        required_files = {
            "agency.txt", "stops.txt", "routes.txt",
            "trips.txt", "stop_times.txt",
        }
        missing_files = required_files - root_files
        if missing_files:
            raise ValueError(f"GTFS archive missing tables: {sorted(missing_files)}")
        if not ({"calendar.txt", "calendar_dates.txt"} & root_files):
            raise ValueError(
                "GTFS archive needs calendar.txt or calendar_dates.txt."
            )

        bad_file = archive.testzip()
        if bad_file is not None:
            raise ValueError(f"GTFS archive CRC validation failed: {bad_file}")

        def rows(name: str) -> list[dict[str, str]]:
            return _table_rows(
                archive,
                name,
                _REQUIRED_COLUMNS.get(name, set()),
                max_rows=max_rows_per_table,
            )

        # AGENCIES
        agency_rows = rows("agency.txt")
        if not agency_rows:
            raise ValueError("agency.txt must contain at least one agency.")

        agencies: dict[str, RailwayAgency] = {}
        for row in agency_rows:
            agency_id = (row.get("agency_id") or "").strip()
            if not agency_id:
                if len(agency_rows) != 1:
                    raise ValueError(
                        "agency_id is required when the feed has multiple agencies."
                    )
                agency_id = "default-agency"
            if agency_id in agencies:
                raise ValueError(f"Duplicate agency_id: {agency_id}")
            timezone_name = _required(row, "agency_timezone", "agency.txt")
            _timezone(timezone_name, "agency.txt")
            agencies[agency_id] = RailwayAgency(
                agency_id=agency_id,
                agency_name=_required(row, "agency_name", "agency.txt"),
                timezone=timezone_name,
                source_id=source_id,
            )

        # STOPS
        stop_rows = rows("stops.txt")
        stops: dict[str, GtfsStop] = {}
        for row in stop_rows:
            stop_id = _required(row, "stop_id", "stops.txt")
            if stop_id in stops:
                raise ValueError(f"Duplicate stop_id: {stop_id}")
            lat_raw = (row.get("stop_lat") or "").strip()
            lon_raw = (row.get("stop_lon") or "").strip()
            if bool(lat_raw) != bool(lon_raw):
                raise ValueError(
                    f"stops.txt: stop {stop_id} must provide both coordinates or neither."
                )
            lat = float(lat_raw) if lat_raw else None
            lon = float(lon_raw) if lon_raw else None
            if lat is not None and not (-90 <= lat <= 90):
                raise ValueError(f"Invalid latitude for stop {stop_id}.")
            if lon is not None and not (-180 <= lon <= 180):
                raise ValueError(f"Invalid longitude for stop {stop_id}.")

            location_type = _optional_integer(
                row.get("location_type"), "location_type", "stops.txt", 0
            )
            wheelchair = _optional_integer(
                row.get("wheelchair_boarding"),
                "wheelchair_boarding",
                "stops.txt",
                0,
            )
            if location_type not in {0, 1, 2, 3, 4}:
                raise ValueError(f"Invalid location_type for stop {stop_id}.")
            if wheelchair not in {0, 1, 2}:
                raise ValueError(f"Invalid wheelchair_boarding for stop {stop_id}.")

            parent = (row.get("parent_station") or "").strip() or None
            timezone_name = (row.get("stop_timezone") or "").strip() or None
            if timezone_name:
                _timezone(timezone_name, "stops.txt")

            stops[stop_id] = GtfsStop(
                stop_id=stop_id,
                stop_name=_required(row, "stop_name", "stops.txt"),
                latitude=lat,
                longitude=lon,
                location_type=location_type,
                parent_station=parent,
                timezone=timezone_name,
                wheelchair_boarding=wheelchair,
            )

        for stop in stops.values():
            if stop.parent_station:
                parent = stops.get(stop.parent_station)
                if parent is None:
                    raise ValueError(
                        f"Stop {stop.stop_id} references missing parent station."
                    )
                if parent.location_type != 1:
                    raise ValueError(
                        f"Parent {stop.parent_station} must be a station (location_type=1)."
                    )

        # ROUTES
        route_rows = rows("routes.txt")
        routes: dict[str, GtfsRoute] = {}
        for row in route_rows:
            route_id = _required(row, "route_id", "routes.txt")
            if route_id in routes:
                raise ValueError(f"Duplicate route_id: {route_id}")
            agency_id = (row.get("agency_id") or "").strip()
            if not agency_id:
                if len(agencies) != 1:
                    raise ValueError(
                        f"Route {route_id} must identify its agency."
                    )
                agency_id = next(iter(agencies))
            if agency_id not in agencies:
                raise ValueError(
                    f"Route {route_id} references missing agency {agency_id}."
                )
            short_name = (row.get("route_short_name") or "").strip() or None
            long_name = (row.get("route_long_name") or "").strip() or None
            if not short_name and not long_name:
                raise ValueError(f"Route {route_id} has no short or long name.")
            route_type = _integer(row.get("route_type"), "route_type", "routes.txt")
            routes[route_id] = GtfsRoute(
                route=RailwayRoute(
                    route_id=route_id,
                    agency_id=agency_id,
                    route_name=long_name or short_name or route_id,
                    source_id=source_id,
                    route_type=str(route_type),
                ),
                short_name=short_name,
                long_name=long_name,
                route_type=route_type,
            )

        # CALENDARS AND EXCEPTIONS
        calendars: dict[str, ServiceCalendar] = {}
        calendar_rows = rows("calendar.txt") if "calendar.txt" in root_files else []
        day_names = (
            "monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday",
        )
        for row in calendar_rows:
            service_id = _required(row, "service_id", "calendar.txt")
            if service_id in calendars:
                raise ValueError(f"Duplicate service_id in calendar.txt: {service_id}")
            day_values = []
            for day in day_names:
                value = _integer(row.get(day), day, "calendar.txt")
                if value not in {0, 1}:
                    raise ValueError(f"calendar.txt: {day} must be 0 or 1.")
                day_values.append(bool(value))
            calendars[service_id] = ServiceCalendar(
                service_id=service_id,
                start_date=_date(
                    _required(row, "start_date", "calendar.txt"),
                    "calendar.txt", "start_date",
                ),
                end_date=_date(
                    _required(row, "end_date", "calendar.txt"),
                    "calendar.txt", "end_date",
                ),
                monday=day_values[0],
                tuesday=day_values[1],
                wednesday=day_values[2],
                thursday=day_values[3],
                friday=day_values[4],
                saturday=day_values[5],
                sunday=day_values[6],
            )

        exceptions: dict[str, list[ServiceCalendarException]] = {}
        exception_rows = (
            rows("calendar_dates.txt")
            if "calendar_dates.txt" in root_files else []
        )
        seen_exception_dates: set[tuple[str, str]] = set()
        for row in exception_rows:
            service_id = _required(row, "service_id", "calendar_dates.txt")
            date_value = _date(
                _required(row, "date", "calendar_dates.txt"),
                "calendar_dates.txt", "date",
            )
            exception_type = _integer(
                row.get("exception_type"), "exception_type", "calendar_dates.txt"
            )
            if exception_type not in {1, 2}:
                raise ValueError("calendar_dates.txt exception_type must be 1 or 2.")
            key = (service_id, date_value)
            if key in seen_exception_dates:
                raise ValueError(f"Duplicate service-date exception: {key}")
            seen_exception_dates.add(key)
            exceptions.setdefault(service_id, []).append(
                ServiceCalendarException(
                    date_value,
                    "ADD" if exception_type == 1 else "REMOVE",
                )
            )

        for service_id, service_exceptions in exceptions.items():
            if service_id not in calendars:
                dates = [item.exception_date for item in service_exceptions]
                calendars[service_id] = ServiceCalendar(
                    service_id=service_id,
                    start_date=min(dates),
                    end_date=max(dates),
                    exceptions=tuple(service_exceptions),
                )
            else:
                base = calendars[service_id]
                calendars[service_id] = ServiceCalendar(
                    service_id=base.service_id,
                    start_date=base.start_date,
                    end_date=base.end_date,
                    monday=base.monday,
                    tuesday=base.tuesday,
                    wednesday=base.wednesday,
                    thursday=base.thursday,
                    friday=base.friday,
                    saturday=base.saturday,
                    sunday=base.sunday,
                    exceptions=base.exceptions + tuple(service_exceptions),
                )

        # TRIPS
        trip_rows = rows("trips.txt")
        trips: dict[str, ScheduledTrip] = {}
        for row in trip_rows:
            trip_id = _required(row, "trip_id", "trips.txt")
            if trip_id in trips:
                raise ValueError(f"Duplicate trip_id: {trip_id}")
            route_id = _required(row, "route_id", "trips.txt")
            service_id = _required(row, "service_id", "trips.txt")
            if route_id not in routes:
                raise ValueError(f"Trip {trip_id} references missing route {route_id}.")
            if service_id not in calendars:
                raise ValueError(
                    f"Trip {trip_id} references missing service calendar {service_id}."
                )
            direction = (row.get("direction_id") or "").strip() or None
            if direction is not None and direction not in {"0", "1"}:
                raise ValueError(f"Trip {trip_id} has invalid direction_id.")
            trips[trip_id] = ScheduledTrip(
                trip_id=trip_id,
                service_id=service_id,
                route_id=route_id,
                source_id=source_id,
                headsign=(row.get("trip_headsign") or "").strip() or None,
                direction_id=direction,
            )

        # STOP TIMES
        stop_time_rows = rows("stop_times.txt")
        grouped: dict[str, list[StopTime]] = {}
        seen_sequences: set[tuple[str, int]] = set()
        for row in stop_time_rows:
            trip_id = _required(row, "trip_id", "stop_times.txt")
            if trip_id not in trips:
                raise ValueError(
                    f"Stop time references missing trip {trip_id}."
                )
            stop_id = _required(row, "stop_id", "stop_times.txt")
            if stop_id not in stops:
                raise ValueError(
                    f"Trip {trip_id} references missing stop {stop_id}."
                )
            sequence = _integer(
                row.get("stop_sequence"), "stop_sequence", "stop_times.txt"
            )
            key = (trip_id, sequence)
            if key in seen_sequences:
                raise ValueError(f"Duplicate stop_sequence {key}.")
            seen_sequences.add(key)

            arrival_raw = (row.get("arrival_time") or "").strip()
            departure_raw = (row.get("departure_time") or "").strip()
            arrival = parse_gtfs_time_seconds(arrival_raw) if arrival_raw else None
            departure = (
                parse_gtfs_time_seconds(departure_raw) if departure_raw else None
            )
            if arrival is None and departure is None:
                raise ValueError(
                    f"Trip {trip_id}, sequence {sequence} has no usable time."
                )
            if (
                arrival is not None and departure is not None
                and departure < arrival
            ):
                raise ValueError(
                    f"Trip {trip_id}, sequence {sequence} departs before arrival."
                )
            pickup = _optional_integer(
                row.get("pickup_type"), "pickup_type", "stop_times.txt", 0
            )
            dropoff = _optional_integer(
                row.get("drop_off_type"), "drop_off_type", "stop_times.txt", 0
            )
            if pickup not in range(4) or dropoff not in range(4):
                raise ValueError("GTFS pickup/drop_off types must be 0..3.")

            grouped.setdefault(trip_id, []).append(
                StopTime(
                    stop_time_id=f"{trip_id}:{sequence}",
                    trip_id=trip_id,
                    stop_id=stop_id,
                    stop_sequence=sequence,
                    arrival_seconds=arrival,
                    departure_seconds=departure,
                    platform_id=None,
                    pickup_type=pickup,
                    drop_off_type=dropoff,
                )
            )

        normalized_stop_times: dict[str, tuple[StopTime, ...]] = {}
        for trip_id in trips:
            items = grouped.get(trip_id, [])
            if len(items) < 2:
                raise ValueError(
                    f"Trip {trip_id} must contain at least two stop times."
                )
            items.sort(key=lambda item: item.stop_sequence)
            sequence_values = [item.stop_sequence for item in items]
            if len(sequence_values) != len(set(sequence_values)):
                raise ValueError(f"Trip {trip_id} has duplicate stop sequences.")
            if sequence_values != sorted(sequence_values):
                raise ValueError(f"Trip {trip_id} stop sequences are not ordered.")

            previous = None
            for item in items:
                current = (
                    item.departure_seconds
                    if item.departure_seconds is not None
                    else item.arrival_seconds
                )
                if (
                    previous is not None
                    and item.arrival_seconds is not None
                    and item.arrival_seconds < previous
                ):
                    raise ValueError(
                        f"Trip {trip_id} has non-monotonic stop times."
                    )
                previous = current
            normalized_stop_times[trip_id] = tuple(items)

        return GtfsStaticFeed(
            source_id=source_id,
            source_name=source_name,
            license_reference=license_reference,
            attribution=attribution,
            archive_sha256=archive_hash,
            schedule_version=archive_hash,
            agencies=agencies,
            routes=routes,
            stops=stops,
            calendars=calendars,
            trips=trips,
            stop_times=normalized_stop_times,
        )
