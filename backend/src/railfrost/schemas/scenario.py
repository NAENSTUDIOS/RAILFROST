"""Immutable ScenarioContext input contract and strict validation helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
import re
from typing import Any, Literal

from railfrost.domain.constants import (
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    FORBIDDEN_PII_KEYS,
    FORBIDDEN_PII_TOKENS,
    UNKNOWN_VALUE,
    DataMode,
    DisruptionSeverity,
    FreshnessStatus,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    IntegrityMismatchError,
    PrivacyViolationError,
)
from railfrost.provenance.freshness import (
    FreshnessPolicy,
    aggregate_freshness,
    evaluate_source_freshness,
    normalize_utc_iso8601,
    validate_not_future_skewed,
)
from railfrost.provenance.hashing import compute_scenario_input_hash

_OPAQUE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
UnknownLiteral = Literal["UNKNOWN"]


def validate_opaque_id(value: str, field_name: str) -> str:
    """Validate an opaque identifier against length and character bounds."""
    if not isinstance(value, str) or not _OPAQUE_ID_RE.fullmatch(value.strip()):
        raise ContractValidationError(
            "INVALID_IDENTIFIER",
            f"Field '{field_name}' must be a valid opaque identifier (2-64 safe chars).",
        )
    return value.strip()


def _normalized_key_tokens(raw_key: str) -> tuple[str, set[str]]:
    snake = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", raw_key.strip()).replace("-", "_").lower()
    tokens = {tok for tok in snake.split("_") if tok}
    return snake, tokens


def assert_no_forbidden_pii(payload: Any, path: str = "root") -> None:
    """Recursively reject prohibited PII, PNR, exact GPS, or medical diagnosis keys."""
    if isinstance(payload, Mapping):
        for raw_key, child in payload.items():
            key_str = str(raw_key)
            key_norm, tokens = _normalized_key_tokens(key_str)
            if key_norm in FORBIDDEN_PII_KEYS or bool(tokens & FORBIDDEN_PII_TOKENS):
                raise PrivacyViolationError(
                    "FORBIDDEN_PII_FIELD",
                    f"Prohibited personal/medical field '{raw_key}' is not allowed at {path}.",
                )
            assert_no_forbidden_pii(child, f"{path}.{raw_key}")
    elif isinstance(payload, (list, tuple)):
        for index, item in enumerate(payload):
            assert_no_forbidden_pii(item, f"{path}[{index}]")


def _normalize_optional_source_timestamp(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ContractValidationError(
            "INVALID_SOURCE_TIMESTAMP",
            "source_timestamp must be a UTC ISO-8601 string, 'UNKNOWN', or null.",
        )
    stripped = value.strip()
    if not stripped or stripped.upper() == UNKNOWN_VALUE:
        return None
    return normalize_utc_iso8601(stripped)


def _normalize_non_negative_int_or_unknown(
    value: int | str | None, field_name: str
) -> int | UnknownLiteral:
    if value is None or (
        isinstance(value, str) and value.strip().upper() == UNKNOWN_VALUE
    ):
        return UNKNOWN_VALUE
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractValidationError(
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' must be a non-negative integer or 'UNKNOWN'.",
        )
    return value


def _normalize_positive_float_or_unknown(
    value: int | float | str | None, field_name: str
) -> float | UnknownLiteral:
    if value is None or (
        isinstance(value, str) and value.strip().upper() == UNKNOWN_VALUE
    ):
        return UNKNOWN_VALUE
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' must be a positive number or 'UNKNOWN'.",
        )
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ContractValidationError(
            "INVALID_NUMERIC_VALUE",
            f"Field '{field_name}' must be finite and greater than zero.",
        )
    return numeric


@dataclass(frozen=True, slots=True)
class DisruptionSpec:
    """Winter fog disruption parameters injected into FOGCAST."""

    disruption_type: str
    severity: DisruptionSeverity
    seed_delay_minutes: float
    origin_station_id: str
    affected_service_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.disruption_type, str) or not self.disruption_type.strip():
            raise ContractValidationError(
                "INVALID_DISRUPTION",
                "disruption_type must be a non-empty string.",
            )
        object.__setattr__(self, "disruption_type", self.disruption_type.strip())
        if not isinstance(self.severity, DisruptionSeverity):
            object.__setattr__(self, "severity", DisruptionSeverity(self.severity))
        if isinstance(self.seed_delay_minutes, bool) or not isinstance(
            self.seed_delay_minutes, (int, float)
        ):
            raise ContractValidationError(
                "INVALID_DELAY",
                "seed_delay_minutes must be a non-negative number.",
            )
        delay = float(self.seed_delay_minutes)
        if not math.isfinite(delay) or delay < 0:
            raise ContractValidationError(
                "NEGATIVE_DELAY",
                "seed_delay_minutes cannot be negative, NaN, or infinite.",
            )
        object.__setattr__(self, "seed_delay_minutes", delay)
        object.__setattr__(
            self,
            "origin_station_id",
            validate_opaque_id(self.origin_station_id, "origin_station_id"),
        )
        object.__setattr__(
            self,
            "affected_service_id",
            validate_opaque_id(self.affected_service_id, "affected_service_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "disruption_type": self.disruption_type,
            "severity": self.severity.value,
            "seed_delay_minutes": self.seed_delay_minutes,
            "origin_station_id": self.origin_station_id,
            "affected_service_id": self.affected_service_id,
        }


@dataclass(frozen=True, slots=True)
class ServiceLegSnapshot:
    """Directed corridor service leg timing snapshot (synthetic/demo schedule)."""

    service_id: str
    leg_index: int
    from_station_id: str
    to_station_id: str
    scheduled_departure_utc: str
    scheduled_arrival_utc: str
    scheduled_dwell_minutes: int
    minimum_turnaround_minutes: int
    source_id: str = UNKNOWN_VALUE
    source_timestamp: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "service_id", validate_opaque_id(self.service_id, "service_id")
        )
        if isinstance(self.leg_index, bool) or not isinstance(self.leg_index, int) or self.leg_index < 0:
            raise ContractValidationError(
                "INVALID_LEG_INDEX",
                "leg_index must be a non-negative integer.",
            )
        object.__setattr__(
            self,
            "from_station_id",
            validate_opaque_id(self.from_station_id, "from_station_id"),
        )
        object.__setattr__(
            self,
            "to_station_id",
            validate_opaque_id(self.to_station_id, "to_station_id"),
        )
        dep = normalize_utc_iso8601(self.scheduled_departure_utc)
        arr = normalize_utc_iso8601(self.scheduled_arrival_utc)
        if arr <= dep:
            raise ContractValidationError(
                "INVALID_LEG_SCHEDULE",
                "scheduled_arrival_utc must be strictly after scheduled_departure_utc.",
            )
        object.__setattr__(self, "scheduled_departure_utc", dep)
        object.__setattr__(self, "scheduled_arrival_utc", arr)

        for field_name in ("scheduled_dwell_minutes", "minimum_turnaround_minutes"):
            val = getattr(self, field_name)
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise ContractValidationError(
                    "INVALID_DURATION",
                    f"Field '{field_name}' must be a non-negative integer.",
                )

        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "service_id": self.service_id,
            "leg_index": self.leg_index,
            "from_station_id": self.from_station_id,
            "to_station_id": self.to_station_id,
            "scheduled_departure_utc": self.scheduled_departure_utc,
            "scheduled_arrival_utc": self.scheduled_arrival_utc,
            "scheduled_dwell_minutes": self.scheduled_dwell_minutes,
            "minimum_turnaround_minutes": self.minimum_turnaround_minutes,
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
        }


@dataclass(frozen=True, slots=True)
class StationGraphReference:
    """Reference to a versioned station accessibility graph fixture."""

    station_id: str
    graph_version: str
    dataset_version: str
    source_id: str
    source_timestamp: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "station_id", validate_opaque_id(self.station_id, "station_id")
        )
        for field_name in ("graph_version", "dataset_version"):
            val = getattr(self, field_name)
            if not isinstance(val, str) or not val.strip():
                raise ContractValidationError(
                    "MISSING_REQUIRED_FIELD",
                    f"Field '{field_name}' must be a non-empty string.",
                )
            object.__setattr__(self, field_name, val.strip())

        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "graph_version": self.graph_version,
            "dataset_version": self.dataset_version,
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
        }


@dataclass(frozen=True, slots=True)
class TransferRequirement:
    """Transfer connection schedule and minimum transfer policy inputs for FOGBRIDGE."""

    from_service_id: str
    to_service_id: str
    transfer_station_id: str
    connecting_departure_utc: str | None
    minimum_transfer_minutes: int | UnknownLiteral
    source_id: str
    source_timestamp: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "from_service_id",
            validate_opaque_id(self.from_service_id, "from_service_id"),
        )
        object.__setattr__(
            self,
            "to_service_id",
            validate_opaque_id(self.to_service_id, "to_service_id"),
        )
        object.__setattr__(
            self,
            "transfer_station_id",
            validate_opaque_id(self.transfer_station_id, "transfer_station_id"),
        )
        object.__setattr__(
            self,
            "connecting_departure_utc",
            _normalize_optional_source_timestamp(self.connecting_departure_utc),
        )
        object.__setattr__(
            self,
            "minimum_transfer_minutes",
            _normalize_non_negative_int_or_unknown(
                self.minimum_transfer_minutes, "minimum_transfer_minutes"
            ),
        )
        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_service_id": self.from_service_id,
            "to_service_id": self.to_service_id,
            "transfer_station_id": self.transfer_station_id,
            "connecting_departure_utc": self.connecting_departure_utc,
            "minimum_transfer_minutes": self.minimum_transfer_minutes,
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
        }


@dataclass(frozen=True, slots=True)
class PassengerRoutingPreferences:
    """Optional, session-local routing preferences strictly without PII or diagnoses."""

    step_free_required: bool = False
    avoid_crowded_zones: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.step_free_required, bool) or not isinstance(
            self.avoid_crowded_zones, bool
        ):
            raise ContractValidationError(
                "INVALID_ROUTING_PREFERENCES",
                "Routing preferences must be booleans.",
            )

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> PassengerRoutingPreferences:
        if not isinstance(raw, Mapping):
            raise ContractValidationError(
                "INVALID_ROUTING_PREFERENCES",
                "passenger_routing_preferences must be an object.",
            )
        assert_no_forbidden_pii(raw, "passenger_routing_preferences")
        allowed = {"step_free_required", "avoid_crowded_zones"}
        extra_keys = set(raw.keys()) - allowed
        if extra_keys:
            raise ContractValidationError(
                "UNSUPPORTED_PREFERENCE_FIELDS",
                f"Unsupported passenger routing fields: {sorted(extra_keys)}.",
            )
        step_free = raw.get("step_free_required", False)
        avoid_crowded = raw.get("avoid_crowded_zones", False)
        if not isinstance(step_free, bool) or not isinstance(avoid_crowded, bool):
            raise ContractValidationError(
                "INVALID_ROUTING_PREFERENCES",
                "Routing preferences must be explicit booleans.",
            )
        return cls(
            step_free_required=step_free,
            avoid_crowded_zones=avoid_crowded,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_free_required": self.step_free_required,
            "avoid_crowded_zones": self.avoid_crowded_zones,
        }


@dataclass(frozen=True, slots=True)
class ZoneBaselineSnapshot:
    """Station-zone baseline counts used by PLATFORMFLOW."""

    station_id: str
    zone_id: str
    occupancy_baseline: int | UnknownLiteral
    average_group_size: float | UnknownLiteral
    estimated_exits_per_window: int | UnknownLiteral
    source_id: str
    source_timestamp: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "station_id", validate_opaque_id(self.station_id, "station_id")
        )
        object.__setattr__(self, "zone_id", validate_opaque_id(self.zone_id, "zone_id"))
        object.__setattr__(
            self,
            "occupancy_baseline",
            _normalize_non_negative_int_or_unknown(
                self.occupancy_baseline, "occupancy_baseline"
            ),
        )
        object.__setattr__(
            self,
            "average_group_size",
            _normalize_positive_float_or_unknown(
                self.average_group_size, "average_group_size"
            ),
        )
        object.__setattr__(
            self,
            "estimated_exits_per_window",
            _normalize_non_negative_int_or_unknown(
                self.estimated_exits_per_window, "estimated_exits_per_window"
            ),
        )
        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "zone_id": self.zone_id,
            "occupancy_baseline": self.occupancy_baseline,
            "average_group_size": self.average_group_size,
            "estimated_exits_per_window": self.estimated_exits_per_window,
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
        }


@dataclass(frozen=True, slots=True)
class ZoneCapacityMetadata:
    """Configured capacity metadata for a station zone; preserves UNKNOWN explicitly."""

    station_id: str
    zone_id: str
    configured_capacity: int | UnknownLiteral
    capacity_source: str
    source_id: str
    source_timestamp: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "station_id", validate_opaque_id(self.station_id, "station_id")
        )
        object.__setattr__(self, "zone_id", validate_opaque_id(self.zone_id, "zone_id"))
        object.__setattr__(
            self,
            "configured_capacity",
            _normalize_non_negative_int_or_unknown(
                self.configured_capacity, "configured_capacity"
            ),
        )
        if not isinstance(self.capacity_source, str) or not self.capacity_source.strip():
            object.__setattr__(self, "capacity_source", UNKNOWN_VALUE)
        else:
            object.__setattr__(self, "capacity_source", self.capacity_source.strip())
        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "zone_id": self.zone_id,
            "configured_capacity": self.configured_capacity,
            "capacity_source": self.capacity_source,
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
        }


@dataclass(frozen=True, slots=True)
class SourceFreshnessRecord:
    """Per-source freshness audit entry attached to ScenarioContext."""

    source_id: str
    source_timestamp: str | None
    freshness_status: FreshnessStatus
    max_age_seconds: int
    reason_code: str

    def __post_init__(self) -> None:
        clean_source_id = self.source_id.strip() if isinstance(self.source_id, str) else ""
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        object.__setattr__(
            self,
            "source_timestamp",
            _normalize_optional_source_timestamp(self.source_timestamp),
        )
        if not isinstance(self.freshness_status, FreshnessStatus):
            object.__setattr__(
                self, "freshness_status", FreshnessStatus(self.freshness_status)
            )
        if isinstance(self.max_age_seconds, bool) or not isinstance(
            self.max_age_seconds, int
        ) or self.max_age_seconds < 0:
            raise ContractValidationError(
                "INVALID_FRESHNESS_POLICY",
                "max_age_seconds must be a non-negative integer.",
            )
        if not isinstance(self.reason_code, str) or not self.reason_code.strip():
            raise ContractValidationError(
                "MISSING_REQUIRED_FIELD",
                "reason_code must be a non-empty string.",
            )
        object.__setattr__(self, "reason_code", self.reason_code.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
            "freshness_status": self.freshness_status.value,
            "max_age_seconds": self.max_age_seconds,
            "reason_code": self.reason_code,
        }


def _require_mapping(value: Any, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractValidationError(
            "INVALID_OBJECT",
            f"Field '{field_name}' must be a JSON object.",
        )
    return value


def _require_list(value: Any, field_name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractValidationError(
            "INVALID_LIST",
            f"Field '{field_name}' must be a JSON array.",
        )
    return value


def _require_key(mapping: Mapping[str, Any], key: str, parent: str) -> Any:
    if key not in mapping:
        raise ContractValidationError(
            "MISSING_REQUIRED_FIELD",
            f"Missing required field '{key}' in {parent}.",
        )
    return mapping[key]


def _parse_enum(enum_cls: type[Any], value: Any, field_name: str) -> Any:
    if isinstance(value, enum_cls):
        return value
    try:
        return enum_cls(value)
    except ValueError as exc:
        raise ContractValidationError(
            "INVALID_ENUM_VALUE",
            f"Invalid value for '{field_name}'.",
        ) from exc


@dataclass(frozen=True, slots=True)
class ScenarioContext:
    """Immutable shared input contract passed deterministically through all four engines and Alert Gate."""

    scenario_id: str
    corridor_id: str
    occurred_at: str
    disruption: DisruptionSpec
    service_timeline: tuple[ServiceLegSnapshot, ...]
    station_graph_ref: StationGraphReference
    transfer_requirements: TransferRequirement
    passenger_routing_preferences: PassengerRoutingPreferences
    zone_baseline_data: tuple[ZoneBaselineSnapshot, ...]
    capacity_metadata: tuple[ZoneCapacityMetadata, ...]
    source_freshness_metadata: tuple[SourceFreshnessRecord, ...]
    data_mode: DataMode
    dataset_version: str
    engine_bundle_version: str
    input_hash: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        object.__setattr__(
            self, "corridor_id", validate_opaque_id(self.corridor_id, "corridor_id")
        )
        object.__setattr__(self, "occurred_at", normalize_utc_iso8601(self.occurred_at))
        if not isinstance(self.disruption, DisruptionSpec):
            raise ContractValidationError(
                "INVALID_DISRUPTION",
                "disruption must be a DisruptionSpec instance.",
            )
        if not isinstance(self.station_graph_ref, StationGraphReference):
            raise ContractValidationError(
                "INVALID_STATION_GRAPH_REF",
                "station_graph_ref must be a StationGraphReference instance.",
            )
        if not isinstance(self.transfer_requirements, TransferRequirement):
            raise ContractValidationError(
                "INVALID_TRANSFER_REQUIREMENTS",
                "transfer_requirements must be a TransferRequirement instance.",
            )
        if not isinstance(self.passenger_routing_preferences, PassengerRoutingPreferences):
            raise ContractValidationError(
                "INVALID_ROUTING_PREFERENCES",
                "passenger_routing_preferences must be a PassengerRoutingPreferences instance.",
            )

        object.__setattr__(
            self, "data_mode", _parse_enum(DataMode, self.data_mode, "data_mode")
        )
        for field_name in ("dataset_version", "engine_bundle_version"):
            val = getattr(self, field_name)
            if not isinstance(val, str) or not val.strip():
                raise ContractValidationError(
                    "INVALID_VERSION_METADATA",
                    f"Field '{field_name}' must be a non-empty string.",
                )
            object.__setattr__(self, field_name, val.strip())

        if isinstance(self.service_timeline, (str, bytes)) or not hasattr(
            self.service_timeline, "__iter__"
        ):
            raise ContractValidationError(
                "INVALID_SERVICE_TIMELINE",
                "service_timeline must be a sequence of ServiceLegSnapshot.",
            )
        legs_sorted = tuple(
            sorted(
                self.service_timeline,
                key=lambda leg: (leg.service_id, leg.leg_index),
            )
        )
        if not legs_sorted:
            raise ContractValidationError(
                "EMPTY_SERVICE_TIMELINE",
                "service_timeline must contain at least one ServiceLegSnapshot.",
            )
        seen_legs: set[tuple[str, int]] = set()
        for leg in legs_sorted:
            if not isinstance(leg, ServiceLegSnapshot):
                raise ContractValidationError(
                    "INVALID_SERVICE_TIMELINE",
                    "Every service_timeline entry must be a ServiceLegSnapshot.",
                )
            leg_key = (leg.service_id, leg.leg_index)
            if leg_key in seen_legs:
                raise ContractValidationError(
                    "DUPLICATE_SERVICE_LEG",
                    f"Duplicate service leg {leg.service_id}#{leg.leg_index}.",
                )
            seen_legs.add(leg_key)
        object.__setattr__(self, "service_timeline", legs_sorted)

        baselines_sorted = tuple(
            sorted(
                self.zone_baseline_data,
                key=lambda item: (item.station_id, item.zone_id),
            )
        )
        seen_baselines: set[tuple[str, str]] = set()
        for b in baselines_sorted:
            if not isinstance(b, ZoneBaselineSnapshot):
                raise ContractValidationError(
                    "INVALID_ZONE_BASELINE",
                    "Every zone_baseline_data entry must be a ZoneBaselineSnapshot.",
                )
            zone_key = (b.station_id, b.zone_id)
            if zone_key in seen_baselines:
                raise ContractValidationError(
                    "DUPLICATE_ZONE_BASELINE",
                    f"Duplicate baseline entry for {b.station_id}/{b.zone_id}.",
                )
            seen_baselines.add(zone_key)
        object.__setattr__(self, "zone_baseline_data", baselines_sorted)

        capacities_sorted = tuple(
            sorted(
                self.capacity_metadata,
                key=lambda item: (item.station_id, item.zone_id),
            )
        )
        seen_capacities: set[tuple[str, str]] = set()
        for cap in capacities_sorted:
            if not isinstance(cap, ZoneCapacityMetadata):
                raise ContractValidationError(
                    "INVALID_CAPACITY_METADATA",
                    "Every capacity_metadata entry must be a ZoneCapacityMetadata.",
                )
            cap_key = (cap.station_id, cap.zone_id)
            if cap_key in seen_capacities:
                raise ContractValidationError(
                    "DUPLICATE_ZONE_CAPACITY",
                    f"Duplicate capacity metadata for {cap.station_id}/{cap.zone_id}.",
                )
            seen_capacities.add(cap_key)
        object.__setattr__(self, "capacity_metadata", capacities_sorted)

        freshness_sorted = tuple(
            sorted(
                self.source_freshness_metadata,
                key=lambda item: (
                    item.source_id,
                    item.source_timestamp or "",
                    item.freshness_status.value,
                    item.reason_code,
                ),
            )
        )
        for rec in freshness_sorted:
            if not isinstance(rec, SourceFreshnessRecord):
                raise ContractValidationError(
                    "INVALID_FRESHNESS_RECORD",
                    "Every source_freshness_metadata entry must be a SourceFreshnessRecord.",
                )
        object.__setattr__(self, "source_freshness_metadata", freshness_sorted)

        clean_hash = self.input_hash.strip().lower() if isinstance(self.input_hash, str) else ""
        if not _SHA256_RE.fullmatch(clean_hash):
            raise ContractValidationError(
                "INVALID_INPUT_HASH",
                "input_hash must be a 64-character lowercase SHA-256 hex digest.",
            )
        expected_hash = compute_scenario_input_hash(
            self.to_canonical_input_dict(),
            dataset_version=self.dataset_version,
            engine_bundle_version=self.engine_bundle_version,
        )
        if clean_hash != expected_hash:
            raise IntegrityMismatchError(
                "INPUT_HASH_MISMATCH",
                "Supplied input_hash does not match canonical hash of ScenarioContext inputs.",
            )
        object.__setattr__(self, "input_hash", clean_hash)

    @property
    def overall_freshness_status(self) -> FreshnessStatus:
        """Aggregate scenario-level freshness status across all recorded sources."""
        return aggregate_freshness(
            [record.freshness_status for record in self.source_freshness_metadata]
        )

    def to_canonical_input_dict(self) -> dict[str, Any]:
        """Return normalized logical scenario inputs used to derive input_hash."""
        return {
            "corridor_id": self.corridor_id,
            "occurred_at": self.occurred_at,
            "disruption": self.disruption.to_dict(),
            "service_timeline": [leg.to_dict() for leg in self.service_timeline],
            "station_graph_ref": self.station_graph_ref.to_dict(),
            "transfer_requirements": self.transfer_requirements.to_dict(),
            "passenger_routing_preferences": self.passenger_routing_preferences.to_dict(),
            "zone_baseline_data": [item.to_dict() for item in self.zone_baseline_data],
            "capacity_metadata": [item.to_dict() for item in self.capacity_metadata],
            "source_freshness_metadata": [
                item.to_dict() for item in self.source_freshness_metadata
            ],
            "data_mode": self.data_mode.value,
        }

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete ScenarioContext including scenario_id and versions."""
        payload = self.to_canonical_input_dict()
        payload["scenario_id"] = self.scenario_id
        payload["dataset_version"] = self.dataset_version
        payload["engine_bundle_version"] = self.engine_bundle_version
        payload["input_hash"] = self.input_hash
        return payload

    @classmethod
    def create(
        cls,
        *,
        scenario_id: str,
        corridor_id: str,
        occurred_at: str,
        disruption: DisruptionSpec,
        service_timeline: tuple[ServiceLegSnapshot, ...] | list[ServiceLegSnapshot],
        station_graph_ref: StationGraphReference,
        transfer_requirements: TransferRequirement,
        passenger_routing_preferences: PassengerRoutingPreferences | None = None,
        zone_baseline_data: tuple[ZoneBaselineSnapshot, ...] | list[ZoneBaselineSnapshot] = (),
        capacity_metadata: tuple[ZoneCapacityMetadata, ...] | list[ZoneCapacityMetadata] = (),
        source_freshness_metadata: tuple[SourceFreshnessRecord, ...] | list[SourceFreshnessRecord] | None = None,
        data_mode: DataMode = DataMode.SIMULATED,
        dataset_version: str = DATASET_VERSION,
        engine_bundle_version: str = ENGINE_BUNDLE_VERSION,
        freshness_policy: FreshnessPolicy | None = None,
        evaluation_reference_time: str | None = None,
    ) -> ScenarioContext:
        """Build an immutable ScenarioContext, evaluate source freshness, and compute input_hash."""
        normalized_occurred_at = normalize_utc_iso8601(occurred_at)
        policy = freshness_policy or FreshnessPolicy()
        ref_time = normalize_utc_iso8601(evaluation_reference_time or normalized_occurred_at)
        validate_not_future_skewed(
            normalized_occurred_at,
            ref_time,
            max_future_skew_seconds=policy.max_future_skew_seconds,
        )

        legs = tuple(
            sorted(service_timeline, key=lambda leg: (leg.service_id, leg.leg_index))
        )
        baselines = tuple(
            sorted(zone_baseline_data, key=lambda item: (item.station_id, item.zone_id))
        )
        capacities = tuple(
            sorted(capacity_metadata, key=lambda item: (item.station_id, item.zone_id))
        )
        prefs = passenger_routing_preferences or PassengerRoutingPreferences()

        if source_freshness_metadata is None:
            freshness_records = _derive_freshness_records(
                service_timeline=legs,
                station_graph_ref=station_graph_ref,
                transfer_requirements=transfer_requirements,
                zone_baseline_data=baselines,
                capacity_metadata=capacities,
                reference_time=ref_time,
                policy=policy,
            )
        else:
            for rec in source_freshness_metadata:
                if rec.source_timestamp is not None:
                    validate_not_future_skewed(
                        rec.source_timestamp,
                        ref_time,
                        max_future_skew_seconds=policy.max_future_skew_seconds,
                    )
            freshness_records = tuple(
                sorted(
                    source_freshness_metadata,
                    key=lambda item: (
                        item.source_id,
                        item.source_timestamp or "",
                        item.freshness_status.value,
                        item.reason_code,
                    ),
                )
            )

        parsed_mode = _parse_enum(DataMode, data_mode, "data_mode")
        canonical_inputs = {
            "corridor_id": validate_opaque_id(corridor_id, "corridor_id"),
            "occurred_at": normalized_occurred_at,
            "disruption": disruption.to_dict(),
            "service_timeline": [leg.to_dict() for leg in legs],
            "station_graph_ref": station_graph_ref.to_dict(),
            "transfer_requirements": transfer_requirements.to_dict(),
            "passenger_routing_preferences": prefs.to_dict(),
            "zone_baseline_data": [item.to_dict() for item in baselines],
            "capacity_metadata": [item.to_dict() for item in capacities],
            "source_freshness_metadata": [item.to_dict() for item in freshness_records],
            "data_mode": parsed_mode.value,
        }
        input_hash = compute_scenario_input_hash(
            canonical_inputs,
            dataset_version=dataset_version,
            engine_bundle_version=engine_bundle_version,
        )

        return cls(
            scenario_id=scenario_id,
            corridor_id=corridor_id,
            occurred_at=normalized_occurred_at,
            disruption=disruption,
            service_timeline=legs,
            station_graph_ref=station_graph_ref,
            transfer_requirements=transfer_requirements,
            passenger_routing_preferences=prefs,
            zone_baseline_data=baselines,
            capacity_metadata=capacities,
            source_freshness_metadata=freshness_records,
            data_mode=parsed_mode,
            dataset_version=dataset_version,
            engine_bundle_version=engine_bundle_version,
            input_hash=input_hash,
        )

    @classmethod
    def from_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        freshness_policy: FreshnessPolicy | None = None,
        evaluation_reference_time: str | None = None,
    ) -> ScenarioContext:
        """Deserialize and strictly validate a ScenarioContext payload dictionary."""
        if not isinstance(raw, Mapping):
            raise ContractValidationError(
                "INVALID_PAYLOAD",
                "ScenarioContext payload must be a JSON object.",
            )
        assert_no_forbidden_pii(raw, "ScenarioContext")

        required_fields = (
            "scenario_id",
            "corridor_id",
            "occurred_at",
            "disruption",
            "service_timeline",
            "station_graph_ref",
            "transfer_requirements",
        )
        for field_name in required_fields:
            _require_key(raw, field_name, "ScenarioContext")

        disruption_raw = _require_mapping(raw["disruption"], "disruption")
        disruption = DisruptionSpec(
            disruption_type=_require_key(disruption_raw, "disruption_type", "disruption"),
            severity=_parse_enum(
                DisruptionSeverity,
                _require_key(disruption_raw, "severity", "disruption"),
                "disruption.severity",
            ),
            seed_delay_minutes=_require_key(
                disruption_raw, "seed_delay_minutes", "disruption"
            ),
            origin_station_id=_require_key(
                disruption_raw, "origin_station_id", "disruption"
            ),
            affected_service_id=_require_key(
                disruption_raw, "affected_service_id", "disruption"
            ),
        )

        legs_raw = _require_list(raw["service_timeline"], "service_timeline")
        service_timeline: list[ServiceLegSnapshot] = []
        for idx, leg_entry in enumerate(legs_raw):
            leg = _require_mapping(leg_entry, f"service_timeline[{idx}]")
            service_timeline.append(
                ServiceLegSnapshot(
                    service_id=_require_key(leg, "service_id", f"service_timeline[{idx}]"),
                    leg_index=_require_key(leg, "leg_index", f"service_timeline[{idx}]"),
                    from_station_id=_require_key(
                        leg, "from_station_id", f"service_timeline[{idx}]"
                    ),
                    to_station_id=_require_key(
                        leg, "to_station_id", f"service_timeline[{idx}]"
                    ),
                    scheduled_departure_utc=_require_key(
                        leg, "scheduled_departure_utc", f"service_timeline[{idx}]"
                    ),
                    scheduled_arrival_utc=_require_key(
                        leg, "scheduled_arrival_utc", f"service_timeline[{idx}]"
                    ),
                    scheduled_dwell_minutes=_require_key(
                        leg, "scheduled_dwell_minutes", f"service_timeline[{idx}]"
                    ),
                    minimum_turnaround_minutes=_require_key(
                        leg, "minimum_turnaround_minutes", f"service_timeline[{idx}]"
                    ),
                    source_id=leg.get("source_id", UNKNOWN_VALUE),
                    source_timestamp=leg.get("source_timestamp"),
                )
            )

        graph_raw = _require_mapping(raw["station_graph_ref"], "station_graph_ref")
        station_graph_ref = StationGraphReference(
            station_id=_require_key(graph_raw, "station_id", "station_graph_ref"),
            graph_version=_require_key(graph_raw, "graph_version", "station_graph_ref"),
            dataset_version=_require_key(
                graph_raw, "dataset_version", "station_graph_ref"
            ),
            source_id=graph_raw.get("source_id", UNKNOWN_VALUE),
            source_timestamp=graph_raw.get("source_timestamp"),
        )

        transfer_raw = _require_mapping(
            raw["transfer_requirements"], "transfer_requirements"
        )
        transfer_requirements = TransferRequirement(
            from_service_id=_require_key(
                transfer_raw, "from_service_id", "transfer_requirements"
            ),
            to_service_id=_require_key(
                transfer_raw, "to_service_id", "transfer_requirements"
            ),
            transfer_station_id=_require_key(
                transfer_raw, "transfer_station_id", "transfer_requirements"
            ),
            connecting_departure_utc=transfer_raw.get("connecting_departure_utc"),
            minimum_transfer_minutes=transfer_raw.get(
                "minimum_transfer_minutes", UNKNOWN_VALUE
            ),
            source_id=transfer_raw.get("source_id", UNKNOWN_VALUE),
            source_timestamp=transfer_raw.get("source_timestamp"),
        )

        raw_prefs_val = raw.get("passenger_routing_preferences")
        prefs_raw = {} if raw_prefs_val is None else _require_mapping(
            raw_prefs_val, "passenger_routing_preferences"
        )
        prefs = PassengerRoutingPreferences.from_dict(prefs_raw)

        raw_baselines = raw.get("zone_baseline_data")
        baselines_list = (
            []
            if raw_baselines is None
            else _require_list(raw_baselines, "zone_baseline_data")
        )
        baselines: list[ZoneBaselineSnapshot] = []
        for idx, item_raw in enumerate(baselines_list):
            item = _require_mapping(item_raw, f"zone_baseline_data[{idx}]")
            baselines.append(
                ZoneBaselineSnapshot(
                    station_id=_require_key(
                        item, "station_id", f"zone_baseline_data[{idx}]"
                    ),
                    zone_id=_require_key(item, "zone_id", f"zone_baseline_data[{idx}]"),
                    occupancy_baseline=item.get("occupancy_baseline", UNKNOWN_VALUE),
                    average_group_size=item.get("average_group_size", UNKNOWN_VALUE),
                    estimated_exits_per_window=item.get(
                        "estimated_exits_per_window", UNKNOWN_VALUE
                    ),
                    source_id=item.get("source_id", UNKNOWN_VALUE),
                    source_timestamp=item.get("source_timestamp"),
                )
            )

        raw_capacities = raw.get("capacity_metadata")
        capacities_list = (
            []
            if raw_capacities is None
            else _require_list(raw_capacities, "capacity_metadata")
        )
        capacities: list[ZoneCapacityMetadata] = []
        for idx, item_raw in enumerate(capacities_list):
            item = _require_mapping(item_raw, f"capacity_metadata[{idx}]")
            capacities.append(
                ZoneCapacityMetadata(
                    station_id=_require_key(
                        item, "station_id", f"capacity_metadata[{idx}]"
                    ),
                    zone_id=_require_key(item, "zone_id", f"capacity_metadata[{idx}]"),
                    configured_capacity=item.get("configured_capacity", UNKNOWN_VALUE),
                    capacity_source=item.get("capacity_source", UNKNOWN_VALUE),
                    source_id=item.get("source_id", UNKNOWN_VALUE),
                    source_timestamp=item.get("source_timestamp"),
                )
            )

        explicit_freshness: tuple[SourceFreshnessRecord, ...] | None = None
        if raw.get("source_freshness_metadata") is not None:
            freshness_list = _require_list(
                raw["source_freshness_metadata"], "source_freshness_metadata"
            )
            parsed_records: list[SourceFreshnessRecord] = []
            for idx, rec_raw in enumerate(freshness_list):
                rec = _require_mapping(rec_raw, f"source_freshness_metadata[{idx}]")
                parsed_records.append(
                    SourceFreshnessRecord(
                        source_id=rec.get("source_id", UNKNOWN_VALUE),
                        source_timestamp=rec.get("source_timestamp"),
                        freshness_status=_parse_enum(
                            FreshnessStatus,
                            _require_key(
                                rec,
                                "freshness_status",
                                f"source_freshness_metadata[{idx}]",
                            ),
                            f"source_freshness_metadata[{idx}].freshness_status",
                        ),
                        max_age_seconds=_require_key(
                            rec, "max_age_seconds", f"source_freshness_metadata[{idx}]"
                        ),
                        reason_code=_require_key(
                            rec, "reason_code", f"source_freshness_metadata[{idx}]"
                        ),
                    )
                )
            explicit_freshness = tuple(parsed_records)

        data_mode_val = raw.get("data_mode", DataMode.SIMULATED)
        context = cls.create(
            scenario_id=raw["scenario_id"],
            corridor_id=raw["corridor_id"],
            occurred_at=raw["occurred_at"],
            disruption=disruption,
            service_timeline=tuple(service_timeline),
            station_graph_ref=station_graph_ref,
            transfer_requirements=transfer_requirements,
            passenger_routing_preferences=prefs,
            zone_baseline_data=tuple(baselines),
            capacity_metadata=tuple(capacities),
            source_freshness_metadata=explicit_freshness,
            data_mode=_parse_enum(DataMode, data_mode_val, "data_mode"),
            dataset_version=raw.get("dataset_version", DATASET_VERSION),
            engine_bundle_version=raw.get(
                "engine_bundle_version", ENGINE_BUNDLE_VERSION
            ),
            freshness_policy=freshness_policy,
            evaluation_reference_time=evaluation_reference_time,
        )

        if raw.get("input_hash") is not None:
            if not isinstance(raw["input_hash"], str):
                raise ContractValidationError(
                    "INVALID_INPUT_HASH", "input_hash must be a hex string."
                )
            supplied_hash = raw["input_hash"].strip().lower()
            if supplied_hash != context.input_hash:
                raise IntegrityMismatchError(
                    "INPUT_HASH_MISMATCH",
                    "Supplied input_hash does not match canonical hash of ScenarioContext inputs.",
                )
        return context


def _derive_freshness_records(
    *,
    service_timeline: tuple[ServiceLegSnapshot, ...],
    station_graph_ref: StationGraphReference,
    transfer_requirements: TransferRequirement,
    zone_baseline_data: tuple[ZoneBaselineSnapshot, ...],
    capacity_metadata: tuple[ZoneCapacityMetadata, ...],
    reference_time: str,
    policy: FreshnessPolicy,
) -> tuple[SourceFreshnessRecord, ...]:
    """Evaluate freshness uniformly across every referenced input source."""
    sources: list[tuple[str, str | None]] = [
        (station_graph_ref.source_id, station_graph_ref.source_timestamp),
        (transfer_requirements.source_id, transfer_requirements.source_timestamp),
    ]
    sources.extend((leg.source_id, leg.source_timestamp) for leg in service_timeline)
    sources.extend((b.source_id, b.source_timestamp) for b in zone_baseline_data)
    sources.extend((c.source_id, c.source_timestamp) for c in capacity_metadata)

    deduped = sorted(set(sources), key=lambda pair: (pair[0], pair[1] or ""))

    records: list[SourceFreshnessRecord] = []
    for source_id, source_ts in deduped:
        evaluation = evaluate_source_freshness(
            source_id=source_id,
            source_timestamp=source_ts,
            reference_time=reference_time,
            policy=policy,
        )
        records.append(
            SourceFreshnessRecord(
                source_id=evaluation.source_id,
                source_timestamp=evaluation.source_timestamp,
                freshness_status=evaluation.freshness_status,
                max_age_seconds=policy.max_source_age_seconds,
                reason_code=evaluation.reason_code,
            )
        )
    return tuple(records)
