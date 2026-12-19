"""Deterministic date-specific timetable generation from synthetic seed data."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from railfrost.network.models import ScheduledTrip, StopTime, TripInstance


class SyntheticTimetableError(ValueError):
    """Raised when synthetic timetable input violates its data contract."""


@dataclass(frozen=True, slots=True)
class SyntheticTimetable:
    """Generated date-specific timetable and its auditable provenance."""

    data_mode: str
    corridor_id: str
    dataset_version: str
    source_id: str
    source_timestamp_utc: str
    generated_source_id: str
    schedule_version: str
    service_date: str
    timezone: str
    generated_at_utc: str
    evaluated_at_utc: str
    freshness_status: str
    trips: tuple[ScheduledTrip, ...]
    stop_times: tuple[StopTime, ...]
    trip_instances: tuple[TripInstance, ...]

    def stop_times_for_trip(self, trip_id: str) -> tuple[StopTime, ...]:
        """Return this trip's stop times in sequence order."""
        return tuple(
            sorted(
                (item for item in self.stop_times if item.trip_id == trip_id),
                key=lambda item: item.stop_sequence,
            )
        )

    def provenance(self) -> dict[str, Any]:
        """Return the schedule-level provenance fields for API/evidence use."""
        return {
            "data_mode": self.data_mode,
            "corridor_id": self.corridor_id,
            "dataset_version": self.dataset_version,
            "source_id": self.source_id,
            "source_timestamp_utc": self.source_timestamp_utc,
            "generated_source_id": self.generated_source_id,
            "schedule_version": self.schedule_version,
            "service_date": self.service_date,
            "timezone": self.timezone,
            "generated_at_utc": self.generated_at_utc,
            "evaluated_at_utc": self.evaluated_at_utc,
            "freshness_status": self.freshness_status,
        }


def _parse_utc(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise SyntheticTimetableError(f"{field_name} must be a UTC ISO-8601 string.")

    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SyntheticTimetableError(
            f"{field_name} is not a valid ISO-8601 timestamp."
        ) from exc

    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise SyntheticTimetableError(f"{field_name} must explicitly use UTC.")

    return parsed.astimezone(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def _identifier_fragment(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SyntheticTimetableError(f"{field_name} is required.")

    fragment = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-_").upper()
    if not fragment:
        raise SyntheticTimetableError(f"{field_name} is not a valid identifier.")

    return fragment[:40]


def _parse_service_date(value: str) -> date:
    if not isinstance(value, str):
        raise SyntheticTimetableError("service_date must be YYYY-MM-DD.")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise SyntheticTimetableError("service_date must be YYYY-MM-DD.") from exc
    if parsed.isoformat() != value:
        raise SyntheticTimetableError("service_date must be canonical YYYY-MM-DD.")
    return parsed


def _local_seconds(
    value: datetime,
    target_midnight: datetime,
    shift: timedelta,
    zone: ZoneInfo,
) -> int:
    shifted = value.astimezone(zone) + shift
    seconds = int((shifted - target_midnight).total_seconds())
    if seconds < 0:
        raise SyntheticTimetableError("Generated stop time precedes service date.")
    return seconds


def generate_synthetic_timetable(
    services_document: Mapping[str, Any],
    service_date: str,
    *,
    generated_at_utc: str,
    evaluated_at_utc: str | None = None,
    timezone_name: str = "Asia/Kolkata",
    schedule_version: str = "synthetic-timetable-v1",
    freshness_max_age_minutes: int = 30,
) -> SyntheticTimetable:
    """Generate deterministic stop times and trip instances for one service date.

    The seed timetable's local clock times are shifted to the requested date.
    The source fixture remains unchanged and is retained in provenance.
    No external timetable, operational feed, or passenger data is accessed.
    """

    if not isinstance(services_document, Mapping):
        raise SyntheticTimetableError("services_document must be a mapping.")

    data_mode = services_document.get("data_mode")
    if data_mode not in {"DEMO_DATA", "SYNTHETIC"}:
        raise SyntheticTimetableError(
            "Only DEMO_DATA or SYNTHETIC timetable sources are accepted."
        )

    target_date = _parse_service_date(service_date)
    generated_at = _parse_utc(generated_at_utc, "generated_at_utc")
    evaluated_at = _parse_utc(
        evaluated_at_utc if evaluated_at_utc is not None else generated_at_utc,
        "evaluated_at_utc",
    )

    if evaluated_at < generated_at:
        raise SyntheticTimetableError(
            "evaluated_at_utc cannot precede generated_at_utc."
        )
    if (
        isinstance(freshness_max_age_minutes, bool)
        or not isinstance(freshness_max_age_minutes, int)
        or freshness_max_age_minutes < 1
    ):
        raise SyntheticTimetableError(
            "freshness_max_age_minutes must be a positive integer."
        )
    if not isinstance(schedule_version, str) or not schedule_version.strip():
        raise SyntheticTimetableError("schedule_version is required.")

    try:
        zone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, TypeError) as exc:
        raise SyntheticTimetableError(
            f"Unknown IANA timezone: {timezone_name!r}."
        ) from exc

    source_id = services_document.get("source_id")
    source_timestamp = _parse_utc(
        services_document.get("source_timestamp"), "source_timestamp"
    )
    dataset_version = services_document.get("dataset_version")
    corridor_id = services_document.get("corridor_id")

    source_fragment = _identifier_fragment(dataset_version, "dataset_version")
    generated_source_id = f"SYNTHETIC_{source_fragment}_SCHEDULE"
    route_id = f"ROUTE-{source_fragment}"

    if not isinstance(source_id, str) or not source_id.strip():
        raise SyntheticTimetableError("source_id is required.")
    if not isinstance(dataset_version, str) or not dataset_version.strip():
        raise SyntheticTimetableError("dataset_version is required.")
    if not isinstance(corridor_id, str) or not corridor_id.strip():
        raise SyntheticTimetableError("corridor_id is required.")

    age_minutes = (evaluated_at - generated_at).total_seconds() / 60
    freshness_status = (
        "FRESH" if age_minutes <= freshness_max_age_minutes else "STALE"
    )
    trip_status = "SCHEDULED" if freshness_status == "FRESH" else "STALE"

    services = services_document.get("services")
    if not isinstance(services, list) or not services:
        raise SyntheticTimetableError("services must be a non-empty list.")

    seen_service_ids: set[str] = set()
    trips: list[ScheduledTrip] = []
    stop_times: list[StopTime] = []
    trip_instances: list[TripInstance] = []

    target_midnight = datetime.combine(
        target_date, time.min, tzinfo=zone
    )

    for service in services:
        if not isinstance(service, Mapping):
            raise SyntheticTimetableError("Every service must be an object.")

        service_id = service.get("service_id")
        if not isinstance(service_id, str) or not service_id.strip():
            raise SyntheticTimetableError("Every service needs a service_id.")
        if service_id in seen_service_ids:
            raise SyntheticTimetableError(f"Duplicate service_id: {service_id}.")
        seen_service_ids.add(service_id)

        raw_legs = service.get("legs")
        if not isinstance(raw_legs, list) or not raw_legs:
            raise SyntheticTimetableError(
                f"Service {service_id} must contain at least one leg."
            )

        parsed_legs: list[dict[str, Any]] = []
        for raw_leg in raw_legs:
            if not isinstance(raw_leg, Mapping):
                raise SyntheticTimetableError(
                    f"Service {service_id} contains a malformed leg."
                )

            leg_index = raw_leg.get("leg_index")
            if isinstance(leg_index, bool) or not isinstance(leg_index, int):
                raise SyntheticTimetableError(
                    f"Service {service_id} has an invalid leg_index."
                )

            from_station = raw_leg.get("from_station_id")
            to_station = raw_leg.get("to_station_id")
            if (
                not isinstance(from_station, str)
                or not from_station.strip()
                or not isinstance(to_station, str)
                or not to_station.strip()
                or from_station == to_station
            ):
                raise SyntheticTimetableError(
                    f"Service {service_id} has invalid leg station IDs."
                )

            departure = _parse_utc(
                raw_leg.get("scheduled_departure_utc"),
                f"{service_id}.leg[{leg_index}].scheduled_departure_utc",
            )
            arrival = _parse_utc(
                raw_leg.get("scheduled_arrival_utc"),
                f"{service_id}.leg[{leg_index}].scheduled_arrival_utc",
            )
            if arrival <= departure:
                raise SyntheticTimetableError(
                    f"Service {service_id} has arrival before departure."
                )

            dwell = raw_leg.get("scheduled_dwell_minutes", 0)
            if (
                isinstance(dwell, bool)
                or not isinstance(dwell, int)
                or dwell < 0
            ):
                raise SyntheticTimetableError(
                    f"Service {service_id} has invalid scheduled dwell."
                )

            parsed_legs.append(
                {
                    "leg_index": leg_index,
                    "from_station_id": from_station,
                    "to_station_id": to_station,
                    "departure": departure,
                    "arrival": arrival,
                    "dwell": dwell,
                }
            )

        parsed_legs.sort(key=lambda item: item["leg_index"])
        expected_indices = list(range(len(parsed_legs)))
        actual_indices = [item["leg_index"] for item in parsed_legs]
        if actual_indices != expected_indices:
            raise SyntheticTimetableError(
                f"Service {service_id} leg indices must be contiguous from zero."
            )

        for index in range(1, len(parsed_legs)):
            previous = parsed_legs[index - 1]
            current = parsed_legs[index]

            if current["from_station_id"] != previous["to_station_id"]:
                raise SyntheticTimetableError(
                    f"Service {service_id} has a disconnected route between legs."
                )

            gap_minutes = (
                current["departure"] - previous["arrival"]
            ).total_seconds() / 60

            if gap_minutes < previous["dwell"]:
                raise SyntheticTimetableError(
                    f"Service {service_id} violates its scheduled dwell constraint."
                )

        source_anchor_local = parsed_legs[0]["departure"].astimezone(zone)
        source_midnight = datetime.combine(
            source_anchor_local.date(), time.min, tzinfo=zone
        )
        shift = target_midnight - source_midnight

        # One stop at each leg origin, followed by the terminal destination.
        station_ids = [parsed_legs[0]["from_station_id"]]
        station_ids.extend(leg["to_station_id"] for leg in parsed_legs)

        arrivals: list[datetime | None] = [None]
        arrivals.extend(leg["arrival"] for leg in parsed_legs)

        departures: list[datetime | None] = [
            leg["departure"] for leg in parsed_legs
        ]
        departures.append(None)

        trip_stop_times: list[StopTime] = []
        for sequence, station_id in enumerate(station_ids, start=1):
            arrival_utc = arrivals[sequence - 1]
            departure_utc = departures[sequence - 1]

            arrival_seconds = (
                _local_seconds(
                    arrival_utc, target_midnight, shift, zone
                )
                if arrival_utc is not None
                else None
            )
            departure_seconds = (
                _local_seconds(
                    departure_utc, target_midnight, shift, zone
                )
                if departure_utc is not None
                else None
            )

            stop_time = StopTime(
                stop_time_id=f"ST-{service_id}-{sequence:03d}",
                trip_id=service_id,
                stop_id=station_id,
                stop_sequence=sequence,
                arrival_seconds=arrival_seconds,
                departure_seconds=departure_seconds,
            )
            trip_stop_times.append(stop_time)

        trip = ScheduledTrip(
            trip_id=service_id,
            service_id=service_id,
            route_id=route_id,
            source_id=generated_source_id,
            headsign=station_ids[-1],
        )

        instance = TripInstance.create(
            trip_id=service_id,
            service_id=service_id,
            service_date=target_date.isoformat(),
            source_id=generated_source_id,
            schedule_version=schedule_version,
            timezone=timezone_name,
            stop_time_ids=tuple(item.stop_time_id for item in trip_stop_times),
            status=trip_status,
        )

        trips.append(trip)
        stop_times.extend(trip_stop_times)
        trip_instances.append(instance)

    return SyntheticTimetable(
        data_mode=str(data_mode),
        corridor_id=corridor_id,
        dataset_version=dataset_version,
        source_id=source_id,
        source_timestamp_utc=_iso_utc(source_timestamp),
        generated_source_id=generated_source_id,
        schedule_version=schedule_version,
        service_date=target_date.isoformat(),
        timezone=timezone_name,
        generated_at_utc=_iso_utc(generated_at),
        evaluated_at_utc=_iso_utc(evaluated_at),
        freshness_status=freshness_status,
        trips=tuple(trips),
        stop_times=tuple(stop_times),
        trip_instances=tuple(trip_instances),
    )


def generate_synthetic_disruption_scenario(
    *,
    scenario_seed: str,
    service_date: str,
    corridor_id: str,
    disruption_types: list[str] | tuple[str, ...],
    severity: str = "MODERATE",
    dataset_version: str = "demo-corridor-v1",
) -> dict[str, Any]:
    """Generate a deterministic, extensible synthetic disruption scenario.

    Supports ordinary, compound, cascading, and rare scenarios with no fixed
    maximum template count.
    """
    import hashlib

    clean_seed = _identifier_fragment(scenario_seed, "scenario_seed")
    parsed_date = _parse_service_date(service_date)
    clean_corridor = _identifier_fragment(corridor_id, "corridor_id")
    types = [str(t).strip().upper() for t in disruption_types if str(t).strip()]
    if not types:
        raise SyntheticTimetableError("At least one disruption_type is required.")
    clean_severity = str(severity).strip().upper()
    if clean_severity not in {"LOW", "MODERATE", "HIGH", "SEVERE", "CASCADING"}:
        raise SyntheticTimetableError(f"Unsupported severity '{severity}'.")

    digest = hashlib.sha256(
        f"{clean_seed}|{parsed_date.isoformat()}|{clean_corridor}|{'+'.join(types)}|{clean_severity}".encode("utf-8")
    ).hexdigest()
    delay_minutes = 5 + (int(digest[:4], 16) % 55)
    visibility_m = max(50, 1000 - (int(digest[4:8], 16) % 900))
    platform_hold_minutes = 2 + (int(digest[8:10], 16) % 18)

    return {
        "scenario_id": f"SYNTHETIC_SCENARIO_{digest[:12].upper()}",
        "scenario_seed": clean_seed,
        "service_date": parsed_date.isoformat(),
        "corridor_id": clean_corridor,
        "disruption_types": types,
        "is_compound": len(types) > 1,
        "severity": clean_severity,
        "estimated_delay_minutes": delay_minutes,
        "visibility_meters": visibility_m,
        "platform_hold_minutes": platform_hold_minutes,
        "data_mode": "SYNTHETIC",
        "source_id": f"SYNTHETIC_DISRUPTION_GEN_{dataset_version.upper().replace('-', '_')}",
        "dataset_version": dataset_version,
        "synthetic_disclosure": (
            "Deterministic synthetic railway disruption scenario. "
            "No real operational feeds or live railway incidents are used."
        ),
    }
