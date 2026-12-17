"""Unit tests for PLATFORMFLOW pure deterministic station-zone pressure engine."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import build_sample_scenario_context  # noqa: E402
from railfrost.domain.constants import EngineName, EngineStatus, PressureBand, UNKNOWN_VALUE  # noqa: E402
from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.engines.fogcast import evaluate as evaluate_fogcast  # noqa: E402
from railfrost.engines.platformflow import evaluate as evaluate_platformflow  # noqa: E402
from railfrost.schemas.results import EngineResult  # noqa: E402
from railfrost.schemas.scenario import (  # noqa: E402
    ScenarioContext,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
)


class PlatformflowTests(unittest.TestCase):
    def _single_zone_eval(
        self,
        *,
        baseline: int | str,
        group_size: float | str,
        exits: int | str,
        capacity: int | str,
        window_start_utc: str = "2026-12-17T07:00:00Z",
    ) -> EngineResult:
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        ctx = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            passenger_routing_preferences=base.passenger_routing_preferences,
            zone_baseline_data=[
                ZoneBaselineSnapshot(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-TEST",
                    occupancy_baseline=baseline,
                    average_group_size=group_size,
                    estimated_exits_per_window=exits,
                    source_id="test-src",
                    source_timestamp="2026-12-17T03:00:00Z",
                )
            ],
            capacity_metadata=[
                ZoneCapacityMetadata(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-TEST",
                    configured_capacity=capacity,
                    capacity_source="SYNTHETIC_TEST",
                    source_id="test-src",
                    source_timestamp="2026-12-17T03:00:00Z",
                )
            ],
        )
        fogcast_res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")
        return evaluate_platformflow(
            ctx,
            fogcast_result=fogcast_res,
            window_minutes=15,
            window_start_utc=window_start_utc,
            generated_at="2026-12-17T03:06:00Z",
        )

    def test_pressure_band_boundaries_and_clamping(self) -> None:
        # Window 09:00Z..09:15Z has 0 arrivals & 0 departures at DEMO-STN-03.
        # 59 / 100 = 0.59 -> NORMAL
        r_norm = self._single_zone_eval(
            baseline=59, group_size=1.0, exits=0, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_norm.result["zone_estimates"][0]["pressure_band"], PressureBand.NORMAL.value)

        # 60 / 100 = 0.60 -> BUSY
        r_busy = self._single_zone_eval(
            baseline=60, group_size=1.0, exits=0, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_busy.result["zone_estimates"][0]["pressure_band"], PressureBand.BUSY.value)

        # 80 / 100 = 0.80 -> HIGH
        r_high = self._single_zone_eval(
            baseline=80, group_size=1.0, exits=0, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_high.result["zone_estimates"][0]["pressure_band"], PressureBand.HIGH.value)

        # 95 / 100 = 0.95 -> CRITICAL
        r_crit = self._single_zone_eval(
            baseline=95, group_size=1.0, exits=0, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_crit.result["zone_estimates"][0]["pressure_band"], PressureBand.CRITICAL.value)

        # Lower clamp to 0 when exits exceed baseline
        r_low_clamp = self._single_zone_eval(
            baseline=10, group_size=1.0, exits=50, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_low_clamp.result["zone_estimates"][0]["estimated_occupancy"], 0.0)
        self.assertEqual(r_low_clamp.result["zone_estimates"][0]["pressure_ratio"], 0.0)

        # Upper clamp to configured_capacity on overflow
        r_high_clamp = self._single_zone_eval(
            baseline=150, group_size=1.0, exits=0, capacity=100, window_start_utc="2026-12-17T09:00:00Z"
        )
        self.assertEqual(r_high_clamp.result["zone_estimates"][0]["estimated_occupancy"], 100.0)
        self.assertEqual(r_high_clamp.result["zone_estimates"][0]["pressure_ratio"], 1.0)
        self.assertEqual(r_high_clamp.result["zone_estimates"][0]["pressure_band"], PressureBand.CRITICAL.value)

    def _assert_zone_unknown(self, res: EngineResult, expected_reason_prefix: str | None = None) -> None:
        self.assertEqual(res.status, EngineStatus.UNKNOWN)
        zone = res.result["zone_estimates"][0]
        self.assertEqual(zone["pressure_band"], PressureBand.UNKNOWN.value)
        self.assertEqual(zone["estimated_occupancy"], UNKNOWN_VALUE)
        self.assertIsNone(zone["pressure_ratio"])
        if expected_reason_prefix is not None:
            self.assertIn(expected_reason_prefix, zone["reason_code"])

    def test_missing_unknown_or_invalid_configured_capacity_returns_unknown(self) -> None:
        self._assert_zone_unknown(
            self._single_zone_eval(baseline=50, group_size=1.5, exits=5, capacity=UNKNOWN_VALUE),
            "UNKNOWN_CAPACITY",
        )
        self._assert_zone_unknown(
            self._single_zone_eval(baseline=50, group_size=1.5, exits=5, capacity=0),
            "ZERO_CAPACITY",
        )

        # Missing capacity metadata record completely
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        ctx_no_cap = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            zone_baseline_data=[base.zone_baseline_data[0]],
            capacity_metadata=[],
        )
        fogcast_res = evaluate_fogcast(ctx_no_cap, generated_at="2026-12-17T03:06:00Z")
        self._assert_zone_unknown(
            evaluate_platformflow(ctx_no_cap, fogcast_result=fogcast_res),
            "UNKNOWN_CAPACITY",
        )

        # Invalid runtime capacity values (negative, NaN, bool) via bypassed context object
        for bad_cap in (-10, float("nan"), True, "invalid"):
            ctx_bad = SimpleNamespace(
                occurred_at=base.occurred_at,
                corridor_id=base.corridor_id,
                input_hash=base.input_hash,
                dataset_version=base.dataset_version,
                engine_bundle_version=base.engine_bundle_version,
                source_freshness_metadata=base.source_freshness_metadata,
                zone_baseline_data=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        occupancy_baseline=50,
                        average_group_size=1.5,
                        estimated_exits_per_window=5,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
                capacity_metadata=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        configured_capacity=bad_cap,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
            )
            self._assert_zone_unknown(
                evaluate_platformflow(ctx_bad, fogcast_result=fogcast_res),
                "INVALID_CAPACITY",
            )

    def test_missing_unknown_or_invalid_occupancy_baseline_returns_unknown(self) -> None:
        self._assert_zone_unknown(
            self._single_zone_eval(baseline=UNKNOWN_VALUE, group_size=1.5, exits=5, capacity=100),
            "BASELINE_OCCUPANCY",
        )
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(base, generated_at="2026-12-17T03:06:00Z")

        # Missing baseline record completely
        ctx_no_base = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            zone_baseline_data=[],
            capacity_metadata=[base.capacity_metadata[0]],
        )
        self._assert_zone_unknown(
            evaluate_platformflow(ctx_no_base, fogcast_result=fogcast_res),
            "MISSING_BASELINE_DATA",
        )

        # Invalid runtime baseline occupancy (-1, NaN, bool)
        for bad_occ in (-1, float("nan"), False):
            ctx_bad = SimpleNamespace(
                occurred_at=base.occurred_at,
                corridor_id=base.corridor_id,
                input_hash=base.input_hash,
                dataset_version=base.dataset_version,
                engine_bundle_version=base.engine_bundle_version,
                source_freshness_metadata=base.source_freshness_metadata,
                zone_baseline_data=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        occupancy_baseline=bad_occ,
                        average_group_size=1.5,
                        estimated_exits_per_window=5,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
                capacity_metadata=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        configured_capacity=100,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
            )
            self._assert_zone_unknown(
                evaluate_platformflow(ctx_bad, fogcast_result=fogcast_res),
                "BASELINE_OCCUPANCY",
            )

    def test_missing_unknown_or_invalid_average_group_size_returns_unknown(self) -> None:
        self._assert_zone_unknown(
            self._single_zone_eval(baseline=50, group_size=UNKNOWN_VALUE, exits=5, capacity=100),
            "AVERAGE_GROUP_SIZE",
        )
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(base, generated_at="2026-12-17T03:06:00Z")
        for bad_grp in (0, 0.0, -1.5, float("inf"), True, None):
            ctx_bad = SimpleNamespace(
                occurred_at=base.occurred_at,
                corridor_id=base.corridor_id,
                input_hash=base.input_hash,
                dataset_version=base.dataset_version,
                engine_bundle_version=base.engine_bundle_version,
                source_freshness_metadata=base.source_freshness_metadata,
                zone_baseline_data=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        occupancy_baseline=50,
                        average_group_size=bad_grp,
                        estimated_exits_per_window=5,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
                capacity_metadata=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        configured_capacity=100,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
            )
            self._assert_zone_unknown(
                evaluate_platformflow(ctx_bad, fogcast_result=fogcast_res),
                "AVERAGE_GROUP_SIZE",
            )

    def test_missing_unknown_or_invalid_estimated_exits_returns_unknown(self) -> None:
        self._assert_zone_unknown(
            self._single_zone_eval(baseline=50, group_size=1.5, exits=UNKNOWN_VALUE, capacity=100),
            "ESTIMATED_EXITS",
        )
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(base, generated_at="2026-12-17T03:06:00Z")
        for bad_exits in (-5, float("nan"), True, None):
            ctx_bad = SimpleNamespace(
                occurred_at=base.occurred_at,
                corridor_id=base.corridor_id,
                input_hash=base.input_hash,
                dataset_version=base.dataset_version,
                engine_bundle_version=base.engine_bundle_version,
                source_freshness_metadata=base.source_freshness_metadata,
                zone_baseline_data=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        occupancy_baseline=50,
                        average_group_size=1.5,
                        estimated_exits_per_window=bad_exits,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
                capacity_metadata=[
                    SimpleNamespace(
                        station_id="DEMO-STN-03",
                        zone_id="ZONE-TEST",
                        configured_capacity=100,
                        source_id="test-src",
                        source_timestamp="2026-12-17T03:00:00Z",
                    )
                ],
            )
            self._assert_zone_unknown(
                evaluate_platformflow(ctx_bad, fogcast_result=fogcast_res),
                "ESTIMATED_EXITS",
            )

    def test_distinct_arrival_and_departure_events_are_never_collapsed(self) -> None:
        base = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        ctx = ScenarioContext.create(
            scenario_id=base.scenario_id,
            corridor_id=base.corridor_id,
            occurred_at=base.occurred_at,
            disruption=base.disruption,
            service_timeline=base.service_timeline,
            station_graph_ref=base.station_graph_ref,
            transfer_requirements=base.transfer_requirements,
            zone_baseline_data=[
                ZoneBaselineSnapshot(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-TEST",
                    occupancy_baseline=50,
                    average_group_size=2.0,
                    estimated_exits_per_window=0,
                    source_id="test-src",
                    source_timestamp="2026-12-17T03:00:00Z",
                )
            ],
            capacity_metadata=[
                ZoneCapacityMetadata(
                    station_id="DEMO-STN-03",
                    zone_id="ZONE-TEST",
                    configured_capacity=200,
                    capacity_source="SYNTHETIC_TEST",
                    source_id="test-src",
                    source_timestamp="2026-12-17T03:00:00Z",
                )
            ],
        )
        # Same service & leg_index arriving AND departing at DEMO-STN-03 at 07:05Z (loop leg),
        # plus duplicate leg row with +00:00 timestamp variant that MUST deduplicate,
        # plus a distinct leg arriving at 07:08Z with same leg_index=0 on another service.
        leg_loop = {
            "service_id": "SVC-LOOP",
            "leg_index": 0,
            "from_station_id": "DEMO-STN-03",
            "to_station_id": "DEMO-STN-03",
            "predicted_departure_utc": "2026-12-17T07:05:00Z",
            "predicted_arrival_utc": "2026-12-17T07:05:00Z",
            "status": "OK",
        }
        leg_loop_dup_tz = {
            **leg_loop,
            "predicted_departure_utc": "2026-12-17T07:05:00+00:00",
            "predicted_arrival_utc": "2026-12-17T07:05:00+00:00",
        }
        leg_other_svc = {
            "service_id": "SVC-OTHER",
            "leg_index": 0,
            "from_station_id": "DEMO-STN-02",
            "to_station_id": "DEMO-STN-03",
            "predicted_departure_utc": "2026-12-17T06:30:00Z",
            "predicted_arrival_utc": "2026-12-17T07:08:00Z",
            "status": "OK",
        }
        mock_fc = EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={"leg_estimates": [leg_loop, leg_loop_dup_tz, leg_other_svc]},
            explanation="Loop + duplicate + second service test.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=ctx.overall_freshness_status,
            limitations=["test"],
            source_id="test",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="TEST",
        )
        res = evaluate_platformflow(
            ctx,
            fogcast_result=mock_fc,
            window_minutes=15,
            window_start_utc="2026-12-17T07:00:00Z",
            generated_at="2026-12-17T03:06:00Z",
        )
        zone = res.result["zone_estimates"][0]
        # 2 distinct arrivals (SVC-LOOP + SVC-OTHER), 1 distinct departure (SVC-LOOP)
        # occupancy = 50 + 2*2.0 - 1*2.0 - 0 = 52.0
        self.assertEqual(zone["arrivals_t"], 2)
        self.assertEqual(zone["departures_t"], 1)
        self.assertEqual(zone["estimated_occupancy"], 52.0)

    def test_prevents_double_counting_duplicate_service_leg_events(self) -> None:
        ctx = build_sample_scenario_context(seed_delay_minutes=0.0, include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(ctx, generated_at="2026-12-17T03:06:00Z")
        duplicated_legs = [*fogcast_res.result["leg_estimates"], *fogcast_res.result["leg_estimates"]]
        dup_fogcast = EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={"leg_estimates": duplicated_legs},
            explanation="Duplicate rows test.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=fogcast_res.provenance.freshness_status,
            limitations=["test"],
            source_id="test",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="TEST",
        )
        res_clean = evaluate_platformflow(
            ctx,
            fogcast_result=fogcast_res,
            window_start_utc="2026-12-17T07:00:00Z",
            generated_at="2026-12-17T03:06:00Z",
        )
        res_dup = evaluate_platformflow(
            ctx,
            fogcast_result=dup_fogcast,
            window_start_utc="2026-12-17T07:00:00Z",
            generated_at="2026-12-17T03:06:00Z",
        )
        self.assertEqual(
            res_clean.result["zone_estimates"],
            res_dup.result["zone_estimates"],
        )

    def test_rejects_invalid_window_minutes(self) -> None:
        ctx = build_sample_scenario_context(include_unknown_fixtures=False)
        fogcast_res = evaluate_fogcast(ctx)
        for bad_w in (0, -5, True):
            with self.assertRaises(ContractValidationError):
                evaluate_platformflow(ctx, fogcast_result=fogcast_res, window_minutes=bad_w)


if __name__ == "__main__":
    unittest.main()
