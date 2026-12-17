"""End-to-end deterministic vertical-slice integration tests over demo-corridor-v1."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import build_sample_scenario_context, load_dataset_json  # noqa: E402
from railfrost.domain.constants import (  # noqa: E402
    AlertGateDecision,
    EngineStatus,
    FreshnessStatus,
    PressureBand,
    ScenarioLifecycleState,
    TransferRiskBand,
    UNKNOWN_VALUE,
)
from railfrost.engines import run_coupled_engines  # noqa: E402
from railfrost.engines.alert_gate import DISPATCH_STATUS_POLICY_ONLY  # noqa: E402
from railfrost.schemas.scenario import (  # noqa: E402
    ScenarioContext,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
)


class VerticalSliceIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.station_graph = load_dataset_json("station_graphs.json")["station_graphs"][0]

    def _assert_bundle_provenance(
        self, context: ScenarioContext, bundle_dict: dict
    ) -> None:
        self.assertEqual(bundle_dict["scenario_id"], context.scenario_id)
        self.assertEqual(bundle_dict["state"], ScenarioLifecycleState.COMPLETE.value)
        self.assertEqual(bundle_dict["dataset_version"], "demo-corridor-v1")
        self.assertEqual(bundle_dict["engine_bundle_version"], "2.0.0")
        self.assertEqual(bundle_dict["input_hash"], context.input_hash)
        for key in ("fogcast", "fogbridge", "platformflow", "journeyguard"):
            self.assertEqual(bundle_dict["engines"][key]["input_hash"], context.input_hash)
            self.assertEqual(bundle_dict["engines"][key]["dataset_version"], "demo-corridor-v1")
        self.assertEqual(bundle_dict["alert_gate"]["input_hash"], context.input_hash)

    def test_1_fresh_telemetry_scenario_produces_eligible_passenger_info(self) -> None:
        ctx = build_sample_scenario_context(
            scenario_id="scn_int_fresh_01",
            seed_delay_minutes=10.0,
            step_free_required=True,
            include_unknown_fixtures=False,
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        self._assert_bundle_provenance(ctx, bundle.to_dict())
        self.assertEqual(bundle.provenance.freshness_status, FreshnessStatus.FRESH)
        self.assertEqual(bundle.fogbridge.result["risk_band"], TransferRiskBand.SAFE.value)
        self.assertEqual(bundle.journeyguard.result["route_status"], "ROUTE_FOUND")
        self.assertEqual(bundle.alert_gate.status, EngineStatus.PASSENGER_INFO)
        self.assertTrue(bundle.alert_gate.result["notification_eligible"])
        self.assertEqual(
            bundle.alert_gate.result["dispatch_status"], DISPATCH_STATUS_POLICY_ONLY
        )
        self.assertFalse(bundle.alert_gate.result["delivered"])

    def test_2_stale_telemetry_scenario_suppresses_guidance(self) -> None:
        ctx = build_sample_scenario_context(
            scenario_id="scn_int_stale_02",
            seed_delay_minutes=10.0,
            step_free_required=True,
            include_unknown_fixtures=False,
            service_source_timestamp="2026-12-17T01:00:00Z",
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        self._assert_bundle_provenance(ctx, bundle.to_dict())
        self.assertEqual(bundle.provenance.freshness_status, FreshnessStatus.STALE)
        self.assertEqual(bundle.alert_gate.status, EngineStatus.SUPPRESS)
        self.assertEqual(bundle.alert_gate.result["decision"], AlertGateDecision.SUPPRESS.value)
        self.assertFalse(bundle.alert_gate.result["notification_eligible"])

    def test_3_unknown_capacity_scenario_preserves_unknown_and_withholds_crowd_advice(self) -> None:
        base = build_sample_scenario_context(
            scenario_id="scn_int_unknown_cap_03",
            seed_delay_minutes=10.0,
            step_free_required=True,
            include_unknown_fixtures=False,
        )
        # Keep source timestamp fresh while configured_capacity of ZONE-WAITING-ANNEX is UNKNOWN
        ctx = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=(
                *base.zone_baseline_data,
                ZoneBaselineSnapshot(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-WAITING-ANNEX",
                    occupancy_baseline=40,
                    average_group_size=1.4,
                    estimated_exits_per_window=10,
                    source_id="demo-corridor-v1-baselines",
                    source_timestamp="2026-12-17T03:00:00Z",
                ),
            ),
            capacity_metadata=(
                *base.capacity_metadata,
                ZoneCapacityMetadata(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-WAITING-ANNEX",
                    configured_capacity=UNKNOWN_VALUE,
                    capacity_source=UNKNOWN_VALUE,
                    source_id="demo-corridor-v1-stations",
                    source_timestamp="2026-12-17T03:00:00Z",
                ),
            ),
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        self._assert_bundle_provenance(ctx, bundle.to_dict())
        annex = next(
            z
            for z in bundle.platformflow.result["zone_estimates"]
            if z["station_id"] == "DEMO-STN-03" and z["zone_id"] == "ZONE-WAITING-ANNEX"
        )
        self.assertEqual(annex["pressure_band"], PressureBand.UNKNOWN.value)
        self.assertIsNone(annex["pressure_ratio"])
        self.assertFalse(bundle.alert_gate.result["crowd_advisory"]["included"])
        self.assertEqual(
            bundle.alert_gate.result["crowd_advisory"]["pressure_status"],
            PressureBand.UNKNOWN.value,
        )

    def test_4_step_free_route_with_unknown_lift_returns_unknown_and_review_required(self) -> None:
        ctx = build_sample_scenario_context(
            scenario_id="scn_int_unknown_lift_04",
            seed_delay_minutes=10.0,
            step_free_required=True,
            include_unknown_fixtures=False,
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-2",
            generated_at="2026-12-17T03:06:00Z",
        )
        self._assert_bundle_provenance(ctx, bundle.to_dict())
        self.assertEqual(bundle.journeyguard.status, EngineStatus.UNKNOWN)
        self.assertEqual(
            bundle.journeyguard.result["route_status"], "NO_KNOWN_STEP_FREE_ROUTE"
        )
        self.assertIn("EDGE-LIFT-PF2", bundle.journeyguard.result["excluded_unknown_edges"])
        self.assertEqual(bundle.alert_gate.status, EngineStatus.REVIEW_REQUIRED)
        self.assertFalse(bundle.alert_gate.result["notification_eligible"])
        self.assertFalse(bundle.alert_gate.result["route_guidance"]["included"])
        self.assertEqual(bundle.alert_gate.result["route_guidance"]["steps"], [])

    def test_5_at_risk_connection_scenario_coupled_end_to_end(self) -> None:
        ctx = build_sample_scenario_context(
            scenario_id="scn_int_at_risk_05",
            seed_delay_minutes=45.0,
            step_free_required=True,
            include_unknown_fixtures=False,
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        self._assert_bundle_provenance(ctx, bundle.to_dict())
        self.assertEqual(bundle.fogbridge.result["risk_band"], TransferRiskBand.AT_RISK.value)
        self.assertLess(bundle.fogbridge.result["buffer_after_minimum"], 0.0)
        self.assertEqual(bundle.journeyguard.result["route_status"], "ROUTE_FOUND")
        self.assertEqual(bundle.alert_gate.status, EngineStatus.PASSENGER_INFO)
        self.assertEqual(
            bundle.alert_gate.result["connection_notice"]["risk_band"],
            TransferRiskBand.AT_RISK.value,
        )
        self.assertEqual(
            bundle.alert_gate.result["dispatch_status"], DISPATCH_STATUS_POLICY_ONLY
        )
        self.assertFalse(bundle.alert_gate.result["delivered"])

        # With full demo-corridor-v1 unknown capacity/baseline included, AT_RISK escalates to REVIEW_REQUIRED.
        ctx_full = build_sample_scenario_context(
            scenario_id="scn_int_at_risk_full_05",
            seed_delay_minutes=45.0,
            step_free_required=True,
            include_unknown_fixtures=True,
        )
        bundle_full = run_coupled_engines(
            ctx_full,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        self.assertEqual(bundle_full.fogbridge.result["risk_band"], TransferRiskBand.AT_RISK.value)
        self.assertEqual(bundle_full.alert_gate.status, EngineStatus.REVIEW_REQUIRED)
        self.assertFalse(bundle_full.alert_gate.result["notification_eligible"])


if __name__ == "__main__":
    unittest.main()
