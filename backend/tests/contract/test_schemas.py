"""Contract tests for ScenarioContext, EngineResult, PII rejection, and UNKNOWN preservation."""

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
    UNKNOWN_VALUE,
    DataMode,
    EngineName,
    EngineStatus,
    FreshnessStatus,
    ScenarioLifecycleState,
)
from railfrost.domain.exceptions import (  # noqa: E402
    ContractValidationError,
    IntegrityMismatchError,
    PrivacyViolationError,
)
from railfrost.provenance.envelope import ProvenanceEnvelope  # noqa: E402
from railfrost.schemas.results import EngineResult, ScenarioBundleResult  # noqa: E402
from railfrost.schemas.scenario import (  # noqa: E402
    PassengerRoutingPreferences,
    ScenarioContext,
)


class SchemaContractTests(unittest.TestCase):
    def test_scenario_context_roundtrip_and_tamper_detection(self) -> None:
        context = build_sample_scenario_context()
        serialized = context.to_dict()

        reconstructed = ScenarioContext.from_dict(serialized)
        self.assertEqual(reconstructed.input_hash, context.input_hash)
        self.assertEqual(reconstructed.dataset_version, "demo-corridor-v1")
        self.assertEqual(reconstructed.engine_bundle_version, "2.0.0")
        self.assertEqual(reconstructed.overall_freshness_status, FreshnessStatus.UNKNOWN)

        tampered = dict(serialized)
        tampered["disruption"] = dict(serialized["disruption"], seed_delay_minutes=90)
        with self.assertRaises(IntegrityMismatchError):
            ScenarioContext.from_dict(tampered)

    def test_rejects_negative_delay(self) -> None:
        with self.assertRaises(ContractValidationError):
            build_sample_scenario_context(seed_delay_minutes=-5)

    def test_rejects_pii_and_medical_diagnoses(self) -> None:
        with self.assertRaises(PrivacyViolationError):
            PassengerRoutingPreferences.from_dict(
                {"step_free_required": True, "pnr": "1234567890"}
            )
        with self.assertRaises(PrivacyViolationError):
            PassengerRoutingPreferences.from_dict({"disability_diagnosis": "mobility"})
        with self.assertRaises(PrivacyViolationError):
            PassengerRoutingPreferences.from_dict({"pnr_number": "12345"})
        with self.assertRaises(PrivacyViolationError):
            PassengerRoutingPreferences.from_dict({"gpsCoordinates": "28.6,77.2"})

        with self.assertRaises(ContractValidationError):
            PassengerRoutingPreferences.from_dict({"step_free_required": "false"})

        context_dict = build_sample_scenario_context().to_dict()
        context_dict["disruption"] = dict(
            context_dict["disruption"], phone_number="9999999999"
        )
        with self.assertRaises(PrivacyViolationError):
            ScenarioContext.from_dict(context_dict)

    def test_normal_fresh_vs_stale_telemetry_and_zero_delay_boundary(self) -> None:
        fresh_ctx = build_sample_scenario_context(
            seed_delay_minutes=0.0,
            include_unknown_fixtures=False,
        )
        self.assertEqual(fresh_ctx.overall_freshness_status, FreshnessStatus.FRESH)
        self.assertEqual(fresh_ctx.disruption.seed_delay_minutes, 0.0)

        stale_ctx = build_sample_scenario_context(
            seed_delay_minutes=0.0,
            include_unknown_fixtures=False,
            service_source_timestamp="2026-12-17T01:00:00Z",
        )
        self.assertEqual(stale_ctx.overall_freshness_status, FreshnessStatus.STALE)
        self.assertNotEqual(fresh_ctx.input_hash, stale_ctx.input_hash)

    def test_duplicate_logical_inputs_order_invariance_and_missing_data_errors(self) -> None:
        ctx_a = build_sample_scenario_context(include_unknown_fixtures=False)
        payload = ctx_a.to_dict()
        payload["service_timeline"] = list(reversed(payload["service_timeline"]))
        payload["zone_baseline_data"] = list(reversed(payload["zone_baseline_data"]))
        payload["capacity_metadata"] = list(reversed(payload["capacity_metadata"]))
        payload["occurred_at"] = "2026-12-17T03:05:00+00:00"
        del payload["input_hash"]

        ctx_b = ScenarioContext.from_dict(payload)
        self.assertEqual(ctx_a.input_hash, ctx_b.input_hash)
        self.assertEqual(ctx_a.to_dict(), ctx_b.to_dict())

        # Missing nested key or wrong nested type must raise ContractValidationError, never KeyError/TypeError.
        bad_payload = ctx_a.to_dict()
        bad_payload["disruption"] = {"disruption_type": "FOG", "severity": "BAD_ENUM"}
        with self.assertRaises(ContractValidationError):
            ScenarioContext.from_dict(bad_payload)

        bad_baselines = ctx_a.to_dict()
        bad_baselines["zone_baseline_data"] = "not-a-list"
        with self.assertRaises(ContractValidationError):
            ScenarioContext.from_dict(bad_baselines)

    def test_bundle_result_enforces_slot_names_and_hash_consistency(self) -> None:
        ctx = build_sample_scenario_context(include_unknown_fixtures=False)
        prov = ProvenanceEnvelope.build(
            data_mode=DataMode.ESTIMATED_SIMULATION,
            generated_at="2026-12-17T03:06:00Z",
            input_hash=ctx.input_hash,
            freshness_status=ctx.overall_freshness_status,
            limitations=["Contract validation check only."],
        )

        def make_res(name: EngineName, status: EngineStatus = EngineStatus.OK, input_hash: str | None = None) -> EngineResult:
            return EngineResult.build(
                engine_name=name,
                status=status,
                result={"ok": True},
                explanation="Contract check.",
                generated_at="2026-12-17T03:06:00Z",
                input_hash=input_hash or ctx.input_hash,
                freshness_status=ctx.overall_freshness_status,
                limitations=["Contract validation check only."],
                source_id="demo-corridor-v1",
                source_timestamp="2026-12-17T03:00:00Z",
                rule_id=f"{name.value}_TEST",
            )

        valid_bundle = ScenarioBundleResult(
            scenario_id=ctx.scenario_id,
            state=ScenarioLifecycleState.COMPLETE,
            fogcast=make_res(EngineName.FOGCAST),
            fogbridge=make_res(EngineName.FOGBRIDGE),
            platformflow=make_res(EngineName.PLATFORMFLOW),
            journeyguard=make_res(EngineName.JOURNEYGUARD),
            alert_gate=make_res(EngineName.ALERT_GATE, status=EngineStatus.PASSENGER_INFO),
            provenance=prov,
        )
        self.assertEqual(valid_bundle.to_dict()["state"], "COMPLETE")

        with self.assertRaises(ContractValidationError):
            ScenarioBundleResult(
                scenario_id=ctx.scenario_id,
                state=ScenarioLifecycleState.COMPLETE,
                fogcast=make_res(EngineName.FOGBRIDGE),  # Wrong slot!
                fogbridge=make_res(EngineName.FOGBRIDGE),
                platformflow=make_res(EngineName.PLATFORMFLOW),
                journeyguard=make_res(EngineName.JOURNEYGUARD),
                alert_gate=make_res(EngineName.ALERT_GATE, status=EngineStatus.PASSENGER_INFO),
                provenance=prov,
            )

        with self.assertRaises(IntegrityMismatchError):
            ScenarioBundleResult(
                scenario_id=ctx.scenario_id,
                state=ScenarioLifecycleState.COMPLETE,
                fogcast=make_res(EngineName.FOGCAST, input_hash="b" * 64),
                fogbridge=make_res(EngineName.FOGBRIDGE),
                platformflow=make_res(EngineName.PLATFORMFLOW),
                journeyguard=make_res(EngineName.JOURNEYGUARD),
                alert_gate=make_res(EngineName.ALERT_GATE, status=EngineStatus.PASSENGER_INFO),
                provenance=prov,
            )

    def test_preserves_unknown_capacity_in_scenario_context(self) -> None:
        context = build_sample_scenario_context()
        unknown_zones = [
            item
            for item in context.capacity_metadata
            if item.station_id == "DEMO-STN-03" and item.zone_id == "ZONE-WAITING-ANNEX"
        ]
        self.assertEqual(len(unknown_zones), 1)
        self.assertEqual(unknown_zones[0].configured_capacity, UNKNOWN_VALUE)

    def test_engine_result_carries_required_provenance_and_attribution(self) -> None:
        context = build_sample_scenario_context()
        result = EngineResult.build(
            engine_name=EngineName.FOGCAST,
            status=EngineStatus.OK,
            result={"note": "contract shape check"},
            explanation="Deterministic contract serialization test.",
            generated_at="2026-12-17T03:06:00Z",
            input_hash=context.input_hash,
            freshness_status=context.overall_freshness_status,
            limitations=["Simulated fixture only."],
            source_id="demo-corridor-v1-services",
            source_timestamp="2026-12-17T03:00:00Z",
            rule_id="FOGCAST_CONTRACT_CHECK",
            data_mode=DataMode.ESTIMATED_SIMULATION,
        )
        payload = result.to_dict()

        for required_key in (
            "engine_name",
            "engine_version",
            "status",
            "result",
            "explanation",
            "warnings",
            "limitations",
            "generated_at",
            "data_mode",
            "dataset_version",
            "engine_bundle_version",
            "input_hash",
            "freshness_status",
            "provenance",
            "attribution",
        ):
            self.assertIn(required_key, payload)


if __name__ == "__main__":
    unittest.main()
