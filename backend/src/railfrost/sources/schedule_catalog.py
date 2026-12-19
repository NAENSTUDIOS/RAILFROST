"""Evidence-gated passenger schedule catalog built from validated static GTFS."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from railfrost.network.models import (
    RailwayDataStatus,
    gtfs_service_time_to_local_datetime,
)
from railfrost.sources.gtfs_static import GtfsStaticFeed


def _aware_utc_timestamp(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Authorization review timestamp is required.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Authorization review timestamp must be ISO-8601.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Authorization review timestamp must include a timezone.")
    return parsed.astimezone().isoformat()


def _gtfs_time_string(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds_part = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds_part:02d}"


def _local_time(
    service_date: str,
    seconds: int | None,
    timezone_name: str,
) -> str | None:
    raw = _gtfs_time_string(seconds)
    if raw is None:
        return None
    value = gtfs_service_time_to_local_datetime(
        service_date,
        raw,
        timezone_name,
    )
    return value.isoformat()


@dataclass(frozen=True, slots=True)
class ScheduleAuthorization:
    """Explicit operator-reviewed authorization record for a schedule source."""

    status: str = RailwayDataStatus.UNVERIFIED.value
    evidence_reference: str | None = None
    reviewed_at_utc: str | None = None

    def __post_init__(self) -> None:
        allowed = {
            RailwayDataStatus.VERIFIED.value,
            RailwayDataStatus.UNVERIFIED.value,
            RailwayDataStatus.REVIEW_REQUIRED.value,
            RailwayDataStatus.UNAVAILABLE.value,
        }
        if self.status not in allowed:
            raise ValueError("Unsupported schedule authorization status.")

        if self.status == RailwayDataStatus.VERIFIED.value:
            if not isinstance(self.evidence_reference, str) or not self.evidence_reference.strip():
                raise ValueError("VERIFIED schedule authorization requires an evidence reference.")
            normalized = _aware_utc_timestamp(self.reviewed_at_utc or "")
            object.__setattr__(self, "reviewed_at_utc", normalized)


@dataclass(frozen=True, slots=True)
class GtfsScheduleCatalog:
    """Search and lookup facade over one validated GTFS feed.

    The catalog never treats a static timetable as live running information.
    Passenger publication is disabled unless source authorization is VERIFIED.
    """

    feed: GtfsStaticFeed
    authorization: ScheduleAuthorization = ScheduleAuthorization()

    @property
    def is_publishable(self) -> bool:
        return self.authorization.status == RailwayDataStatus.VERIFIED.value

    def _trip_record(self, trip_id: str, service_date: str) -> dict[str, Any]:
        instance = self.feed.create_trip_instance(trip_id, service_date)
        trip = self.feed.trips[trip_id]
        route = self.feed.routes[trip.route_id]
        agency = self.feed.agencies[route.route.agency_id]

        stop_records: list[dict[str, Any]] = []
        for stop_time in self.feed.stop_times[trip_id]:
            stop = self.feed.stops[stop_time.stop_id]
            stop_records.append({
                "stop_id": stop.stop_id,
                "stop_name": stop.stop_name,
                "stop_sequence": stop_time.stop_sequence,
                "arrival_time": _gtfs_time_string(stop_time.arrival_seconds),
                "departure_time": _gtfs_time_string(stop_time.departure_seconds),
                "arrival_at": _local_time(
                    service_date, stop_time.arrival_seconds, agency.timezone
                ),
                "departure_at": _local_time(
                    service_date, stop_time.departure_seconds, agency.timezone
                ),
                "latitude": stop.latitude,
                "longitude": stop.longitude,
                "gtfs_wheelchair_boarding": stop.wheelchair_boarding,
            })

        first_stop = stop_records[0]
        last_stop = stop_records[-1]
        return {
            "trip_instance_id": instance.trip_instance_id,
            "trip_id": trip.trip_id,
            "service_id": trip.service_id,
            "route_id": trip.route_id,
            "route_name": route.route.route_name,
            "route_short_name": route.short_name,
            "route_long_name": route.long_name,
            "agency_id": agency.agency_id,
            "agency_name": agency.agency_name,
            "headsign": trip.headsign,
            "direction_id": trip.direction_id,
            "service_date": service_date,
            "timezone": agency.timezone,
            "origin_stop_id": first_stop["stop_id"],
            "origin_stop_name": first_stop["stop_name"],
            "destination_stop_id": last_stop["stop_id"],
            "destination_stop_name": last_stop["stop_name"],
            "schedule_status": RailwayDataStatus.SCHEDULED.value,
            "realtime_status": RailwayDataStatus.UNAVAILABLE.value,
            "data_mode": "STATIC_SCHEDULE",
            "source_id": self.feed.source_id,
            "source_name": self.feed.source_name,
            "schedule_version": self.feed.schedule_version,
            "archive_sha256": self.feed.archive_sha256,
            "license_reference": self.feed.license_reference,
            "attribution": self.feed.attribution,
            "authorization_status": self.authorization.status,
            "authorization_evidence_reference": self.authorization.evidence_reference,
            "authorization_reviewed_at_utc": self.authorization.reviewed_at_utc,
            "stops": stop_records,
        }

    def search_services(
        self,
        *,
        service_date: str,
        origin_stop_id: str | None = None,
        destination_stop_id: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        if not self.is_publishable:
            return {
                "services": [],
                "data_mode": "UNAVAILABLE",
                "availability_status": "UNAVAILABLE",
                "source_status": self.authorization.status,
                "message": "Schedule publication is blocked pending verified source authorization.",
            }

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100.")

        results: list[dict[str, Any]] = []
        for trip_id in self.feed.trips:
            try:
                record = self._trip_record(trip_id, service_date)
            except ValueError as exc:
                # Inactive service dates are expected during calendar filtering.
                if "not active on" in str(exc):
                    continue
                raise

            stop_ids = [stop["stop_id"] for stop in record["stops"]]
            if origin_stop_id is not None and origin_stop_id not in stop_ids:
                continue
            if destination_stop_id is not None and destination_stop_id not in stop_ids:
                continue

            if origin_stop_id is not None and destination_stop_id is not None:
                origin_positions = [
                    i for i, stop_id in enumerate(stop_ids) if stop_id == origin_stop_id
                ]
                destination_positions = [
                    i for i, stop_id in enumerate(stop_ids) if stop_id == destination_stop_id
                ]
                if not any(origin < destination
                           for origin in origin_positions
                           for destination in destination_positions):
                    continue

            results.append(record)
            if len(results) >= limit:
                break

        results.sort(
            key=lambda item: (
                next(
                    (stop["departure_at"] for stop in item["stops"]
                     if stop["stop_id"] == (origin_stop_id or item["origin_stop_id"])
                     and stop["departure_at"] is not None),
                    "",
                ),
                item["trip_instance_id"],
            )
        )
        return {
            "services": results,
            "data_mode": "STATIC_SCHEDULE",
            "availability_status": "SCHEDULED",
            "source_status": self.authorization.status,
            "source_id": self.feed.source_id,
            "source_name": self.feed.source_name,
            "schedule_version": self.feed.schedule_version,
            "realtime_status": "UNAVAILABLE",
            "result_count": len(results),
        }

    def lookup_trip_instance(
        self,
        trip_instance_id: str,
        service_date: str,
    ) -> Mapping[str, Any] | None:
        if not self.is_publishable:
            return None

        for trip_id in self.feed.trips:
            try:
                record = self._trip_record(trip_id, service_date)
            except ValueError as exc:
                if "not active on" in str(exc):
                    continue
                raise
            if record["trip_instance_id"] == trip_instance_id:
                return record
        return None
