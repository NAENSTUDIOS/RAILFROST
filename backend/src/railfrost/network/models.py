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
