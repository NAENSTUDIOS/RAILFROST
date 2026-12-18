"""Immutable contracts & strict boundary validators for RAILFROST 3.0 simulations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import math
from typing import Any

from railfrost.domain.constants import (
    DEFAULT_SIMULATION_MAX_CYCLES,
    MAX_SIMULATION_CYCLES_CAP,
    MAX_SIMULATION_INTERVAL_SECONDS,
    MIN_SIMULATION_INTERVAL_SECONDS,
    DisruptionSeverity,
    FacilityAvailability,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.schemas.scenario import assert_no_forbidden_pii, validate_opaque_id

APPROVED_DISRUPTION_TYPES: frozenset[str] = frozenset(
    {
        "NONE_NOMINAL",
        "LIGHT_WINTER_MIST",
        "DENSE_WINTER_FOG",
        "SEVERE_WINTER_FOG",
        "CORRIDOR_VISIBILITY_DROP",
    }
)
APPROVED_SERVICE_IDS: frozenset[str] = frozenset(
    {
        "DEMO-SVC-101",
        "DEMO-SVC-201",
        "DEMO-SVC-301",
        "DEMO-SVC-401",
        "DEMO-SVC-501",
    }
)
APPROVED_ORIGIN_STATIONS: frozenset[str] = frozenset(
    {
        "DEMO-STN-01",
        "DEMO-STN-02",
        "DEMO-STN-03",
        "DEMO-STN-04",
        "DEMO-STN-05",
    }
)


def _finite_bounded_float(
    value: Any, *, field_name: str, minimum: float, maximum: float
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(
            "INVALID_SIMULATION_BOUND",
            f"Field '{field_name}' must be numeric.",
        )
    num = float(value)
    if not math.isfinite(num) or num < minimum or num > maximum:
        raise ContractValidationError(
            "SIMULATION_BOUND_EXCEEDED",
            f"Field '{field_name}' must be finite within [{minimum}, {maximum}].",
        )
    return round(num, 3)


def _bounded_int(value: Any, *, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractValidationError(
            "INVALID_SIMULATION_BOUND",
            f"Field '{field_name}' must be an integer.",
        )
    if value < minimum or value > maximum:
        raise ContractValidationError(
            "SIMULATION_BOUND_EXCEEDED",
            f"Field '{field_name}' must be within [{minimum}, {maximum}].",
        )
    return value


@dataclass(frozen=True, slots=True)
class SimulationAdjustmentSpec:
    """Bounded simulation-only improvement parameters (never mutates safety limits or model weights)."""

    dwell_absorption_bonus_minutes: float = 0.0
    staggered_boarding_relief_ratio: float = 0.0
    pre_transfer_advisory_lead_minutes: float = 0.0
    adjustment_version: str = "sim-adj-v3.0"

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "dwell_absorption_bonus_minutes",
            _finite_bounded_float(
                self.dwell_absorption_bonus_minutes,
                field_name="dwell_absorption_bonus_minutes",
                minimum=0.0,
                maximum=4.0,
            ),
        )
        object.__setattr__(
            self,
            "staggered_boarding_relief_ratio",
            _finite_bounded_float(
                self.staggered_boarding_relief_ratio,
                field_name="staggered_boarding_relief_ratio",
                minimum=0.0,
                maximum=0.35,
            ),
        )
        object.__setattr__(
            self,
            "pre_transfer_advisory_lead_minutes",
            _finite_bounded_float(
                self.pre_transfer_advisory_lead_minutes,
                field_name="pre_transfer_advisory_lead_minutes",
                minimum=0.0,
                maximum=10.0,
            ),
        )
        if not isinstance(self.adjustment_version, str) or not self.adjustment_version.strip():
            raise ContractValidationError(
                "INVALID_VERSION_METADATA", "adjustment_version must be non-empty."
            )
        object.__setattr__(self, "adjustment_version", self.adjustment_version.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "dwell_absorption_bonus_minutes": self.dwell_absorption_bonus_minutes,
            "staggered_boarding_relief_ratio": self.staggered_boarding_relief_ratio,
            "pre_transfer_advisory_lead_minutes": self.pre_transfer_advisory_lead_minutes,
            "adjustment_version": self.adjustment_version,
        }


@dataclass(frozen=True, slots=True)
class ServiceDisruptionEntry:
    """One bounded service delay event inside a multi-service simulation cycle."""

    disruption_type: str
    affected_service_id: str
    origin_station_id: str
    seed_delay_minutes: float

    def __post_init__(self) -> None:
        dtype = str(self.disruption_type or "").strip()
        if dtype not in APPROVED_DISRUPTION_TYPES:
            raise ContractValidationError(
                "UNAPPROVED_DISRUPTION_TYPE",
                f"Disruption type '{dtype}' is outside the approved simulation catalog.",
            )
        svc = validate_opaque_id(str(self.affected_service_id or ""), "affected_service_id")
        if svc not in APPROVED_SERVICE_IDS:
            raise ContractValidationError(
                "UNAPPROVED_SERVICE_ID",
                f"Service '{svc}' is outside the 5 approved corridor services.",
            )
        stn = validate_opaque_id(str(self.origin_station_id or ""), "origin_station_id")
        if stn not in APPROVED_ORIGIN_STATIONS:
            raise ContractValidationError(
                "UNAPPROVED_STATION_ID",
                f"Station '{stn}' is outside approved origin stations.",
            )
        delay = _finite_bounded_float(
            self.seed_delay_minutes,
            field_name="seed_delay_minutes",
            minimum=0.0,
            maximum=180.0,
        )
        object.__setattr__(self, "disruption_type", dtype)
        object.__setattr__(self, "affected_service_id", svc)
        object.__setattr__(self, "origin_station_id", stn)
        object.__setattr__(self, "seed_delay_minutes", delay)

    def to_dict(self) -> dict[str, Any]:
        return {
            "disruption_type": self.disruption_type,
            "affected_service_id": self.affected_service_id,
            "origin_station_id": self.origin_station_id,
            "seed_delay_minutes": self.seed_delay_minutes,
        }


@dataclass(frozen=True, slots=True)
class CycleIncidentPlan:
    """Strictly validated multi-service disruption combination selected for a cycle."""

    template_id: str
    title: str
    severity: DisruptionSeverity
    disruptions: tuple[ServiceDisruptionEntry, ...]
    platform_1_surge: int
    platform_2_surge: int
    lift_pf2_status: FacilityAvailability
    include_unknown_annex: bool
    stale_telemetry: bool
    unknown_transfer_policy: bool = False
    unknown_pf2_baseline: bool = False
    conflicting_source: bool = False
    scenario_category: str = "SEED_TEMPLATE"
    composition_mode: str = "SEED_TEMPLATE"
    director_source: str = "TEMPLATE_SEED"
    candidate_adjustment: SimulationAdjustmentSpec = SimulationAdjustmentSpec(
        dwell_absorption_bonus_minutes=2.0,
        staggered_boarding_relief_ratio=0.15,
        pre_transfer_advisory_lead_minutes=4.0,
        adjustment_version="sim-adj-v3.0-default",
    )

    def __post_init__(self) -> None:
        tid = validate_opaque_id(self.template_id, "template_id")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ContractValidationError("MISSING_REQUIRED_FIELD", "title is required.")
        sev = (
            self.severity
            if isinstance(self.severity, DisruptionSeverity)
            else DisruptionSeverity(str(self.severity))
        )
        if not self.disruptions or len(self.disruptions) > 5:
            raise ContractValidationError(
                "INVALID_DISRUPTION_LIST",
                "Cycle must include 1..5 bounded service disruption entries.",
            )
        seen_svc: set[str] = set()
        for item in self.disruptions:
            if not isinstance(item, ServiceDisruptionEntry):
                raise ContractValidationError("INVALID_DISRUPTION", "Invalid disruption entry.")
            if item.affected_service_id in seen_svc:
                raise ContractValidationError(
                    "DUPLICATE_SERVICE_DISRUPTION",
                    f"Duplicate disruption entry for service '{item.affected_service_id}'.",
                )
            seen_svc.add(item.affected_service_id)
        pf1 = _bounded_int(self.platform_1_surge, field_name="platform_1_surge", minimum=0, maximum=200)
        pf2 = _bounded_int(self.platform_2_surge, field_name="platform_2_surge", minimum=0, maximum=200)
        lift = (
            self.lift_pf2_status
            if isinstance(self.lift_pf2_status, FacilityAvailability)
            else FacilityAvailability(str(self.lift_pf2_status))
        )
        for flag_name in (
            "include_unknown_annex",
            "stale_telemetry",
            "unknown_transfer_policy",
            "unknown_pf2_baseline",
            "conflicting_source",
        ):
            if not isinstance(getattr(self, flag_name), bool):
                raise ContractValidationError("INVALID_BOOLEAN_FLAG", f"'{flag_name}' must be boolean.")

        clean_cat = str(self.scenario_category or "SEED_TEMPLATE").strip().upper()
        if clean_cat not in {
            "SEED_TEMPLATE",
            "COMPOUND",
            "CASCADING",
            "RARE_CONFLICT",
            "RECOVERY",
            "UNKNOWN_EVIDENCE",
        }:
            raise ContractValidationError(
                "INVALID_SCENARIO_CATEGORY",
                f"Unsupported scenario_category '{self.scenario_category}'.",
            )
        clean_mode = str(self.composition_mode or "SEED_TEMPLATE").strip().upper()
        if clean_mode not in {"SEED_TEMPLATE", "DYNAMIC_COMPOSED"}:
            raise ContractValidationError(
                "INVALID_COMPOSITION_MODE",
                f"Unsupported composition_mode '{self.composition_mode}'.",
            )

        object.__setattr__(self, "template_id", tid)
        object.__setattr__(self, "title", self.title.strip()[:160])
        object.__setattr__(self, "severity", sev)
        object.__setattr__(self, "scenario_category", clean_cat)
        object.__setattr__(self, "composition_mode", clean_mode)
        object.__setattr__(
            self,
            "disruptions",
            tuple(sorted(self.disruptions, key=lambda d: d.affected_service_id)),
        )
        object.__setattr__(self, "platform_1_surge", pf1)
        object.__setattr__(self, "platform_2_surge", pf2)
        object.__setattr__(self, "lift_pf2_status", lift)

    @property
    def incident_fingerprint(self) -> str:
        """Return deterministic opaque fingerprint identifying this exact incident combination."""
        canonical = canonical_json_dumps(
            {
                "template_id": self.template_id,
                "severity": self.severity.value,
                "disruptions": [d.to_dict() for d in self.disruptions],
                "platform_1_surge": self.platform_1_surge,
                "platform_2_surge": self.platform_2_surge,
                "lift_pf2_status": self.lift_pf2_status.value,
                "include_unknown_annex": self.include_unknown_annex,
                "stale_telemetry": self.stale_telemetry,
                "unknown_transfer_policy": self.unknown_transfer_policy,
                "unknown_pf2_baseline": self.unknown_pf2_baseline,
                "conflicting_source": self.conflicting_source,
            }
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f"fp_{digest[:24]}"

    @property
    def structure_signature(self) -> str:
        """Content-only fingerprint ignoring template_id so dynamic compositions never repeat identical seeds."""
        canonical = canonical_json_dumps(
            {
                "severity": self.severity.value,
                "disruptions": [d.to_dict() for d in self.disruptions],
                "platform_1_surge": self.platform_1_surge,
                "platform_2_surge": self.platform_2_surge,
                "lift_pf2_status": self.lift_pf2_status.value,
                "include_unknown_annex": self.include_unknown_annex,
                "stale_telemetry": self.stale_telemetry,
                "unknown_transfer_policy": self.unknown_transfer_policy,
                "unknown_pf2_baseline": self.unknown_pf2_baseline,
                "conflicting_source": self.conflicting_source,
            }
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    @classmethod
    def compose_dynamic(
        cls,
        *,
        title: str,
        severity: str,
        scenario_category: str,
        disruptions: list[Mapping[str, Any]],
        platform_1_surge: int,
        platform_2_surge: int,
        lift_pf2_status: str,
        include_unknown_annex: bool = False,
        stale_telemetry: bool = False,
        unknown_transfer_policy: bool = False,
        unknown_pf2_baseline: bool = False,
        conflicting_source: bool = False,
        director_source: str = "DYNAMIC_SCENARIO_DIRECTOR",
        candidate_adjustment: SimulationAdjustmentSpec | None = None,
    ) -> "CycleIncidentPlan":
        """Compose and strictly validate an open-ended unseen scenario from approved disruption components."""
        assert_no_forbidden_pii(
            {"title": title, "disruptions": disruptions}, "dynamic_incident_plan"
        )
        if not isinstance(disruptions, list) or not disruptions:
            raise ContractValidationError(
                "INVALID_DYNAMIC_DISRUPTIONS",
                "Dynamic scenario composition requires 1..5 valid service disruption components.",
            )
        entries = tuple(
            ServiceDisruptionEntry(
                disruption_type=str(d.get("disruption_type", "")),
                affected_service_id=str(d.get("affected_service_id", "")),
                origin_station_id=str(d.get("origin_station_id", "")),
                seed_delay_minutes=d.get("seed_delay_minutes", 0),
            )
            for d in disruptions
        )
        draft = {
            "severity": str(severity).strip().upper(),
            "disruptions": [e.to_dict() for e in entries],
            "p1": int(platform_1_surge),
            "p2": int(platform_2_surge),
            "lift": str(lift_pf2_status).strip().upper(),
            "annex": bool(include_unknown_annex),
            "stale": bool(stale_telemetry),
            "tp": bool(unknown_transfer_policy),
            "base": bool(unknown_pf2_baseline),
            "conf": bool(conflicting_source),
        }
        sig = hashlib.sha256(canonical_json_dumps(draft).encode("utf-8")).hexdigest()[:10].upper()
        dyn_id = f"DYN-{sig}"
        return cls(
            template_id=dyn_id,
            title=str(title),
            severity=DisruptionSeverity(str(severity).strip().upper()),
            disruptions=entries,
            platform_1_surge=int(platform_1_surge),
            platform_2_surge=int(platform_2_surge),
            lift_pf2_status=FacilityAvailability(str(lift_pf2_status).strip().upper()),
            include_unknown_annex=bool(include_unknown_annex),
            stale_telemetry=bool(stale_telemetry),
            unknown_transfer_policy=bool(unknown_transfer_policy),
            unknown_pf2_baseline=bool(unknown_pf2_baseline),
            conflicting_source=bool(conflicting_source),
            scenario_category=str(scenario_category or "COMPOUND").strip().upper(),
            composition_mode="DYNAMIC_COMPOSED",
            director_source=director_source,
            candidate_adjustment=candidate_adjustment
            or SimulationAdjustmentSpec(
                dwell_absorption_bonus_minutes=2.0,
                staggered_boarding_relief_ratio=0.15,
                pre_transfer_advisory_lead_minutes=4.0,
                adjustment_version="sim-adj-v3.0-default",
            ),
        )

    @classmethod
    def from_template_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        director_source: str = "TEMPLATE_CATALOG",
        candidate_adjustment: SimulationAdjustmentSpec | None = None,
    ) -> "CycleIncidentPlan":
        assert_no_forbidden_pii(raw, "incident_template")
        surge = raw.get("platform_surge") or {}
        if not isinstance(surge, Mapping):
            raise ContractValidationError("INVALID_TEMPLATE", "platform_surge must be an object.")
        raw_disruptions = raw.get("disruptions")
        if not isinstance(raw_disruptions, list) or not raw_disruptions:
            raise ContractValidationError("INVALID_TEMPLATE", "disruptions must be non-empty list.")
        disruptions = tuple(
            ServiceDisruptionEntry(
                disruption_type=str(d.get("disruption_type", "")),
                affected_service_id=str(d.get("affected_service_id", "")),
                origin_station_id=str(d.get("origin_station_id", "")),
                seed_delay_minutes=d.get("seed_delay_minutes", 0),
            )
            for d in raw_disruptions
        )
        return cls(
            template_id=str(raw.get("template_id", "")),
            title=str(raw.get("title", "")),
            severity=DisruptionSeverity(str(raw.get("severity", "MODERATE"))),
            disruptions=disruptions,
            platform_1_surge=int(surge.get("ZONE-PF-1", 0)),
            platform_2_surge=int(surge.get("ZONE-PF-2", 0)),
            lift_pf2_status=FacilityAvailability(str(raw.get("lift_pf2_status", "UNKNOWN"))),
            include_unknown_annex=bool(raw.get("include_unknown_annex", False)),
            stale_telemetry=bool(raw.get("stale_telemetry", False)),
            unknown_transfer_policy=bool(raw.get("unknown_transfer_policy", False)),
            unknown_pf2_baseline=bool(raw.get("unknown_pf2_baseline", False)),
            conflicting_source=bool(raw.get("conflicting_source", False)),
            scenario_category=str(raw.get("scenario_category") or "SEED_TEMPLATE"),
            composition_mode=str(raw.get("composition_mode") or "SEED_TEMPLATE"),
            director_source=director_source,
            candidate_adjustment=candidate_adjustment
            or SimulationAdjustmentSpec(
                dwell_absorption_bonus_minutes=2.0,
                staggered_boarding_relief_ratio=0.15,
                pre_transfer_advisory_lead_minutes=4.0,
                adjustment_version="sim-adj-v3.0-default",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "template_id": self.template_id,
            "title": self.title,
            "severity": self.severity.value,
            "incident_fingerprint": self.incident_fingerprint,
            "disruptions": [d.to_dict() for d in self.disruptions],
            "platform_surge": {
                "ZONE-PF-1": self.platform_1_surge,
                "ZONE-PF-2": self.platform_2_surge,
            },
            "lift_pf2_status": self.lift_pf2_status.value,
            "include_unknown_annex": self.include_unknown_annex,
            "stale_telemetry": self.stale_telemetry,
            "unknown_transfer_policy": self.unknown_transfer_policy,
            "unknown_pf2_baseline": self.unknown_pf2_baseline,
            "conflicting_source": self.conflicting_source,
            "scenario_category": self.scenario_category,
            "composition_mode": self.composition_mode,
            "director_source": self.director_source,
            "candidate_adjustment": self.candidate_adjustment.to_dict(),
        }


def parse_simulation_run_config(body: Mapping[str, Any]) -> tuple[int, int, str]:
    """Validate autonomous run bounds: 6 default, hard cap 20 cycles, min 60s interval."""
    assert_no_forbidden_pii(body, "simulation_run_request")
    raw_max = body.get("max_cycles", DEFAULT_SIMULATION_MAX_CYCLES)
    raw_interval = body.get("interval_seconds", MIN_SIMULATION_INTERVAL_SECONDS)
    raw_template = str(body.get("initial_template_id") or "TPL-02").strip()
    max_cycles = _bounded_int(
        raw_max,
        field_name="max_cycles",
        minimum=1,
        maximum=MAX_SIMULATION_CYCLES_CAP,
    )
    interval_seconds = _bounded_int(
        raw_interval,
        field_name="interval_seconds",
        minimum=MIN_SIMULATION_INTERVAL_SECONDS,
        maximum=MAX_SIMULATION_INTERVAL_SECONDS,
    )
    template_id = validate_opaque_id(raw_template, "initial_template_id")
    return max_cycles, interval_seconds, template_id
