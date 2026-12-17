"""Unit tests for JOURNEYGUARD pure deterministic accessibility-aware station router."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import build_sample_scenario_context, load_dataset_json  # noqa: E402
from railfrost.domain.constants import EngineName, EngineStatus  # noqa: E402
from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.engines.fogcast import evaluate as evaluate_fogcast  # noqa: E402
from railfrost.engines.journeyguard import evaluate as evaluate_journeyguard  # noqa: E402
from railfrost.engines.platformflow import evaluate as evaluate_platformflow  # noqa: E402
from railfrost.schemas.results import EngineResult  # noqa: E402
from railfrost.schemas.scenario import PassengerRoutingPreferences, ScenarioContext  # noqa: E402


class JourneyguardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.station_graph = load_dataset_json("station_graphs.json")["station_graphs"][0]

    def _run_route(
        self,
        *,
        step_free_required: bool,
        avoid_crowded_zones: bool = True,
        origin: str = "NODE-ENTRANCE-MAIN",
        destination: str = "NODE-PF-1",
        station_graph: dict | None = None,
        platformflow_override: EngineResult | None = None,
    ) -> EngineResult:
        ctx = build_sample_scenario_context(
            step_free_required=step_free_required,
            include_unknown_fixtures=False,
        )
        ctx = ScenarioContext.create(
            scenario_id=ctx.scenario_id,
            corridor_id=ctx.corridor_id,
            occurred_at=ctx.occurred_at,
            disruption=ctx.disruption,
            service_timeline=ctx.service_timeline,
            station_graph_ref=ctx.station_graph_ref,
            transfer_requirements=ctx.transfer_requirements,
            passenger_routing_preferences=PassengerRoutingPreferences(
                step_free_required=step_free_required,
                avoid_crowded_zones=avoid_crowded_zones,
            ),
            zone_baseline_data=ctx.zone_baseline_data,
            capacity_metadata=ctx.capacity_metadata,
        )
        fogcast_res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")
        pf_res = platformflow_override or evaluate_platformflow(
            ctx, fogcast_result=fogcast_res, generated_at="2026-12-17T03:06:00Z"
        )
        return evaluate_journeyguard(
            ctx,
            station_graph=station_graph or self.station_graph,
            platformflow_result=pf_res,
            origin_node_id=origin,
            destination_node_id=destination,
            generated_at="2026-12-17T03:06:00Z",
        )

    def test_accessible_vs_inaccessible_route_selection(self) -> None:
        # With step_free_required=False, shorter STAIRS path (3.0m) is selected
        non_step_free = self._run_route(step_free_required=False, destination="NODE-PF-1")
        self.assertEqual(non_step_free.status, EngineStatus.OK)
        self.assertEqual(non_step_free.result["route_status"], "ROUTE_FOUND")
        self.assertEqual(non_step_free.result["total_walk_minutes"], 3.0)
        self.assertEqual(
            [s["edge_id"] for s in non_step_free.result["steps"]],
            ["EDGE-ENT-CON", "EDGE-CON-STAIRS-PF1", "EDGE-STAIRS-PF1"],
        )

        # With step_free_required=True, STAIRS are excluded and RAMP (5.0m) is selected
        step_free = self._run_route(step_free_required=True, destination="NODE-PF-1")
        self.assertEqual(step_free.status, EngineStatus.OK)
        self.assertEqual(step_free.result["total_walk_minutes"], 5.0)
        self.assertEqual(
            [s["edge_id"] for s in step_free.result["steps"]],
            ["EDGE-ENT-CON", "EDGE-CON-RAMP-PF1", "EDGE-RAMP-PF1"],
        )
        self.assertIn("EDGE-CON-STAIRS-PF1", step_free.result["excluded_inaccessible_edges"])

    def test_unknown_lift_excluded_and_returns_no_known_step_free_route(self) -> None:
        res = self._run_route(step_free_required=True, destination="NODE-PF-2")
        self.assertEqual(res.status, EngineStatus.UNKNOWN)
        self.assertEqual(res.result["route_status"], "NO_KNOWN_STEP_FREE_ROUTE")
        self.assertEqual(res.result["steps"], [])
        self.assertIsNone(res.result["total_walk_minutes"])
        self.assertIn("EDGE-CON-LIFT-PF2", res.result["excluded_unknown_edges"])
        self.assertIn("EDGE-LIFT-PF2", res.result["excluded_unknown_edges"])

    def test_disconnected_node_returns_unknown_route(self) -> None:
        res = self._run_route(step_free_required=True, destination="NODE-DETACHED-GATE")
        self.assertEqual(res.status, EngineStatus.UNKNOWN)
        self.assertEqual(res.result["route_status"], "NO_KNOWN_STEP_FREE_ROUTE")

    def test_accessibility_always_overrides_crowd_pressure_preferences(self) -> None:
        # Even if ZONE-CONCOURSE / RAMP is CRITICAL pressure, step-free routing MUST NOT fall back to STAIRS.
        ctx = build_sample_scenario_context(step_free_required=True, include_unknown_fixtures=False)
        critical_pf = EngineResult.build(
            engine_name=EngineName.PLATFORMFLOW,
            status=EngineStatus.OK,
            result={
                "zone_estimates": [
                    {"station_id": "DEMO-STN-03", "zone_id": "ZONE-CONCOURSE", "pressure_band": "CRITICAL"},
                    {"station_id": "DEMO-STN-03", "zone_id": "ZONE-PF-1", "pressure_band": "NORMAL"},
                ]
            },
            explanation="High concourse pressure mock.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=ctx.overall_freshness_status,
            limitations=["test"],
            source_id="test",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="TEST",
        )
        res = self._run_route(
            step_free_required=True,
            avoid_crowded_zones=True,
            destination="NODE-PF-1",
            platformflow_override=critical_pf,
        )
        self.assertEqual(res.status, EngineStatus.OK)
        self.assertTrue(all(step["step_free"] for step in res.result["steps"]))
        self.assertGreater(res.result["total_preference_cost"], res.result["total_walk_minutes"])

    def test_deterministic_tie_breaking_and_invalid_graph_weights(self) -> None:
        tie_graph = {
            "station_id": "DEMO-STN-03",
            "nodes": [
                {"node_id": "A", "node_type": "entrance", "zone_id": "ZONE-CONCOURSE"},
                {"node_id": "B", "node_type": "platform", "zone_id": "ZONE-PF-1"},
            ],
            "edges": [
                {
                    "edge_id": "EDGE-Z",
                    "from_node": "A",
                    "to_node": "B",
                    "bidirectional": False,
                    "walk_minutes": 2.0,
                    "step_free": True,
                    "availability_status": "AVAILABLE",
                },
                {
                    "edge_id": "EDGE-A",
                    "from_node": "A",
                    "to_node": "B",
                    "bidirectional": False,
                    "walk_minutes": 2.0,
                    "step_free": True,
                    "availability_status": "AVAILABLE",
                },
            ],
        }
        res1 = self._run_route(
            step_free_required=True,
            origin="A",
            destination="B",
            station_graph=tie_graph,
        )
        # Reversed edges list still picks EDGE-A deterministically
        tie_graph_rev = dict(tie_graph, edges=list(reversed(tie_graph["edges"])))
        res2 = self._run_route(
            step_free_required=True,
            origin="A",
            destination="B",
            station_graph=tie_graph_rev,
        )
        self.assertEqual(res1.result["steps"][0]["edge_id"], "EDGE-A")
        self.assertEqual(res1.to_dict(), res2.to_dict())

        # Rejects NaN and negative walk_minutes
        for bad_w in (-1.0, float("nan"), float("inf")):
            bad_graph = {
                "station_id": "DEMO-STN-03",
                "nodes": tie_graph["nodes"],
                "edges": [dict(tie_graph["edges"][0], walk_minutes=bad_w)],
            }
            with self.assertRaises(ContractValidationError):
                self._run_route(
                    step_free_required=True,
                    origin="A",
                    destination="B",
                    station_graph=bad_graph,
                )


if __name__ == "__main__":
    unittest.main()
