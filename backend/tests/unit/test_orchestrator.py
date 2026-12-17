"""Unit tests for the pure deterministic engine orchestrator."""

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
from railfrost.domain.constants import ScenarioLifecycleState  # noqa: E402
from railfrost.engines import run_coupled_engines  # noqa: E402
from railfrost.schemas.scenario import ScenarioContext  # noqa: E402


class OrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.station_graph = load_dataset_json("station_graphs.json")["station_graphs"][0]

    def test_duplicate_logical_inputs_yield_identical_bundle_output(self) -> None:
        ctx_a = build_sample_scenario_context(
            seed_delay_minutes=20.0,
            step_free_required=True,
            include_unknown_fixtures=False,
        )
        payload = ctx_a.to_dict()
        payload["service_timeline"] = list(reversed(payload["service_timeline"]))
        payload["zone_baseline_data"] = list(reversed(payload["zone_baseline_data"]))
        payload["capacity_metadata"] = list(reversed(payload["capacity_metadata"]))
        payload["occurred_at"] = "2026-12-17T03:05:00+00:00"
        del payload["input_hash"]
        ctx_b = ScenarioContext.from_dict(payload)

        bundle_a = run_coupled_engines(
            ctx_a,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        bundle_b = run_coupled_engines(
            ctx_b,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )

        self.assertEqual(bundle_a.state, ScenarioLifecycleState.COMPLETE)
        self.assertEqual(bundle_a.to_dict(), bundle_b.to_dict())

    def test_provenance_consistency_across_all_five_outputs(self) -> None:
        ctx = build_sample_scenario_context(
            seed_delay_minutes=10.0,
            include_unknown_fixtures=False,
        )
        bundle = run_coupled_engines(
            ctx,
            station_graph=self.station_graph,
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        for engine_res in (
            bundle.fogcast,
            bundle.fogbridge,
            bundle.platformflow,
            bundle.journeyguard,
            bundle.alert_gate,
        ):
            self.assertEqual(engine_res.provenance.input_hash, ctx.input_hash)
            self.assertEqual(engine_res.provenance.dataset_version, "demo-corridor-v1")
            self.assertEqual(engine_res.provenance.engine_bundle_version, "2.0.0")
            self.assertEqual(engine_res.generated_at, "2026-12-17T03:06:00Z")
            self.assertTrue(engine_res.limitations)
            self.assertTrue(engine_res.explanation)


if __name__ == "__main__":
    unittest.main()
