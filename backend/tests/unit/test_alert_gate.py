"""Unit tests for Alert Gate six-priority eligibility policy and safeguards."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import build_sample_scenario_context  # noqa: E402
from railfrost.domain.constants import (  # noqa: E402
    AlertGateDecision,
    EngineName,
    EngineStatus,
    FreshnessStatus,
    PressureBand,
    SIMULATION_DATASET_VERSION,
    TransferRiskBand,
    UNKNOWN_VALUE,
)
from railfrost.engines.alert_gate import (  # noqa: E402
    DISPATCH_STATUS_POLICY_ONLY,
    evaluate as evaluate_alert_gate,
)
from railfrost.schemas.results import EngineResult  # noqa: E402
from railfrost.schemas.scenario import PassengerRoutingPreferences, ScenarioContext  # noqa: E402


def _make_engine_res(
    ctx: ScenarioContext,
    name: EngineName,
    *,
    status: EngineStatus = EngineStatus.OK,
    freshness: FreshnessStatus = FreshnessStatus.FRESH,
    result: dict | None = None,
    input_hash: str | None = None,
    dataset_version: str | None = None,
) -> EngineResult:
    return EngineResult.build(
        engine_name=name,
        status=status,
        result=result or {},
        explanation=f"{name.value} test stub output.",
        generated_at="2026-12-17T03:06:00Z",
        dataset_version=dataset_version or ctx.dataset_version,
        input_hash=input_hash or ctx.input_hash,
        freshness_status=freshness,
        limitations=["Test fixture limitation."],
        source_id="test-src",
        source_timestamp="2026-12-17T03:00:00Z" if freshness == FreshnessStatus.FRESH else None,
        rule_id=f"{name.value}_TEST",
    )


class AlertGateTests(unittest.TestCase):
    def _fresh_ctx(
        self,
        *,
        step_free_required: bool = True,
        dataset_version: str | None = None,
    ) -> ScenarioContext:
        base = build_sample_scenario_context(
            seed_delay_minutes=10.0,
            step_free_required=step_free_required,
            include_unknown_fixtures=False,
        )
        return ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=PassengerRoutingPreferences(
                step_free_required=step_free_required,
                avoid_crowded_zones=True,
            ),
            zone_baseline_data=base.zone_baseline_data,
            capacity_metadata=base.capacity_metadata,
            dataset_version=dataset_version or base.dataset_version,
        )

    def test_priority_1_upstream_errors_and_contradictions_suppress(self) -> None:
        ctx = self._fresh_ctx()
        fc_unknown = _make_engine_res(ctx, EngineName.FOGCAST, status=EngineStatus.UNKNOWN)
        fb_ok = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            status=EngineStatus.OK,
            result={"risk_band": TransferRiskBand.SAFE.value, "buffer_after_minimum": 20.0},
        )
        pf_ok = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            status=EngineStatus.OK,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"}]},
        )
        jg_ok = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            status=EngineStatus.OK,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E1", "step_free": True, "availability_status": "AVAILABLE"}]},
        )
        res = evaluate_alert_gate(
            ctx,
            fogcast_result=fc_unknown,
            fogbridge_result=fb_ok,
            platformflow_result=pf_ok,
            journeyguard_result=jg_ok,
        )
        self.assertEqual(res.status, EngineStatus.SUPPRESS)
        self.assertEqual(res.result["priority_evaluated"], 1)
        self.assertFalse(res.result["notification_eligible"])
        self.assertEqual(res.result["dispatch_status"], DISPATCH_STATUS_POLICY_ONLY)
        self.assertFalse(res.result["delivered"])

        # Contradictory FOGBRIDGE band vs buffer arithmetic
        fc_ok = _make_engine_res(ctx, EngineName.FOGCAST, status=EngineStatus.OK)
        fb_bad_band = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            status=EngineStatus.OK,
            result={"risk_band": "SAFE", "buffer_after_minimum": -4.0},
        )
        res_bad_band = evaluate_alert_gate(
            ctx,
            fogcast_result=fc_ok,
            fogbridge_result=fb_bad_band,
            platformflow_result=pf_ok,
            journeyguard_result=jg_ok,
        )
        self.assertEqual(res_bad_band.result["priority_evaluated"], 1)
        self.assertEqual(res_bad_band.status, EngineStatus.SUPPRESS)

        # Contradictory step_free route containing stairs
        jg_stairs = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            status=EngineStatus.OK,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E-STAIRS", "step_free": False, "availability_status": "AVAILABLE"}]},
        )
        res_bad_route = evaluate_alert_gate(
            ctx,
            fogcast_result=fc_ok,
            fogbridge_result=fb_ok,
            platformflow_result=pf_ok,
            journeyguard_result=jg_stairs,
        )
        self.assertEqual(res_bad_route.result["priority_evaluated"], 1)
        self.assertEqual(res_bad_route.status, EngineStatus.SUPPRESS)

    def test_priority_2_stale_telemetry_suppresses(self) -> None:
        stale_ctx = build_sample_scenario_context(
            include_unknown_fixtures=False,
            service_source_timestamp="2026-12-17T01:00:00Z",
        )
        fc = _make_engine_res(stale_ctx, EngineName.FOGCAST, freshness=FreshnessStatus.STALE)
        fb = _make_engine_res(
            stale_ctx,
            EngineName.FOGBRIDGE,
            freshness=FreshnessStatus.STALE,
            result={"risk_band": "SAFE", "buffer_after_minimum": 20.0},
        )
        pf = _make_engine_res(
            stale_ctx,
            EngineName.PLATFORMFLOW,
            freshness=FreshnessStatus.STALE,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"}]},
        )
        jg = _make_engine_res(
            stale_ctx,
            EngineName.JOURNEYGUARD,
            freshness=FreshnessStatus.STALE,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E1", "step_free": True, "availability_status": "AVAILABLE"}]},
        )
        res = evaluate_alert_gate(
            stale_ctx,
            fogcast_result=fc,
            fogbridge_result=fb,
            platformflow_result=pf,
            journeyguard_result=jg,
            sns_transport_enabled=True,
        )
        self.assertEqual(res.status, EngineStatus.SUPPRESS)
        self.assertEqual(res.result["priority_evaluated"], 2)
        self.assertFalse(res.result["notification_eligible"])
        self.assertEqual(res.result["dispatch_status"], DISPATCH_STATUS_POLICY_ONLY)
        self.assertFalse(res.result["delivered"])

    def test_priority_3_blocks_unknown_step_free_route_or_unknown_transfer_with_unknown_freshness(self) -> None:
        ctx = self._fresh_ctx(step_free_required=True)
        fc = _make_engine_res(ctx, EngineName.FOGCAST)
        fb = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            result={"risk_band": "SAFE", "buffer_after_minimum": 20.0},
        )
        pf = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-2", "pressure_band": "NORMAL"}]},
        )
        jg_no_step_free = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            status=EngineStatus.UNKNOWN,
            result={"route_status": "NO_KNOWN_STEP_FREE_ROUTE", "steps": [], "excluded_unknown_edges": ["EDGE-LIFT-PF2"]},
        )
        res = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb,
            platformflow_result=pf,
            journeyguard_result=jg_no_step_free,
        )
        self.assertEqual(res.status, EngineStatus.REVIEW_REQUIRED)
        self.assertEqual(res.result["priority_evaluated"], 3)
        self.assertFalse(res.result["route_guidance"]["included"])
        self.assertEqual(res.result["route_guidance"]["steps"], [])

    def test_priority_4_explicit_boolean_grouping_material_risk_and_incomplete_context(self) -> None:
        ctx = self._fresh_ctx(step_free_required=False)
        fc = _make_engine_res(ctx, EngineName.FOGCAST)

        # Case A: material_risk=True (AT_RISK) AND incomplete_context=True (UNKNOWN zone pressure) -> Priority 4 REVIEW_REQUIRED
        fb_risk = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            result={"risk_band": "AT_RISK", "buffer_after_minimum": -5.0},
        )
        pf_unknown = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-WAITING-ANNEX", "pressure_band": "UNKNOWN"}]},
        )
        jg_ok = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E1", "step_free": True, "availability_status": "AVAILABLE"}]},
        )
        res_p4 = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb_risk,
            platformflow_result=pf_unknown,
            journeyguard_result=jg_ok,
        )
        self.assertEqual(res_p4.status, EngineStatus.REVIEW_REQUIRED)
        self.assertEqual(res_p4.result["priority_evaluated"], 4)
        self.assertEqual(
            res_p4.result["priority_4_flags"],
            {"material_risk": True, "incomplete_context": True, "triggered": True},
        )
        self.assertFalse(res_p4.result["crowd_advisory"]["included"])
        self.assertEqual(res_p4.result["crowd_advisory"]["pressure_status"], PressureBand.UNKNOWN.value)

        # Case B: material_risk=True (HIGH pressure) AND incomplete_context=True (NO_KNOWN_ROUTE) -> Priority 4
        pf_high = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "HIGH"}]},
        )
        jg_no_route = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            status=EngineStatus.UNKNOWN,
            result={"route_status": "NO_KNOWN_ROUTE", "steps": []},
        )
        fb_safe = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            result={"risk_band": "SAFE", "buffer_after_minimum": 20.0},
        )
        res_p4_pressure = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb_safe,
            platformflow_result=pf_high,
            journeyguard_result=jg_no_route,
        )
        self.assertEqual(res_p4_pressure.result["priority_evaluated"], 4)
        self.assertEqual(res_p4_pressure.status, EngineStatus.REVIEW_REQUIRED)

        # Case C: material_risk=False (SAFE + NORMAL) while incomplete_context=True (UNKNOWN pressure) -> does NOT trigger P4
        pf_mixed_unknown = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            result={
                "zone_estimates": [
                    {"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"},
                    {"station_id": "DEMO-STN-03", "zone_id": "ZONE-WAITING-ANNEX", "pressure_band": "UNKNOWN"},
                ]
            },
        )
        res_no_p4 = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb_safe,
            platformflow_result=pf_mixed_unknown,
            journeyguard_result=jg_ok,
        )
        self.assertFalse(res_no_p4.result["priority_4_flags"]["triggered"])
        self.assertEqual(res_no_p4.result["priority_evaluated"], 6)
        self.assertEqual(res_no_p4.status, EngineStatus.PASSENGER_INFO)
        # Safeguard: crowd_advisory MUST be withheld when station pressure contains UNKNOWN
        self.assertFalse(res_no_p4.result["crowd_advisory"]["included"])
        self.assertEqual(res_no_p4.result["crowd_advisory"]["pressure_status"], PressureBand.UNKNOWN.value)

    def test_priority_5_unknown_and_priority_6_safeguards(self) -> None:
        ctx = self._fresh_ctx(step_free_required=False)
        fc = _make_engine_res(ctx, EngineName.FOGCAST)
        fb_unknown = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            status=EngineStatus.UNKNOWN,
            result={"risk_band": UNKNOWN_VALUE, "buffer_after_minimum": UNKNOWN_VALUE},
        )
        pf_ok = _make_engine_res(
            ctx,
            EngineName.PLATFORMFLOW,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"}]},
        )
        jg_ok = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E1", "step_free": True, "availability_status": "AVAILABLE"}]},
        )
        res_p5 = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb_unknown,
            platformflow_result=pf_ok,
            journeyguard_result=jg_ok,
        )
        self.assertEqual(res_p5.status, EngineStatus.UNKNOWN)
        self.assertEqual(res_p5.result["priority_evaluated"], 5)
        self.assertFalse(res_p5.result["notification_eligible"])

        # Priority 6 with SAFE connection notice but NO verified station route -> connection_notice=True, route_guidance=False
        fb_safe = _make_engine_res(
            ctx,
            EngineName.FOGBRIDGE,
            result={"risk_band": "SAFE", "remaining_transfer_minutes": 35.0, "buffer_after_minimum": 20.0},
        )
        jg_none = _make_engine_res(
            ctx,
            EngineName.JOURNEYGUARD,
            status=EngineStatus.UNKNOWN,
            result={"route_status": "NO_KNOWN_ROUTE", "steps": []},
        )
        res_p6_no_route = evaluate_alert_gate(
            ctx,
            fogcast_result=fc,
            fogbridge_result=fb_safe,
            platformflow_result=pf_ok,
            journeyguard_result=jg_none,
        )
        self.assertEqual(res_p6_no_route.status, EngineStatus.PASSENGER_INFO)
        self.assertEqual(res_p6_no_route.result["priority_evaluated"], 6)
        self.assertTrue(res_p6_no_route.result["connection_notice"]["included"])
        self.assertFalse(res_p6_no_route.result["route_guidance"]["included"])
        self.assertEqual(res_p6_no_route.result["route_guidance"]["steps"], [])
        self.assertTrue(res_p6_no_route.result["crowd_advisory"]["included"])
        self.assertEqual(res_p6_no_route.result["dispatch_status"], DISPATCH_STATUS_POLICY_ONLY)
        self.assertFalse(res_p6_no_route.result["delivered"])

    def test_priority_1_dataset_version_mismatch_suppresses_while_consistent_v2_passes(self) -> None:
        v2_ctx = self._fresh_ctx(dataset_version=SIMULATION_DATASET_VERSION)
        fc_v1 = _make_engine_res(
            v2_ctx,
            EngineName.FOGCAST,
            dataset_version="demo-corridor-v1",
            result={"leg_estimates": [{"estimated_delay_minutes": 10.0}]},
        )
        fb_v1 = _make_engine_res(
            v2_ctx,
            EngineName.FOGBRIDGE,
            dataset_version="demo-corridor-v1",
            result={"risk_band": "SAFE", "remaining_transfer_minutes": 35.0, "buffer_after_minimum": 20.0},
        )
        pf_v2 = _make_engine_res(
            v2_ctx,
            EngineName.PLATFORMFLOW,
            result={"zone_estimates": [{"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"}]},
        )
        jg_v2 = _make_engine_res(
            v2_ctx,
            EngineName.JOURNEYGUARD,
            result={"route_status": "ROUTE_FOUND", "steps": [{"edge_id": "E1", "step_free": True, "availability_status": "AVAILABLE"}]},
        )

        suppressed = evaluate_alert_gate(
            v2_ctx,
            fogcast_result=fc_v1,
            fogbridge_result=fb_v1,
            platformflow_result=pf_v2,
            journeyguard_result=jg_v2,
        )
        self.assertEqual(suppressed.status, EngineStatus.SUPPRESS)
        self.assertEqual(suppressed.result["decision"], AlertGateDecision.SUPPRESS.value)
        self.assertEqual(suppressed.result["priority_evaluated"], 1)
        self.assertIn("UPSTREAM_ERROR_OR_CONTRADICTION", suppressed.result["reason_codes"])
        self.assertIn("DATASET_VERSION_MISMATCH:FOGCAST", suppressed.result["reason_codes"])
        self.assertIn("DATASET_VERSION_MISMATCH:FOGBRIDGE", suppressed.result["reason_codes"])

        fc_v2 = _make_engine_res(
            v2_ctx,
            EngineName.FOGCAST,
            result={"leg_estimates": [{"estimated_delay_minutes": 10.0}]},
        )
        fb_v2 = _make_engine_res(
            v2_ctx,
            EngineName.FOGBRIDGE,
            result={"risk_band": "SAFE", "remaining_transfer_minutes": 35.0, "buffer_after_minimum": 20.0},
        )
        passed = evaluate_alert_gate(
            v2_ctx,
            fogcast_result=fc_v2,
            fogbridge_result=fb_v2,
            platformflow_result=pf_v2,
            journeyguard_result=jg_v2,
        )
        self.assertEqual(passed.status, EngineStatus.PASSENGER_INFO)
        self.assertEqual(passed.provenance.dataset_version, SIMULATION_DATASET_VERSION)
        self.assertFalse(any(code.startswith("DATASET_VERSION_MISMATCH:") for code in passed.result["reason_codes"]))


if __name__ == "__main__":
    unittest.main()
