"""Canonical railway network, rolling stock, freight, and timetable models."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class TrainClass(str, Enum):
    PASSENGER_EXPRESS = "PASSENGER_EXPRESS"
    PASSENGER_MEMU = "PASSENGER_MEMU"
    FREIGHT_CONTAINER = "FREIGHT_CONTAINER"
    FREIGHT_BULK = "FREIGHT_BULK"
    PARCEL_MIXED = "PARCEL_MIXED"
    ENGINEERING_WORK = "ENGINEERING_WORK"
    LIGHT_LOCO = "LIGHT_LOCO"
    SHUNTING_PILOT = "SHUNTING_PILOT"


class TrainRunState(str, Enum):
    SCHEDULED = "SCHEDULED"
    AT_ORIGIN = "AT_ORIGIN"
    IN_TRANSIT = "IN_TRANSIT"
    AT_STATION = "AT_STATION"
    HELD_FOR_CROSSING = "HELD_FOR_CROSSING"
    HELD_FOR_PRECEDENCE = "HELD_FOR_PRECEDENCE"
    HELD_AT_GATE = "HELD_AT_GATE"
    HELD_FOR_PLATFORM = "HELD_FOR_PLATFORM"
    DIVERTED = "DIVERTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class StationNode:
    station_id: str
    station_code: str
    station_name: str
    is_junction: bool = False
    has_goods_yard: bool = False
    has_freight_terminal: bool = False
    km_post: float = 0.0
    platforms: tuple[str, ...] = ()
    passing_loops: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TrackSegment:
    segment_id: str
    from_station_id: str
    to_station_id: str
    line_type: str  # SINGLE_LINE | DOUBLE_LINE | MULTI_LINE
    distance_km: float
    max_speed_kmph: int
    block_sections: tuple[str, ...] = ()
    level_crossings: tuple[str, ...] = ()


@dataclass(slots=True)
class BlockSection:
    block_id: str
    segment_id: str
    line_type: str  # SINGLE_LINE | DOUBLE_LINE
    direction: str  # BIDIRECTIONAL | UP | DOWN
    occupied_by_run_id: str | None = None
    reserved_by_run_id: str | None = None
    engineering_block_id: str | None = None


@dataclass(slots=True)
class PassingLoop:
    loop_id: str
    station_id: str
    length_meters: int
    occupied_by_run_id: str | None = None
    usable: bool = True


@dataclass(slots=True)
class PlatformResource:
    platform_id: str
    station_id: str
    occupied_by_run_id: str | None = None
    accessible_status: str = "UNKNOWN"  # VERIFIED | UNVERIFIED | UNKNOWN
    closed_for_maintenance: bool = False


@dataclass(slots=True)
class JunctionCrossover:
    crossover_id: str
    station_id: str
    from_line: str
    to_line: str
    locked_by_run_id: str | None = None


@dataclass(slots=True)
class LevelCrossing:
    crossing_id: str
    segment_id: str
    road_name: str
    gate_state: str = "CLOSED_LOCKED"  # CLOSED_LOCKED | OPEN_TO_ROAD | FAULT | UNKNOWN | STALE
    interlocking_status: str = "INTERLOCKED"
    last_updated_utc: str = ""
    closed_for_run_id: str | None = None


@dataclass(slots=True)
class EngineeringBlock:
    block_id: str
    target_resource_id: str
    reason: str
    active: bool = True
    start_utc: str = ""
    end_utc: str = ""


@dataclass(slots=True)
class GoodsYard:
    yard_id: str
    station_id: str
    siding_capacity: int
    occupied_rakes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class FreightTerminal:
    terminal_id: str
    station_id: str
    terminal_name: str
    berth_capacity: int
    active_rakes: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TrainConsist:
    consist_id: str
    locomotive_id: str
    locomotive_type: str
    coach_or_wagon_count: int
    wagon_type: str  # LHB_COACH | MEMU_RAKE | BLC_CONTAINER | BOXN_BULK | VPU_PARCEL | WORK_CAR
    total_length_meters: int
    gross_tonnes: int | None = None


@dataclass(frozen=True, slots=True)
class TimetableStop:
    station_id: str
    sequence: int
    scheduled_arrival_utc: str
    scheduled_departure_utc: str
    scheduled_dwell_minutes: int
    platform_id: str = "UNKNOWN"
    is_terminal_op: bool = False


@dataclass(frozen=True, slots=True)
class ScheduledService:
    service_id: str
    train_number: str
    service_name: str
    train_class: TrainClass
    priority: int  # 1 (highest, e.g. Express) .. 5 (Freight/Work)
    direction: str  # UP | DOWN
    origin_station_id: str
    destination_station_id: str
    consist: TrainConsist
    stops: tuple[TimetableStop, ...]
    data_mode: str = "DEMO_DATA"


@dataclass(slots=True)
class FreightConsignment:
    consignment_id: str
    customer_ref: str
    commodity: str
    origin_terminal_id: str
    destination_terminal_id: str
    wagon_type: str
    wagon_count: int
    rake_id: str
    assigned_run_id: str | None = None
    loading_status: str = "LOADED"  # PLANNED | LOADING | LOADED | IN_TRANSIT | UNLOADING | DELIVERED
    delivery_status: str = "SCHEDULED"


@dataclass(slots=True)
class TrainRun:
    run_id: str
    service_id: str
    train_number: str
    service_name: str
    train_class: str
    priority: int
    direction: str
    service_date: str
    state: str = TrainRunState.SCHEDULED.value
    current_station_id: str = ""
    current_segment_id: str = ""
    current_block_id: str = ""
    next_stop_index: int = 0
    delay_minutes: int = 0
    hold_reason: str | None = None
    occupied_resources: list[str] = field(default_factory=list)
    actual_events: list[dict[str, Any]] = field(default_factory=list)
    next_event_time_utc: str = ""
    data_mode: str = "DEMO_DATA"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ResourceReservation:
    reservation_id: str
    resource_id: str
    resource_type: str
    run_id: str
    reserved_at_utc: str
    status: str = "ACTIVE"  # ACTIVE | RELEASED


@dataclass(slots=True)
class CrossingEvent:
    crossing_event_id: str
    station_id: str
    segment_id: str
    passing_run_id: str
    held_run_id: str
    loop_id: str | None
    event_type: str  # CROSSING | PRECEDENCE
    occurred_at_utc: str
    delay_added_minutes: int = 0


@dataclass(slots=True)
class ConflictRecord:
    conflict_id: str
    conflict_type: str  # SINGLE_LINE_OPPOSING | DOUBLE_LINE_HEADWAY | PLATFORM_CONFLICT | JUNCTION_CONFLICT | LEVEL_CROSSING_HOLD | ENGINEERING_BLOCK
    resource_id: str
    requesting_run_id: str
    blocking_run_id: str | None
    resolution: str
    occurred_at_utc: str


@dataclass(slots=True)
class OperatingClock:
    service_date: str
    sim_time_utc: str
    mode: str = "ACCELERATED"  # NORMAL | ACCELERATED | TEST
    speed_multiplier: int = 10
    initialized_at_utc: str = ""
    last_advanced_utc: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)



# RAILFROST_32_INTERCITY_DOMAIN_V1
# Typed intercity network, canonical service-date trips and passenger journeys.


class RailwayDataStatus(str, Enum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"
    UNAVAILABLE = "UNAVAILABLE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    HISTORICAL_REPLAY = "HISTORICAL_REPLAY"
    SCHEDULED = "SCHEDULED"
    LIVE_VERIFIED = "LIVE_VERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


def _require_identifier(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def _validate_service_date(value: str) -> None:
    from datetime import date

    try:
        date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("service_date must be an ISO-8601 calendar date.") from exc


def _validate_iana_timezone(value: str) -> None:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    _require_identifier(value, "timezone")
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Unknown IANA timezone: {value}") from exc


@dataclass(frozen=True, slots=True)
class RailwayAgency:
    agency_id: str
    agency_name: str
    timezone: str
    source_id: str

    def __post_init__(self) -> None:
        for name in ("agency_id", "agency_name", "source_id"):
            _require_identifier(getattr(self, name), name)
        _validate_iana_timezone(self.timezone)


@dataclass(frozen=True, slots=True)
class RailwayRegion:
    region_id: str
    agency_id: str
    region_name: str
    timezone: str

    def __post_init__(self) -> None:
        for name in ("region_id", "agency_id", "region_name"):
            _require_identifier(getattr(self, name), name)
        _validate_iana_timezone(self.timezone)


@dataclass(frozen=True, slots=True)
class StationCatchment:
    catchment_id: str
    region_id: str
    catchment_name: str
    station_ids: tuple[str, ...] = ()
    status: str = RailwayDataStatus.UNKNOWN.value

    def __post_init__(self) -> None:
        for name in ("catchment_id", "region_id", "catchment_name"):
            _require_identifier(getattr(self, name), name)
        if len(set(self.station_ids)) != len(self.station_ids):
            raise ValueError("Catchment station_ids must be unique.")
        if any(not item.strip() for item in self.station_ids):
            raise ValueError("Catchment station_ids cannot contain empty IDs.")


@dataclass(frozen=True, slots=True)
class StationFacility:
    facility_id: str
    station_id: str
    facility_type: str
    status: str = RailwayDataStatus.UNKNOWN.value
    observed_at_utc: str | None = None
    evidence_ref: str | None = None

    def __post_init__(self) -> None:
        for name in ("facility_id", "station_id", "facility_type"):
            _require_identifier(getattr(self, name), name)
        if self.status not in {item.value for item in RailwayDataStatus}:
            raise ValueError("Unsupported facility evidence status.")
        if self.status in {
            RailwayDataStatus.VERIFIED.value,
            RailwayDataStatus.LIVE_VERIFIED.value,
        } and (not self.evidence_ref or not self.observed_at_utc):
            raise ValueError(
                "Verified facility status requires timestamped evidence."
            )


@dataclass(frozen=True, slots=True)
class InterchangeConnection:
    connection_id: str
    from_station_id: str
    to_station_id: str
    minimum_transfer_minutes: int
    walking_path_status: str = RailwayDataStatus.UNKNOWN.value
    walking_distance_meters: float | None = None
    evidence_ref: str | None = None

    def __post_init__(self) -> None:
        for name in ("connection_id", "from_station_id", "to_station_id"):
            _require_identifier(getattr(self, name), name)
        if self.from_station_id == self.to_station_id:
            raise ValueError("Interchange stations must be different.")
        if self.minimum_transfer_minutes < 0:
            raise ValueError("Minimum transfer minutes cannot be negative.")
        if self.walking_distance_meters is not None and self.walking_distance_meters < 0:
            raise ValueError("Walking distance cannot be negative.")
        if self.walking_path_status == RailwayDataStatus.VERIFIED.value and not self.evidence_ref:
            raise ValueError("Verified walking path requires an evidence reference.")


@dataclass(frozen=True, slots=True)
class RailwayRoute:
    route_id: str
    agency_id: str
    route_name: str
    source_id: str
    route_type: str
    stop_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("route_id", "agency_id", "route_name", "source_id", "route_type"):
            _require_identifier(getattr(self, name), name)
        if len(set(self.stop_ids)) != len(self.stop_ids):
            raise ValueError("Route stop_ids must be unique.")


@dataclass(frozen=True, slots=True)
class ServiceCalendarException:
    exception_date: str
    exception_type: str

    def __post_init__(self) -> None:
        _validate_service_date(self.exception_date)
        if self.exception_type not in {"ADD", "REMOVE"}:
            raise ValueError("Calendar exception must be ADD or REMOVE.")


@dataclass(frozen=True, slots=True)
class ServiceCalendar:
    service_id: str
    start_date: str
    end_date: str
    monday: bool = False
    tuesday: bool = False
    wednesday: bool = False
    thursday: bool = False
    friday: bool = False
    saturday: bool = False
    sunday: bool = False
    exceptions: tuple[ServiceCalendarException, ...] = ()

    def __post_init__(self) -> None:
        from datetime import date

        _require_identifier(self.service_id, "service_id")
        _validate_service_date(self.start_date)
        _validate_service_date(self.end_date)
        if date.fromisoformat(self.start_date) > date.fromisoformat(self.end_date):
            raise ValueError("Calendar start_date must not be after end_date.")
        exception_dates = [item.exception_date for item in self.exceptions]
        if len(exception_dates) != len(set(exception_dates)):
            raise ValueError("Calendar exceptions cannot duplicate a date.")

    def is_active_on(self, service_date: str) -> bool:
        from datetime import date

        _validate_service_date(service_date)
        target = date.fromisoformat(service_date)
        if not (
            date.fromisoformat(self.start_date)
            <= target
            <= date.fromisoformat(self.end_date)
        ):
            active = False
        else:
            weekday_fields = (
                self.monday, self.tuesday, self.wednesday, self.thursday,
                self.friday, self.saturday, self.sunday,
            )
            active = weekday_fields[target.weekday()]

        for exception in self.exceptions:
            if exception.exception_date == service_date:
                return exception.exception_type == "ADD"
        return active


@dataclass(frozen=True, slots=True)
class ScheduledTrip:
    trip_id: str
    service_id: str
    route_id: str
    source_id: str
    headsign: str | None = None
    direction_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("trip_id", "service_id", "route_id", "source_id"):
            _require_identifier(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class StopTime:
    stop_time_id: str
    trip_id: str
    stop_id: str
    stop_sequence: int
    arrival_seconds: int | None
    departure_seconds: int | None
    platform_id: str | None = None
    pickup_type: int = 0
    drop_off_type: int = 0

    def __post_init__(self) -> None:
        for name in ("stop_time_id", "trip_id", "stop_id"):
            _require_identifier(getattr(self, name), name)
        if self.stop_sequence < 1:
            raise ValueError("stop_sequence must be a positive integer.")
        if self.arrival_seconds is None and self.departure_seconds is None:
            raise ValueError("A stop time needs an arrival or departure time.")
        for name in ("arrival_seconds", "departure_seconds"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or value < 0):
                raise ValueError(f"{name} must be a non-negative integer.")
        if (
            self.arrival_seconds is not None
            and self.departure_seconds is not None
            and self.departure_seconds < self.arrival_seconds
        ):
            raise ValueError("Departure cannot precede arrival at the same stop.")
        if self.platform_id is not None:
            _require_identifier(self.platform_id, "platform_id")
        if self.pickup_type not in range(4) or self.drop_off_type not in range(4):
            raise ValueError("GTFS pickup_type and drop_off_type must be 0..3.")


@dataclass(frozen=True, slots=True)
class TripInstance:
    trip_instance_id: str
    trip_id: str
    service_id: str
    service_date: str
    source_id: str
    schedule_version: str
    timezone: str
    stop_time_ids: tuple[str, ...]
    status: str = RailwayDataStatus.SCHEDULED.value
    realtime_observed_at_utc: str | None = None
    realtime_evidence_ref: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "trip_instance_id", "trip_id", "service_id", "source_id",
            "schedule_version",
        ):
            _require_identifier(getattr(self, name), name)
        _validate_service_date(self.service_date)
        _validate_iana_timezone(self.timezone)
        if self.status not in {item.value for item in RailwayDataStatus}:
            raise ValueError("Unsupported TripInstance status.")
        if len(set(self.stop_time_ids)) != len(self.stop_time_ids):
            raise ValueError("TripInstance stop_time_ids must be unique.")
        if self.status == RailwayDataStatus.LIVE_VERIFIED.value and (
            not self.realtime_observed_at_utc or not self.realtime_evidence_ref
        ):
            raise ValueError("LIVE_VERIFIED requires timestamped realtime evidence.")
        expected = self.canonical_id(
            self.source_id, self.trip_id, self.service_date
        )
        if self.trip_instance_id != expected:
            raise ValueError("TripInstance ID does not match its canonical identity.")

    @staticmethod
    def canonical_id(source_id: str, trip_id: str, service_date: str) -> str:
        import hashlib

        _require_identifier(source_id, "source_id")
        _require_identifier(trip_id, "trip_id")
        _validate_service_date(service_date)
        material = f"{source_id}\x1f{trip_id}\x1f{service_date}"
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:24]
        return f"TI_{digest}"

    @classmethod
    def create(
        cls,
        *,
        trip_id: str,
        service_id: str,
        service_date: str,
        source_id: str,
        schedule_version: str,
        timezone: str,
        stop_time_ids: tuple[str, ...],
        status: str = RailwayDataStatus.SCHEDULED.value,
        realtime_observed_at_utc: str | None = None,
        realtime_evidence_ref: str | None = None,
    ) -> "TripInstance":
        return cls(
            trip_instance_id=cls.canonical_id(source_id, trip_id, service_date),
            trip_id=trip_id,
            service_id=service_id,
            service_date=service_date,
            source_id=source_id,
            schedule_version=schedule_version,
            timezone=timezone,
            stop_time_ids=stop_time_ids,
            status=status,
            realtime_observed_at_utc=realtime_observed_at_utc,
            realtime_evidence_ref=realtime_evidence_ref,
        )


@dataclass(frozen=True, slots=True)
class Vehicle:
    vehicle_id: str
    agency_id: str
    vehicle_type: str
    fleet_number: str | None = None

    def __post_init__(self) -> None:
        for name in ("vehicle_id", "agency_id", "vehicle_type"):
            _require_identifier(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class VehicleAssignment:
    assignment_id: str
    trip_instance_id: str
    vehicle_id: str
    assigned_at_utc: str
    source_id: str
    evidence_ref: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "assignment_id", "trip_instance_id", "vehicle_id",
            "assigned_at_utc", "source_id",
        ):
            _require_identifier(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class PassengerJourney:
    journey_id: str
    passenger_sub: str
    status: str
    created_at_utc: str
    schedule_version: str

    def __post_init__(self) -> None:
        for name in (
            "journey_id", "passenger_sub", "status",
            "created_at_utc", "schedule_version",
        ):
            _require_identifier(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class JourneyLeg:
    leg_id: str
    journey_id: str
    trip_instance_id: str
    leg_order: int
    board_stop_id: str
    board_stop_sequence: int
    alight_stop_id: str
    alight_stop_sequence: int

    def __post_init__(self) -> None:
        for name in (
            "leg_id", "journey_id", "trip_instance_id",
            "board_stop_id", "alight_stop_id",
        ):
            _require_identifier(getattr(self, name), name)
        if self.leg_order < 1:
            raise ValueError("Journey leg_order must be positive.")
        if self.board_stop_sequence < 1:
            raise ValueError("Boarding stop sequence must be positive.")
        if self.alight_stop_sequence <= self.board_stop_sequence:
            raise ValueError("Alighting sequence must follow boarding sequence.")
        if self.board_stop_id == self.alight_stop_id:
            raise ValueError("Boarding and alighting stops must differ.")


@dataclass(frozen=True, slots=True)
class JourneyConnection:
    connection_id: str
    journey_id: str
    from_leg_id: str
    to_leg_id: str
    minimum_transfer_minutes: int
    available_transfer_minutes: int | None
    status: str = RailwayDataStatus.UNKNOWN.value

    def __post_init__(self) -> None:
        for name in (
            "connection_id", "journey_id", "from_leg_id", "to_leg_id",
        ):
            _require_identifier(getattr(self, name), name)
        if self.from_leg_id == self.to_leg_id:
            raise ValueError("A connection must link two different journey legs.")
        if self.minimum_transfer_minutes < 0:
            raise ValueError("Minimum transfer minutes cannot be negative.")
        if (
            self.available_transfer_minutes is not None
            and self.available_transfer_minutes < 0
        ):
            raise ValueError("Available transfer minutes cannot be negative.")


def parse_gtfs_time_seconds(value: str) -> int:
    """Parse GTFS HH:MM:SS as seconds from service-day midnight.

    Hours above 24 are deliberately supported for after-midnight service.
    """
    if not isinstance(value, str):
        raise ValueError("GTFS time must be a string.")
    parts = value.strip().split(":")
    if len(parts) != 3 or any(not part.isdigit() for part in parts):
        raise ValueError("GTFS time must use HH:MM:SS.")
    hours, minutes, seconds = map(int, parts)
    if hours > 99 or minutes > 59 or seconds > 59:
        raise ValueError("GTFS time component is outside its allowed range.")
    return hours * 3600 + minutes * 60 + seconds


def gtfs_service_time_to_local_datetime(
    service_date: str,
    gtfs_time: str,
    timezone_name: str,
    *,
    fold: int = 0,
):
    """Resolve a GTFS service-day time into an aware local datetime."""
    from datetime import date, datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    _validate_service_date(service_date)
    _validate_iana_timezone(timezone_name)
    if fold not in (0, 1):
        raise ValueError("fold must be 0 or 1.")

    seconds = parse_gtfs_time_seconds(gtfs_time)
    local_naive = (
        datetime.combine(date.fromisoformat(service_date), time.min)
        + timedelta(seconds=seconds)
    )
    zone = ZoneInfo(timezone_name)
    local_aware = local_naive.replace(tzinfo=zone, fold=fold)
    round_trip = (
        local_aware.astimezone(timezone.utc)
        .astimezone(zone)
        .replace(tzinfo=None)
    )
    if round_trip != local_naive:
        raise ValueError("GTFS local time falls in a nonexistent timezone interval.")
    return local_aware


def validate_trip_instance(
    instance: TripInstance,
    scheduled_trip: ScheduledTrip,
    stop_times: tuple[StopTime, ...],
) -> None:
    """Validate canonical trip/service identity and ordered stop-time references."""
    if instance.trip_id != scheduled_trip.trip_id:
        raise ValueError("TripInstance references a different ScheduledTrip.")
    if instance.service_id != scheduled_trip.service_id:
        raise ValueError("TripInstance service_id does not match ScheduledTrip.")
    by_id = {item.stop_time_id: item for item in stop_times}
    if len(by_id) != len(stop_times):
        raise ValueError("StopTime IDs must be unique.")
    if not instance.stop_time_ids:
        raise ValueError("TripInstance must reference at least one StopTime.")
    if any(item_id not in by_id for item_id in instance.stop_time_ids):
        raise ValueError("TripInstance references a missing StopTime.")

    referenced = [by_id[item_id] for item_id in instance.stop_time_ids]
    if any(item.trip_id != instance.trip_id for item in referenced):
        raise ValueError("TripInstance contains a StopTime from another trip.")
    sequences = [item.stop_sequence for item in referenced]
    if sequences != sorted(sequences) or len(set(sequences)) != len(sequences):
        raise ValueError("TripInstance StopTimes must have unique ascending sequences.")

    previous_departure = None
    for item in referenced:
        if (
            previous_departure is not None
            and item.arrival_seconds is not None
            and item.arrival_seconds < previous_departure
        ):
            raise ValueError("Trip StopTime chronology moves backwards.")
        if item.departure_seconds is not None:
            previous_departure = item.departure_seconds
        elif item.arrival_seconds is not None:
            previous_departure = item.arrival_seconds


def validate_journey_leg(
    leg: JourneyLeg,
    instance: TripInstance,
    stop_times: tuple[StopTime, ...],
) -> None:
    """Validate that a journey leg boards and alights at its referenced trip stops."""
    if leg.trip_instance_id != instance.trip_instance_id:
        raise ValueError("JourneyLeg references a different TripInstance.")
    referenced = {item.stop_time_id: item for item in stop_times}
    if any(item_id not in referenced for item_id in instance.stop_time_ids):
        raise ValueError("TripInstance has a missing StopTime reference.")
    ordered = [referenced[item_id] for item_id in instance.stop_time_ids]
    board = [
        item for item in ordered
        if item.stop_id == leg.board_stop_id
        and item.stop_sequence == leg.board_stop_sequence
    ]
    alight = [
        item for item in ordered
        if item.stop_id == leg.alight_stop_id
        and item.stop_sequence == leg.alight_stop_sequence
    ]
    if len(board) != 1 or len(alight) != 1:
        raise ValueError("JourneyLeg board/alight stops are not valid trip stops.")


def validate_journey_legs(
    legs: tuple[JourneyLeg, ...],
    trip_instances: dict[str, TripInstance],
    stop_times_by_trip: dict[str, tuple[StopTime, ...]],
) -> None:
    """Validate ordered legs while keeping passenger journeys separate from trips."""
    if not legs:
        raise ValueError("A passenger journey must contain at least one leg.")
    journey_ids = {leg.journey_id for leg in legs}
    if len(journey_ids) != 1:
        raise ValueError("All legs must belong to the same passenger journey.")
    orders = [leg.leg_order for leg in legs]
    if orders != list(range(1, len(legs) + 1)):
        raise ValueError("Journey leg_order values must be consecutive from 1.")

    for leg in legs:
        instance = trip_instances.get(leg.trip_instance_id)
        if instance is None:
            raise ValueError("JourneyLeg references a missing TripInstance.")
        stop_times = stop_times_by_trip.get(instance.trip_id)
        if stop_times is None:
            raise ValueError("JourneyLeg trip has no supplied StopTimes.")
        validate_journey_leg(leg, instance, stop_times)
