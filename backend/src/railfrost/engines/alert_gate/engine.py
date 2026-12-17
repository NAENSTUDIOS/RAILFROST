"""ALERT GATE — Pure deterministic freshness-aware passenger-information policy evaluator."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from railfrost.domain.constants import (
    ENGINE_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    AlertGateDecision,
    DataMode,
    EngineName,
    EngineStatus,
    FacilityAvailability,
    FreshnessStatus,
    PressureBand,
    TransferRiskBand,
)
from railfrost.engines.base import build_engine_descriptor
from railfrost.provenance.freshness import aggregate_freshness, normalize_utc_iso8601
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import ScenarioContext

ALERT_GATE_RULE_ID = "ALERT_GATE_ELIGIBILITY_POLICY_V2"
DECISION_TABLE_VERSION = "V2_6_PRIORITY_LOCKED"
DISPATCH_STATUS_POLICY_ONLY = "NOT_DISPATCHED_POLICY_ONLY"
ENGINE_DESCRIPTOR = build_engine_descriptor(
    EngineName.ALERT_GATE, ALERT_GATE_RULE_ID, implemented=True
)


def _detect_upstream_contradictions(
    context: ScenarioContext,
    *,
    fogcast_result: EngineResult,
    fogbridge_result: EngineResult,
    platformflow_result: EngineResult,
    journeyguard_result: EngineResult,
) -> list[str]:
    """Detect upstream engine errors, hash/version drift, or contradictory outputs."""
    issues: list[str] = []

    expected = (
        ("fogcast", fogcast_result, EngineName.FOGCAST),
        ("fogbridge", fogbridge_result, EngineName.FOGBRIDGE),
        ("platformflow", platformflow_result, EngineName.PLATFORMFLOW),
        ("journeyguard", journeyguard_result, EngineName.JOURNEYGUARD),
    )
    for slot, res, expected_name in expected:
        if res.engine_name != expected_name:
            issues.append(f"WRONG_ENGINE_IN_SLOT:{slot}:{res.engine_name.value}")
        if res.status == EngineStatus.ERROR:
            issues.append(f"UPSTREAM_ENGINE_ERROR:{expected_name.value}")
        if res.provenance.input_hash != context.input_hash:
            issues.append(f"INPUT_HASH_MISMATCH:{expected_name.value}")
        if res.provenance.dataset_version != context.dataset_version:
            issues.append(f"DATASET_VERSION_MISMATCH:{expected_name.value}")
        if res.provenance.engine_bundle_version != context.engine_bundle_version:
            issues.append(f"BUNDLE_VERSION_MISMATCH:{expected_name.value}")

    if fogcast_result.status == EngineStatus.UNKNOWN:
        if fogbridge_result.status == EngineStatus.OK:
            issues.append("CONTRADICTION:FOGCAST_UNKNOWN_WITH_OK_FOGBRIDGE")
        if platformflow_result.status == EngineStatus.OK:
            issues.append("CONTRADICTION:FOGCAST_UNKNOWN_WITH_OK_PLATFORMFLOW")

    risk_band = str(fogbridge_result.result.get("risk_band", UNKNOWN_VALUE))
    buffer_val = fogbridge_result.result.get("buffer_after_minimum")
    if isinstance(buffer_val, (int, float)) and not isinstance(buffer_val, bool):
        expected_band = (
            TransferRiskBand.SAFE.value
            if buffer_val >= 15.0
            else (TransferRiskBand.TIGHT.value if buffer_val >= 0.0 else TransferRiskBand.AT_RISK.value)
        )
        if risk_band != expected_band:
            issues.append(
                f"CONTRADICTION:FOGBRIDGE_BAND_{risk_band}_MISMATCHES_BUFFER_{buffer_val}"
            )

    if (
        context.passenger_routing_preferences.step_free_required
        and journeyguard_result.result.get("route_status") == "ROUTE_FOUND"
    ):
        for step in journeyguard_result.result.get("steps", []):
            if not isinstance(step, Mapping):
                continue
            if not step.get("step_free", False) or (
                step.get("availability_status") != FacilityAvailability.AVAILABLE.value
            ):
                issues.append("CONTRADICTION:STEP_FREE_ROUTE_CONTAINS_UNVERIFIED_OR_STAIRS_EDGE")
                break

    return issues


class AlertGatePolicyEvaluator:
    """Step 5 pure deterministic six-priority eligibility policy evaluator."""

    descriptor = ENGINE_DESCRIPTOR

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        fogbridge_result: EngineResult,
        platformflow_result: EngineResult,
        journeyguard_result: EngineResult,
        sns_transport_enabled: bool = False,
        generated_at: str | None = None,
    ) -> EngineResult:
        """Evaluate eligibility decision strictly without sending or claiming message delivery."""
        output_ts = normalize_utc_iso8601(generated_at or context.occurred_at)

        upstream_freshness = {
            "context_overall": context.overall_freshness_status.value,
            "fogcast": fogcast_result.provenance.freshness_status.value,
            "fogbridge": fogbridge_result.provenance.freshness_status.value,
            "platformflow": platformflow_result.provenance.freshness_status.value,
            "journeyguard": journeyguard_result.provenance.freshness_status.value,
        }
        critical_freshness = aggregate_freshness(
            [
                context.overall_freshness_status,
                fogcast_result.provenance.freshness_status,
                fogbridge_result.provenance.freshness_status,
                platformflow_result.provenance.freshness_status,
                journeyguard_result.provenance.freshness_status,
            ]
        )

        contradictions = _detect_upstream_contradictions(
            context,
            fogcast_result=fogcast_result,
            fogbridge_result=fogbridge_result,
            platformflow_result=platformflow_result,
            journeyguard_result=journeyguard_result,
        )

        risk_band = str(fogbridge_result.result.get("risk_band", UNKNOWN_VALUE))
        fogbridge_unknown = (
            fogbridge_result.status == EngineStatus.UNKNOWN
            or risk_band == TransferRiskBand.UNKNOWN.value
        )

        zone_estimates = [
            z
            for z in platformflow_result.result.get("zone_estimates", [])
            if isinstance(z, Mapping)
        ]
        transfer_station_id = context.transfer_requirements.transfer_station_id
        transfer_zones = [
            z for z in zone_estimates if z.get("station_id") == transfer_station_id
        ]
        inspected_zones = transfer_zones if transfer_zones else zone_estimates

        zone_bands = [
            str(z.get("pressure_band", PressureBand.UNKNOWN.value))
            for z in inspected_zones
        ]
        has_high_or_critical_pressure = any(
            band in {PressureBand.HIGH.value, PressureBand.CRITICAL.value}
            for band in zone_bands
        )
        has_unknown_pressure = (
            platformflow_result.status == EngineStatus.UNKNOWN
            or not inspected_zones
            or any(band == PressureBand.UNKNOWN.value for band in zone_bands)
        )

        route_status = str(journeyguard_result.result.get("route_status", UNKNOWN_VALUE))
        step_free_required = context.passenger_routing_preferences.step_free_required
        step_free_blocked_or_unknown = (
            step_free_required and route_status != "ROUTE_FOUND"
        )
        has_unknown_freshness = critical_freshness == FreshnessStatus.UNKNOWN

        # Explicit Priority-4 boolean grouping (must remain transparent and testable).
        material_risk = (
            risk_band in {TransferRiskBand.AT_RISK.value, TransferRiskBand.TIGHT.value}
            or has_high_or_critical_pressure
        )
        incomplete_context = (
            route_status != "ROUTE_FOUND"
            or has_unknown_freshness
            or has_unknown_pressure
        )
        priority_4_triggered = material_risk and incomplete_context

        # Apply the locked 6-priority decision table in strict top-to-bottom order.
        reason_codes: list[str] = []
        if contradictions:
            priority_matched = 1
            decision = AlertGateDecision.SUPPRESS
            status = EngineStatus.SUPPRESS
            reason_codes.extend(["UPSTREAM_ERROR_OR_CONTRADICTION", *contradictions])
        elif critical_freshness == FreshnessStatus.STALE:
            priority_matched = 2
            decision = AlertGateDecision.SUPPRESS
            status = EngineStatus.SUPPRESS
            reason_codes.append("STALE_CRITICAL_TELEMETRY")
        elif step_free_blocked_or_unknown or (has_unknown_freshness and fogbridge_unknown):
            priority_matched = 3
            if step_free_blocked_or_unknown:
                reason_codes.append("UNKNOWN_ACCESSIBILITY_ROUTE")
            if has_unknown_freshness and fogbridge_unknown:
                reason_codes.append("INSUFFICIENT_FRESHNESS_AND_TRANSFER_UNKNOWN")
            if step_free_blocked_or_unknown or material_risk:
                decision = AlertGateDecision.REVIEW_REQUIRED
                status = EngineStatus.REVIEW_REQUIRED
            else:
                decision = AlertGateDecision.UNKNOWN
                status = EngineStatus.UNKNOWN
        elif priority_4_triggered:
            priority_matched = 4
            decision = AlertGateDecision.REVIEW_REQUIRED
            status = EngineStatus.REVIEW_REQUIRED
            reason_codes.append("MATERIAL_RISK_WITHOUT_COMPLETE_CONTEXT")
            if has_unknown_pressure:
                reason_codes.append("UNKNOWN_STATION_PRESSURE")
            if has_unknown_freshness:
                reason_codes.append("UNKNOWN_SOURCE_FRESHNESS")
            if route_status != "ROUTE_FOUND":
                reason_codes.append("UNVERIFIED_STATION_ROUTE")
        elif fogbridge_unknown or has_unknown_freshness:
            priority_matched = 5
            decision = AlertGateDecision.UNKNOWN
            status = EngineStatus.UNKNOWN
            reason_codes.append("INSUFFICIENT_CLASSIFICATION_DATA")
            if fogbridge_unknown:
                reason_codes.append("UNKNOWN_TRANSFER_RISK")
            if has_unknown_freshness:
                reason_codes.append("UNKNOWN_SOURCE_FRESHNESS")
        else:
            priority_matched = 6
            decision = AlertGateDecision.PASSENGER_INFO
            status = EngineStatus.PASSENGER_INFO
            reason_codes.append("ELIGIBLE_DETERMINISTIC_NOTICE")

        notification_eligible = decision == AlertGateDecision.PASSENGER_INFO

        # Safeguard: distinguish connection-status notice from route-navigation instruction and crowd advice.
        connection_notice: dict[str, Any] = {
            "included": notification_eligible and not fogbridge_unknown,
            "risk_band": risk_band,
            "remaining_transfer_minutes": fogbridge_result.result.get(
                "remaining_transfer_minutes", UNKNOWN_VALUE
            ),
            "buffer_after_minimum": fogbridge_result.result.get(
                "buffer_after_minimum", UNKNOWN_VALUE
            ),
            "summary": (
                f"Connection {context.transfer_requirements.from_service_id} -> "
                f"{context.transfer_requirements.to_service_id} at {transfer_station_id} "
                f"is {risk_band}."
                if notification_eligible and not fogbridge_unknown
                else "Connection notice withheld by Alert Gate policy."
            ),
        }

        verified_route_steps = (
            list(journeyguard_result.result.get("steps", []))
            if route_status == "ROUTE_FOUND"
            else []
        )
        include_route_guidance = notification_eligible and route_status == "ROUTE_FOUND"
        route_guidance: dict[str, Any] = {
            "included": include_route_guidance,
            "route_status": route_status,
            "step_free_required": step_free_required,
            "steps": verified_route_steps if include_route_guidance else [],
            "excluded_unknown_edges": list(
                journeyguard_result.result.get("excluded_unknown_edges", [])
            ),
            "note": (
                "Verified station route steps included."
                if include_route_guidance
                else "No route-navigation instruction included because route is unverified or notice was withheld."
            ),
        }

        # Safeguard: UNKNOWN station pressure must remain UNKNOWN; never generate crowd advice on UNKNOWN pressure.
        if has_unknown_pressure:
            crowd_advisory: dict[str, Any] = {
                "included": False,
                "pressure_status": PressureBand.UNKNOWN.value,
                "zone_bands": {
                    str(z.get("zone_id")): str(z.get("pressure_band", UNKNOWN_VALUE))
                    for z in inspected_zones
                },
                "summary": "Station pressure is UNKNOWN; crowd-based advice is withheld.",
            }
        else:
            known_summary_parts = [
                f"{z.get('zone_id')}={z.get('pressure_band')}"
                for z in inspected_zones
            ]
            crowd_advisory = {
                "included": notification_eligible,
                "pressure_status": "CLASSIFIED",
                "zone_bands": {
                    str(z.get("zone_id")): str(z.get("pressure_band", UNKNOWN_VALUE))
                    for z in inspected_zones
                },
                "summary": (
                    f"Simulated zone pressure at {transfer_station_id}: {', '.join(known_summary_parts)}."
                    if notification_eligible
                    else "Crowd advisory withheld by Alert Gate policy."
                ),
            }

        warnings: list[str] = []
        if critical_freshness != FreshnessStatus.FRESH:
            warnings.append(f"ALERT_GATE_INPUT_FRESHNESS_{critical_freshness.value}")
        if has_unknown_pressure:
            warnings.append("STATION_PRESSURE_CONTAINS_UNKNOWN")
        if step_free_blocked_or_unknown:
            warnings.append("NO_VERIFIED_STEP_FREE_ROUTE")
        if contradictions:
            warnings.extend(contradictions)

        limitations = [
            "Alert Gate is a pure deterministic policy evaluator; eligibility never implies message delivery.",
            f"Notification transport remains separate ({DISPATCH_STATUS_POLICY_ONLY}).",
            "Prototype policy thresholds and simulated inputs do not guarantee railway connections or facility availability.",
        ]

        explanation = (
            f"Alert Gate matched Priority {priority_matched} -> {decision.value} "
            f"(notification_eligible={notification_eligible}, dispatch_status={DISPATCH_STATUS_POLICY_ONLY}, "
            f"freshness={critical_freshness.value}, risk_band={risk_band}, route_status={route_status}, "
            f"reasons={', '.join(reason_codes)})."
        )

        return EngineResult.build(
            engine_name=EngineName.ALERT_GATE,
            status=status,
            result={
                "decision": decision.value,
                "notification_eligible": notification_eligible,
                "dispatch_status": DISPATCH_STATUS_POLICY_ONLY,
                "delivered": False,
                "sns_transport_enabled": bool(sns_transport_enabled),
                "decision_table_version": DECISION_TABLE_VERSION,
                "priority_evaluated": priority_matched,
                "reason_codes": reason_codes,
                "input_freshness_summary": upstream_freshness,
                "overall_freshness_status": critical_freshness.value,
                "priority_4_flags": {
                    "material_risk": material_risk,
                    "incomplete_context": incomplete_context,
                    "triggered": priority_4_triggered,
                },
                "connection_notice": connection_notice,
                "route_guidance": route_guidance,
                "crowd_advisory": crowd_advisory,
            },
            explanation=explanation,
            warnings=sorted(set(warnings)),
            limitations=limitations,
            generated_at=output_ts,
            input_hash=context.input_hash,
            freshness_status=critical_freshness,
            source_id=f"alert-gate:{context.scenario_id}",
            source_timestamp=context.occurred_at,
            rule_id=ALERT_GATE_RULE_ID,
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            engine_version=ENGINE_BUNDLE_VERSION,
        )


def evaluate(
    context: ScenarioContext,
    *,
    fogcast_result: EngineResult,
    fogbridge_result: EngineResult,
    platformflow_result: EngineResult,
    journeyguard_result: EngineResult,
    sns_transport_enabled: bool = False,
    generated_at: str | None = None,
) -> EngineResult:
    """Module-level functional entry point for Alert Gate."""
    return AlertGatePolicyEvaluator().evaluate(
        context,
        fogcast_result=fogcast_result,
        fogbridge_result=fogbridge_result,
        platformflow_result=platformflow_result,
        journeyguard_result=journeyguard_result,
        sns_transport_enabled=sns_transport_enabled,
        generated_at=generated_at,
    )
