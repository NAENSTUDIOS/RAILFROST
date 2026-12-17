"""FOGCAST — Pure deterministic corridor delay propagation engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import math
from typing import Any

from railfrost.domain.constants import (
    ENGINE_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    DataMode,
    EngineName,
    EngineStatus,
    FreshnessStatus,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.engines.base import build_engine_descriptor
from railfrost.provenance.freshness import (
    aggregate_freshness,
    format_utc_iso8601,
    normalize_utc_iso8601,
    parse_utc_iso8601,
)
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import ScenarioContext, ServiceLegSnapshot

FOGCAST_RULE_ID = "FOGCAST_CORRIDOR_PROPAGATION_V2"
ENGINE_DESCRIPTOR = build_engine_descriptor(
    EngineName.FOGCAST, FOGCAST_RULE_ID, implemented=True
)


def _validate_non_negative_float(value: float, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(
            "INVALID_PROPAGATION_PARAMETER",
            f"Parameter '{field_name}' must be a finite non-negative number.",
        )
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise ContractValidationError(
            "INVALID_PROPAGATION_PARAMETER",
            f"Parameter '{field_name}' must be finite and non-negative.",
        )
    return numeric


def _validate_non_negative_int(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractValidationError(
            "INVALID_PROPAGATION_PARAMETER",
            f"Parameter '{field_name}' must be a non-negative integer.",
        )
    return value


def _lookup_source_freshness(
    context: ScenarioContext, source_id: str, source_timestamp: str | None
) -> FreshnessStatus:
    for rec in context.source_freshness_metadata:
        if rec.source_id == source_id and rec.source_timestamp == source_timestamp:
            return rec.freshness_status
    return FreshnessStatus.UNKNOWN


def _build_leg_estimate(
    leg: ServiceLegSnapshot,
    *,
    dep_delay_minutes: float,
    arr_delay_minutes: float,
    status: str,
) -> dict[str, Any]:
    dep_dt = parse_utc_iso8601(leg.scheduled_departure_utc) + timedelta(
        minutes=dep_delay_minutes
    )
    arr_dt = parse_utc_iso8601(leg.scheduled_arrival_utc) + timedelta(
        minutes=arr_delay_minutes
    )
    return {
        "service_id": leg.service_id,
        "leg_index": leg.leg_index,
        "from_station_id": leg.from_station_id,
        "to_station_id": leg.to_station_id,
        "scheduled_departure_utc": leg.scheduled_departure_utc,
        "scheduled_arrival_utc": leg.scheduled_arrival_utc,
        "predicted_departure_utc": format_utc_iso8601(dep_dt),
        "predicted_arrival_utc": format_utc_iso8601(arr_dt),
        "departure_delay_minutes": dep_delay_minutes,
        "estimated_delay_minutes": arr_delay_minutes,
        "scheduled_dwell_minutes": leg.scheduled_dwell_minutes,
        "minimum_turnaround_minutes": leg.minimum_turnaround_minutes,
        "status": status,
    }


class FogcastCorridorEngine:
    """Step 1 pure-Python deterministic corridor delay propagation engine."""

    descriptor = ENGINE_DESCRIPTOR

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        propagation_factor: float = 0.85,
        recovery_allowance_minutes: float = 4.0,
        hard_delay_cap_minutes: float = 240.0,
        min_dwell_minutes: int = 2,
        generated_at: str | None = None,
    ) -> EngineResult:
        """Propagate seed delay deterministically along the affected service legs."""
        factor = _validate_non_negative_float(propagation_factor, "propagation_factor")
        recovery = _validate_non_negative_float(
            recovery_allowance_minutes, "recovery_allowance_minutes"
        )
        hard_cap = _validate_non_negative_float(
            hard_delay_cap_minutes, "hard_delay_cap_minutes"
        )
        dwell_min = _validate_non_negative_int(min_dwell_minutes, "min_dwell_minutes")
        output_ts = normalize_utc_iso8601(generated_at or context.occurred_at)

        legs_by_service: dict[str, list[ServiceLegSnapshot]] = defaultdict(list)
        for leg in context.service_timeline:
            legs_by_service[leg.service_id].append(leg)
        for svc_legs in legs_by_service.values():
            svc_legs.sort(key=lambda item: item.leg_index)

        service_freshness = aggregate_freshness(
            [
                _lookup_source_freshness(context, leg.source_id, leg.source_timestamp)
                for leg in context.service_timeline
            ]
        )
        primary_leg = context.service_timeline[0]
        source_id = primary_leg.source_id
        source_ts = primary_leg.source_timestamp
        if any(
            leg.source_id != source_id or leg.source_timestamp != source_ts
            for leg in context.service_timeline
        ):
            source_id = f"corridor:{context.corridor_id}:service_timeline"
            valid_timestamps = [
                leg.source_timestamp
                for leg in context.service_timeline
                if leg.source_timestamp is not None
            ]
            source_ts = min(valid_timestamps) if len(valid_timestamps) == len(context.service_timeline) else None

        limitations = [
            "Cross-service delay propagation is not modelled; only legs on the affected service sequence are propagated.",
            "Delay windows are deterministic scenario estimates, not statistical confidence intervals.",
        ]
        warnings: list[str] = []
        if service_freshness != FreshnessStatus.FRESH:
            warnings.append(f"SERVICE_TIMELINE_FRESHNESS_{service_freshness.value}")

        affected_service = context.disruption.affected_service_id
        origin_station = context.disruption.origin_station_id
        seed_delay = context.disruption.seed_delay_minutes

        target_legs = legs_by_service.get(affected_service, [])
        seed_positions = [
            idx
            for idx, leg in enumerate(target_legs)
            if leg.from_station_id == origin_station
        ]

        if len(seed_positions) == 0:
            warnings.append("ABSENT_SEED_LEG")
            return EngineResult.build(
                engine_name=EngineName.FOGCAST,
                status=EngineStatus.UNKNOWN,
                result={
                    "affected_stations": [],
                    "leg_estimates": [],
                    "propagation_trace": [
                        f"Seed leg absent: no leg for service {affected_service} departs {origin_station}."
                    ],
                    "parameters": {
                        "propagation_factor": factor,
                        "recovery_allowance_minutes": recovery,
                        "hard_delay_cap_minutes": hard_cap,
                        "min_dwell_minutes": dwell_min,
                    },
                    "note": "SCENARIO_ESTIMATE_NOT_STATISTICAL_CI",
                },
                explanation=(
                    f"FOGCAST could not locate a seed leg for service {affected_service} "
                    f"originating at {origin_station}; returning UNKNOWN."
                ),
                warnings=warnings,
                limitations=limitations,
                generated_at=output_ts,
                input_hash=context.input_hash,
                freshness_status=service_freshness,
                source_id=source_id,
                source_timestamp=source_ts,
                rule_id=FOGCAST_RULE_ID,
                data_mode=DataMode.ESTIMATED_SIMULATION,
                dataset_version=context.dataset_version,
                engine_bundle_version=context.engine_bundle_version,
                engine_version=ENGINE_BUNDLE_VERSION,
            )

        if len(seed_positions) > 1:
            warnings.append("AMBIGUOUS_SEED_LEG")
            return EngineResult.build(
                engine_name=EngineName.FOGCAST,
                status=EngineStatus.UNKNOWN,
                result={
                    "affected_stations": [],
                    "leg_estimates": [],
                    "propagation_trace": [
                        f"Ambiguous seed leg: {len(seed_positions)} legs for {affected_service} depart {origin_station}."
                    ],
                    "parameters": {
                        "propagation_factor": factor,
                        "recovery_allowance_minutes": recovery,
                        "hard_delay_cap_minutes": hard_cap,
                        "min_dwell_minutes": dwell_min,
                    },
                    "note": "SCENARIO_ESTIMATE_NOT_STATISTICAL_CI",
                },
                explanation=(
                    f"FOGCAST found {len(seed_positions)} candidate seed legs for {affected_service} "
                    f"at {origin_station}; refusing to guess and returning UNKNOWN."
                ),
                warnings=warnings,
                limitations=limitations,
                generated_at=output_ts,
                input_hash=context.input_hash,
                freshness_status=service_freshness,
                source_id=source_id,
                source_timestamp=source_ts,
                rule_id=FOGCAST_RULE_ID,
                data_mode=DataMode.ESTIMATED_SIMULATION,
                dataset_version=context.dataset_version,
                engine_bundle_version=context.engine_bundle_version,
                engine_version=ENGINE_BUNDLE_VERSION,
            )

        seed_pos = seed_positions[0]
        leg_estimates: list[dict[str, Any]] = []
        trace: list[str] = []
        affected_stations: list[str] = []

        def _mark_affected(station_id: str) -> None:
            if station_id not in affected_stations:
                affected_stations.append(station_id)

        for service_id in sorted(legs_by_service.keys()):
            svc_legs = legs_by_service[service_id]
            if service_id != affected_service:
                for leg in svc_legs:
                    leg_estimates.append(
                        _build_leg_estimate(
                            leg,
                            dep_delay_minutes=0.0,
                            arr_delay_minutes=0.0,
                            status="UNAFFECTED_NO_CROSS_SERVICE_PROPAGATION",
                        )
                    )
                trace.append(
                    f"Service {service_id} unaffected ({len(svc_legs)} leg(s)); cross-service propagation is not modelled."
                )
                continue

            if seed_delay == 0.0:
                for leg in svc_legs:
                    leg_estimates.append(
                        _build_leg_estimate(
                            leg,
                            dep_delay_minutes=0.0,
                            arr_delay_minutes=0.0,
                            status="ON_TIME_ZERO_SEED_DELAY",
                        )
                    )
                trace.append(
                    f"Service {service_id} seed_delay_minutes=0.0 at {origin_station}; all legs remain on schedule."
                )
                continue

            prev_arr_delay = 0.0
            prev_leg: ServiceLegSnapshot | None = None
            broken_chain = False

            for idx, leg in enumerate(svc_legs):
                if idx < seed_pos:
                    leg_estimates.append(
                        _build_leg_estimate(
                            leg,
                            dep_delay_minutes=0.0,
                            arr_delay_minutes=0.0,
                            status="UPSTREAM_BEFORE_SEED",
                        )
                    )
                    trace.append(
                        f"{leg.service_id} leg {leg.leg_index} ({leg.from_station_id}->{leg.to_station_id}) precedes seed station {origin_station}; delay=0.0m."
                    )
                    continue

                if idx == seed_pos:
                    dep_delay = round(min(seed_delay, hard_cap), 2)
                    arr_delay = dep_delay
                    if seed_delay > hard_cap:
                        warnings.append("SEED_DELAY_CAPPED")
                    leg_estimates.append(
                        _build_leg_estimate(
                            leg,
                            dep_delay_minutes=dep_delay,
                            arr_delay_minutes=arr_delay,
                            status="SEED_DELAY_APPLIED",
                        )
                    )
                    if dep_delay > 0:
                        _mark_affected(leg.from_station_id)
                    if arr_delay > 0:
                        _mark_affected(leg.to_station_id)
                    trace.append(
                        f"{leg.service_id} leg {leg.leg_index} ({leg.from_station_id}->{leg.to_station_id}): "
                        f"seed_departure_delay=min({seed_delay}, {hard_cap})={dep_delay}m, "
                        f"seed_arrival_delay={arr_delay}m (propagation factor and recovery not applied to seed leg)."
                    )
                    prev_arr_delay = arr_delay
                    prev_leg = leg
                    continue

                if broken_chain or (
                    prev_leg is not None and leg.from_station_id != prev_leg.to_station_id
                ):
                    if not broken_chain:
                        broken_chain = True
                        warnings.append("DISCONNECTED_SERVICE_LEG_GAP")
                    leg_estimates.append(
                        _build_leg_estimate(
                            leg,
                            dep_delay_minutes=0.0,
                            arr_delay_minutes=0.0,
                            status="DISCONNECTED_IN_SERVICE",
                        )
                    )
                    trace.append(
                        f"{leg.service_id} leg {leg.leg_index} ({leg.from_station_id}->{leg.to_station_id}) disconnected from prior station; delay not propagated."
                    )
                    continue

                assert prev_leg is not None
                absorbable_dwell_slack = float(
                    max(0, prev_leg.scheduled_dwell_minutes - dwell_min)
                )
                raw_next = prev_arr_delay * factor - recovery - absorbable_dwell_slack
                dep_delay = round(min(hard_cap, max(0.0, raw_next)), 2)
                arr_delay = dep_delay
                if raw_next > hard_cap:
                    warnings.append("DOWNSTREAM_DELAY_CAPPED")
                status_label = "PROPAGATED" if arr_delay > 0 else "RECOVERED"
                leg_estimates.append(
                    _build_leg_estimate(
                        leg,
                        dep_delay_minutes=dep_delay,
                        arr_delay_minutes=arr_delay,
                        status=status_label,
                    )
                )
                if dep_delay > 0:
                    _mark_affected(leg.from_station_id)
                if arr_delay > 0:
                    _mark_affected(leg.to_station_id)
                trace.append(
                    f"{leg.service_id} leg {leg.leg_index} ({leg.from_station_id}->{leg.to_station_id}): "
                    f"absorbable_dwell_slack=max(0, {prev_leg.scheduled_dwell_minutes}-{dwell_min})={absorbable_dwell_slack}m, "
                    f"next_departure_delay=min({hard_cap}, max(0, {prev_arr_delay}*{factor}-{recovery}-{absorbable_dwell_slack}))={dep_delay}m, "
                    f"next_arrival_delay={arr_delay}m ({status_label})."
                )
                prev_arr_delay = arr_delay
                prev_leg = leg

        explanation = (
            f"FOGCAST propagated {seed_delay}m seed fog delay on {affected_service} from {origin_station} "
            f"(factor={factor}, recovery={recovery}m, cap={hard_cap}m, min_dwell={dwell_min}m) across "
            f"{len(target_legs)} service leg(s); {len(affected_stations)} station(s) affected."
        )

        return EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={
                "affected_stations": affected_stations,
                "leg_estimates": leg_estimates,
                "propagation_trace": trace,
                "parameters": {
                    "propagation_factor": factor,
                    "recovery_allowance_minutes": recovery,
                    "hard_delay_cap_minutes": hard_cap,
                    "min_dwell_minutes": dwell_min,
                },
                "note": "SCENARIO_ESTIMATE_NOT_STATISTICAL_CI",
            },
            explanation=explanation,
            warnings=sorted(set(warnings)),
            limitations=limitations,
            generated_at=output_ts,
            input_hash=context.input_hash,
            freshness_status=service_freshness,
            source_id=source_id,
            source_timestamp=source_ts,
            rule_id=FOGCAST_RULE_ID,
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            engine_version=ENGINE_BUNDLE_VERSION,
        )


def evaluate(
    context: ScenarioContext,
    *,
    propagation_factor: float = 0.85,
    recovery_allowance_minutes: float = 4.0,
    hard_delay_cap_minutes: float = 240.0,
    min_dwell_minutes: int = 2,
    generated_at: str | None = None,
) -> EngineResult:
    """Module-level functional entry point for FOGCAST."""
    return FogcastCorridorEngine().evaluate(
        context,
        propagation_factor=propagation_factor,
        recovery_allowance_minutes=recovery_allowance_minutes,
        hard_delay_cap_minutes=hard_delay_cap_minutes,
        min_dwell_minutes=min_dwell_minutes,
        generated_at=generated_at,
    )
