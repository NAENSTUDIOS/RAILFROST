"""Unit tests for FOGBRIDGE pure deterministic connection risk engine."""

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

from fixtures.sample_scenarios import build_sample_scenario_context  # noqa: E402
from railfrost.domain.constants import EngineName, EngineStatus, TransferRiskBand, UNKNOWN_VALUE  # noqa: E402
from railfrost.engines.fogbridge import evaluate as evaluate_fogbridge  # noqa: E402
from railfrost.engines.fogcast import evaluate as evaluate_fogcast  # noqa: E402
from railfrost.schemas.results import EngineResult  # noqa: E402
from railfrost.schemas.scenario import ScenarioContext  # noqa: E402


class FogbridgeTests(unittest.TestCase):
    def _run_with_transfer(
        self, *, connecting_departure_utc: str | None, min_transfer: int | str, seed_delay: float = 0.0
    ) -> EngineResult:
        base = build_sample_scenario_context(
            seed_delay_minutes=seed_delay, include_unknown_fixtures=False
        )
        ctx = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=replace(
                base.transfer_requirements,
                connecting_departure_utc=connecting_departure_utc,
                minimum_transfer_minutes=min_transfer,
            ),
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=base.zone_baseline_data,
            capacity_metadata=base.capacity_metadata,
        )
        fogcast_res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")
        return evaluate_fogbridge(ctx, fogcast_result=fogcast_res, generated_at="2026-12-17T03:06:00Z")

    def test_exact_threshold_boundaries(self) -> None:
        # Arrival at DEMO-STN-03 with 0 delay is 07:05:00Z. min_transfer = 15m.
        # remaining = 30m -> buffer = 15.0 -> SAFE
        safe = self._run_with_transfer(connecting_departure_utc="2026-12-17T07:35:00Z", min_transfer=15)
        self.assertEqual(safe.status, EngineStatus.OK)
        self.assertEqual(safe.result["buffer_after_minimum"], 15.0)
        self.assertEqual(safe.result["risk_band"], TransferRiskBand.SAFE.value)

        # remaining = 29.98m (07:34:59Z) -> buffer = 14.98m -> TIGHT
        tight_upper = self._run_with_transfer(connecting_departure_utc="2026-12-17T07:34:59Z", min_transfer=15)
        self.assertEqual(tight_upper.result["risk_band"], TransferRiskBand.TIGHT.value)

        # remaining = 15.0m (07:20:00Z) -> buffer = 0.0 -> TIGHT
        tight_lower = self._run_with_transfer(connecting_departure_utc="2026-12-17T07:20:00Z", min_transfer=15)
        self.assertEqual(tight_lower.result["buffer_after_minimum"], 0.0)
        self.assertEqual(tight_lower.result["risk_band"], TransferRiskBand.TIGHT.value)

        # remaining = 14.98m (07:19:59Z) -> buffer = -0.02 -> AT_RISK
        at_risk = self._run_with_transfer(connecting_departure_utc="2026-12-17T07:19:59Z", min_transfer=15)
        self.assertLess(at_risk.result["buffer_after_minimum"], 0.0)
        self.assertEqual(at_risk.result["risk_band"], TransferRiskBand.AT_RISK.value)

    def test_missing_or_unknown_transfer_policy_returns_unknown(self) -> None:
        missing_dep = self._run_with_transfer(connecting_departure_utc=None, min_transfer=15)
        self.assertEqual(missing_dep.status, EngineStatus.UNKNOWN)
        self.assertEqual(missing_dep.result["risk_band"], TransferRiskBand.UNKNOWN.value)
        self.assertEqual(missing_dep.result["buffer_after_minimum"], UNKNOWN_VALUE)

        unknown_min = self._run_with_transfer(
            connecting_departure_utc="2026-12-17T07:40:00Z", min_transfer=UNKNOWN_VALUE
        )
        self.assertEqual(unknown_min.status, EngineStatus.UNKNOWN)
        self.assertEqual(unknown_min.result["risk_band"], TransferRiskBand.UNKNOWN.value)

    def test_missing_or_ambiguous_arrival_leg_returns_unknown(self) -> None:
        ctx = build_sample_scenario_context(include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")

        # Missing arrival leg
        empty_fogcast = EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={"leg_estimates": []},
            explanation="Empty legs.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=fogcast_res.provenance.freshness_status,
            limitations=["test"],
            source_id="test",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="TEST",
        )
        res_missing = evaluate_fogbridge(ctx, fogcast_result=empty_fogcast)
        self.assertEqual(res_missing.status, EngineStatus.UNKNOWN)
        self.assertIn("MISSING_ARRIVAL_LEG", res_missing.warnings)

        # Ambiguous arrival leg (two legs arrive at DEMO-STN-03 on DEMO-SVC-101)
        leg_dup = next(
            l for l in fogcast_res.result["leg_estimates"]
            if l["service_id"] == "DEMO-SVC-101" and l["to_station_id"] == "DEMO-STN-03"
        )
        ambig_fogcast = EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={"leg_estimates": [leg_dup, dict(leg_dup, leg_index=99)]},
            explanation="Duplicate arrival leg.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=fogcast_res.provenance.freshness_status,
            limitations=["test"],
            source_id="test",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="TEST",
        )
        res_ambig = evaluate_fogbridge(ctx, fogcast_result=ambig_fogcast)
        self.assertEqual(res_ambig.status, EngineStatus.UNKNOWN)
        self.assertIn("AMBIGUOUS_ARRIVAL_LEG", res_ambig.warnings)


if __name__ == "__main__":
    unittest.main()
