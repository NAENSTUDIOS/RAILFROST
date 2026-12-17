"""Unit tests for FOGCAST pure deterministic corridor delay propagation engine."""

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
from railfrost.domain.constants import EngineName, EngineStatus  # noqa: E402
from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.engines.fogcast import evaluate as evaluate_fogcast  # noqa: E402
from railfrost.schemas.scenario import DisruptionSpec, ScenarioContext, ServiceLegSnapshot  # noqa: E402


class FogcastTests(unittest.TestCase):
    def test_zero_delay_produces_zero_cascades_and_keeps_disconnected_unaffected(self) -> None:
        ctx = build_sample_scenario_context(
            seed_delay_minutes=0.0,
            include_unknown_fixtures=False,
        )
        res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")
        self.assertEqual(res.engine_name, EngineName.FOGCAST)
        self.assertEqual(res.status, EngineStatus.OK)
        self.assertEqual(res.result["affected_stations"], [])
        for leg in res.result["leg_estimates"]:
            self.assertEqual(leg["estimated_delay_minutes"], 0.0)
            self.assertEqual(leg["predicted_departure_utc"], leg["scheduled_departure_utc"])
            self.assertEqual(leg["predicted_arrival_utc"], leg["scheduled_arrival_utc"])

    def test_propagation_dwell_absorption_recovery_and_no_cross_service_cascade(self) -> None:
        ctx = build_sample_scenario_context(
            seed_delay_minutes=45.0,
            include_unknown_fixtures=False,
        )
        res = evaluate_fogcast(
            ctx,
            propagation_factor=0.85,
            recovery_allowance_minutes=4.0,
            hard_delay_cap_minutes=240.0,
            min_dwell_minutes=2,
            generated_at="2026-12-17T03:06:00Z",
        )
        self.assertEqual(res.status, EngineStatus.OK)
        by_key = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res.result["leg_estimates"]
        }

        # Seed leg (Leg 0): propagation factor and recovery are NOT applied to seed leg
        leg0 = by_key[("DEMO-SVC-101", 0)]
        self.assertEqual(leg0["departure_delay_minutes"], 45.0)
        self.assertEqual(leg0["estimated_delay_minutes"], 45.0)
        self.assertEqual(leg0["status"], "SEED_DELAY_APPLIED")

        # Leg 1: leg0 dwell=5, floor=2 -> absorbable_dwell_slack=3
        # next = min(240, max(0, 45.0*0.85 - 4.0 - 3.0)) = 31.25
        leg1 = by_key[("DEMO-SVC-101", 1)]
        self.assertEqual(leg1["departure_delay_minutes"], 31.25)
        self.assertEqual(leg1["estimated_delay_minutes"], 31.25)

        # Leg 2: leg1 dwell=8, floor=2 -> absorbable_dwell_slack=6
        # next = min(240, max(0, 31.25*0.85 - 4.0 - 6.0)) = 16.56
        leg2 = by_key[("DEMO-SVC-101", 2)]
        self.assertEqual(leg2["departure_delay_minutes"], 16.56)
        self.assertEqual(leg2["estimated_delay_minutes"], 16.56)

        # Cross-service and disconnected services remain completely unaffected
        self.assertEqual(by_key[("DEMO-SVC-201", 0)]["estimated_delay_minutes"], 0.0)
        self.assertEqual(
            by_key[("DEMO-SVC-201", 0)]["status"],
            "UNAFFECTED_NO_CROSS_SERVICE_PROPAGATION",
        )
        self.assertEqual(by_key[("DEMO-SVC-901", 0)]["estimated_delay_minutes"], 0.0)
        self.assertTrue(
            any("Cross-service delay propagation is not modelled" in lim for lim in res.limitations)
        )

    def test_seed_leg_excludes_factor_and_recovery_and_dwell_floor_boundary(self) -> None:
        ctx = build_sample_scenario_context(
            seed_delay_minutes=30.0, include_unknown_fixtures=False
        )
        res = evaluate_fogcast(
            ctx,
            propagation_factor=0.1,
            recovery_allowance_minutes=25.0,
            min_dwell_minutes=10,  # > leg0 dwell (5m) -> absorbable slack clamps at 0.0
            generated_at="2026-12-17T03:06:00Z",
        )
        by_key = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res.result["leg_estimates"]
        }
        # Seed leg MUST stay 30.0 regardless of heavy damping/recovery
        self.assertEqual(by_key[("DEMO-SVC-101", 0)]["departure_delay_minutes"], 30.0)
        self.assertEqual(by_key[("DEMO-SVC-101", 0)]["estimated_delay_minutes"], 30.0)
        # Downstream leg 1 recovers completely: 30*0.1 - 25 - 0 = -22 -> 0.0
        self.assertEqual(by_key[("DEMO-SVC-101", 1)]["estimated_delay_minutes"], 0.0)

        # Verify dwell below floor gives slack=0 without inflating downstream delay
        res_no_slack = evaluate_fogcast(
            build_sample_scenario_context(seed_delay_minutes=45.0, include_unknown_fixtures=False),
            propagation_factor=0.85,
            recovery_allowance_minutes=4.0,
            min_dwell_minutes=10,
            generated_at="2026-12-17T03:06:00Z",
        )
        by_key_ns = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res_no_slack.result["leg_estimates"]
        }
        # 45 * 0.85 - 4 - 0 = 34.25
        self.assertEqual(by_key_ns[("DEMO-SVC-101", 1)]["estimated_delay_minutes"], 34.25)

    def test_full_recovery_and_hard_delay_cap(self) -> None:
        # Multi-leg recovery: seed=10.0 -> leg0=10.0, leg1=1.5, leg2=0.0 (RECOVERED)
        ctx_small = build_sample_scenario_context(
            seed_delay_minutes=10.0, include_unknown_fixtures=False
        )
        res_small = evaluate_fogcast(ctx_small, generated_at="2026-12-17T03:06:00Z")
        by_key_small = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res_small.result["leg_estimates"]
        }
        self.assertEqual(by_key_small[("DEMO-SVC-101", 0)]["estimated_delay_minutes"], 10.0)
        self.assertEqual(by_key_small[("DEMO-SVC-101", 1)]["estimated_delay_minutes"], 1.5)
        self.assertEqual(by_key_small[("DEMO-SVC-101", 2)]["estimated_delay_minutes"], 0.0)
        self.assertEqual(by_key_small[("DEMO-SVC-101", 2)]["status"], "RECOVERED")

        # Recovery threshold boundary: 8.23*0.85 - 4 - 3 = -0.0045 -> 0.0 vs 8.25 -> 0.01
        res_rec = evaluate_fogcast(
            build_sample_scenario_context(seed_delay_minutes=8.23, include_unknown_fixtures=False),
            generated_at="2026-12-17T03:06:00Z",
        )
        leg1_rec = next(
            l for l in res_rec.result["leg_estimates"]
            if l["service_id"] == "DEMO-SVC-101" and l["leg_index"] == 1
        )
        self.assertEqual(leg1_rec["estimated_delay_minutes"], 0.0)

        res_prop = evaluate_fogcast(
            build_sample_scenario_context(seed_delay_minutes=8.25, include_unknown_fixtures=False),
            generated_at="2026-12-17T03:06:00Z",
        )
        leg1_prop = next(
            l for l in res_prop.result["leg_estimates"]
            if l["service_id"] == "DEMO-SVC-101" and l["leg_index"] == 1
        )
        self.assertEqual(leg1_prop["estimated_delay_minutes"], 0.01)

        # Seed leg clamped to hard_delay_cap_minutes
        ctx_huge = build_sample_scenario_context(
            seed_delay_minutes=500.0, include_unknown_fixtures=False
        )
        res_capped = evaluate_fogcast(
            ctx_huge,
            propagation_factor=1.0,
            recovery_allowance_minutes=0.0,
            hard_delay_cap_minutes=120.0,
            generated_at="2026-12-17T03:06:00Z",
        )
        by_key_cap = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res_capped.result["leg_estimates"]
        }
        self.assertEqual(by_key_cap[("DEMO-SVC-101", 0)]["departure_delay_minutes"], 120.0)
        self.assertEqual(by_key_cap[("DEMO-SVC-101", 0)]["estimated_delay_minutes"], 120.0)
        self.assertIn("SEED_DELAY_CAPPED", res_capped.warnings)

        # Downstream leg clamped to hard_delay_cap_minutes when propagation_factor > 1.0
        ctx_amp = build_sample_scenario_context(
            seed_delay_minutes=100.0, include_unknown_fixtures=False
        )
        res_amp = evaluate_fogcast(
            ctx_amp,
            propagation_factor=1.5,
            recovery_allowance_minutes=0.0,
            hard_delay_cap_minutes=120.0,
            min_dwell_minutes=5,
            generated_at="2026-12-17T03:06:00Z",
        )
        by_key_amp = {
            (leg["service_id"], leg["leg_index"]): leg
            for leg in res_amp.result["leg_estimates"]
        }
        self.assertEqual(by_key_amp[("DEMO-SVC-101", 0)]["estimated_delay_minutes"], 100.0)
        self.assertEqual(by_key_amp[("DEMO-SVC-101", 1)]["estimated_delay_minutes"], 120.0)
        self.assertIn("DOWNSTREAM_DELAY_CAPPED", res_amp.warnings)

    def test_absent_ambiguous_and_mid_service_disconnected_seed_legs(self) -> None:
        base = build_sample_scenario_context(include_unknown_fixtures=False)

        # Absent seed leg (origin station does not match any departure on service)
        ctx_absent = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=replace(base.disruption, origin_station_id="DEMO-STN-04"),
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=base.zone_baseline_data,
            capacity_metadata=base.capacity_metadata,
        )
        res_absent = evaluate_fogcast(ctx_absent)
        self.assertEqual(res_absent.status, EngineStatus.UNKNOWN)
        self.assertIn("ABSENT_SEED_LEG", res_absent.warnings)

        # Ambiguous seed leg (two legs depart DEMO-STN-01 on same service)
        dup_origin_leg = ServiceLegSnapshot(
            service_id="DEMO-SVC-101",
            leg_index=9,
            from_station_id="DEMO-STN-01",
            to_station_id="DEMO-STN-04",
            scheduled_departure_utc="2026-12-17T08:30:00Z",
            scheduled_arrival_utc="2026-12-17T09:30:00Z",
            scheduled_dwell_minutes=0,
            minimum_turnaround_minutes=10,
            source_id="demo-corridor-v1-services",
            source_timestamp="2026-12-17T03:00:00Z",
        )
        ctx_ambig = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=(*base.service_timeline, dup_origin_leg),
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=base.zone_baseline_data,
            capacity_metadata=base.capacity_metadata,
        )
        res_ambig = evaluate_fogcast(ctx_ambig)
        self.assertEqual(res_ambig.status, EngineStatus.UNKNOWN)
        self.assertIn("AMBIGUOUS_SEED_LEG", res_ambig.warnings)

        # Disconnected mid-service leg gap stops propagation cleanly
        gapped_legs = [
            leg for leg in base.service_timeline if not (leg.service_id == "DEMO-SVC-101" and leg.leg_index == 1)
        ]
        ctx_gap = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=gapped_legs,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=base.zone_baseline_data,
            capacity_metadata=base.capacity_metadata,
        )
        res_gap = evaluate_fogcast(ctx_gap)
        self.assertIn("DISCONNECTED_SERVICE_LEG_GAP", res_gap.warnings)
        leg2 = next(
            l for l in res_gap.result["leg_estimates"] if l["service_id"] == "DEMO-SVC-101" and l["leg_index"] == 2
        )
        self.assertEqual(leg2["status"], "DISCONNECTED_IN_SERVICE")
        self.assertEqual(leg2["estimated_delay_minutes"], 0.0)

    def test_rejects_invalid_nan_infinity_and_negative_parameters(self) -> None:
        ctx = build_sample_scenario_context(include_unknown_fixtures=False)
        for bad_kwargs in (
            {"propagation_factor": -0.1},
            {"propagation_factor": float("nan")},
            {"recovery_allowance_minutes": float("inf")},
            {"hard_delay_cap_minutes": -1.0},
            {"min_dwell_minutes": -2},
            {"min_dwell_minutes": True},
        ):
            with self.assertRaises(ContractValidationError):
                evaluate_fogcast(ctx, **bad_kwargs)


if __name__ == "__main__":
    unittest.main()
