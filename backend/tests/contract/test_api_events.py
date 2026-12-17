"""Contract tests for EventBridge events, DynamoDB key builders, and HTTP API envelopes."""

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
from railfrost.api.contracts import (  # noqa: E402
    CreateScenarioResponse,
    PublicErrorResponse,
    ScenarioStatusResponse,
)
from railfrost.domain.constants import (  # noqa: E402
    DataMode,
    EngineName,
    FreshnessStatus,
    ScenarioLifecycleState,
)
from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.events.contracts import (  # noqa: E402
    ScenarioRequestedEvent,
    build_idempotency_key,
)
from railfrost.provenance.envelope import ProvenanceEnvelope  # noqa: E402
from railfrost.repositories.dynamo_keys import (  # noqa: E402
    compute_ttl_epoch,
    engine_result_key,
    event_idempotency_key,
    scenario_meta_key,
    scenario_summary_key,
)


class ApiAndEventContractTests(unittest.TestCase):
    def test_scenario_requested_event_and_idempotency_key(self) -> None:
        context = build_sample_scenario_context()
        event = ScenarioRequestedEvent.from_scenario_context(
            context, event_id="evt_demo_001"
        )
        payload = event.to_dict()
        self.assertEqual(payload["event_type"], "ScenarioRequested")
        self.assertEqual(payload["scenario_id"], context.scenario_id)
        self.assertEqual(payload["input_hash"], context.input_hash)

        k1 = build_idempotency_key(
            scenario_id=context.scenario_id, input_hash=context.input_hash
        )
        k2 = build_idempotency_key(
            scenario_id=context.scenario_id, input_hash=context.input_hash
        )
        self.assertEqual(k1, k2)
        self.assertTrue(k1.startswith("idem_"))

        with self.assertRaises(ContractValidationError):
            build_idempotency_key(scenario_id=context.scenario_id, input_hash="bad-hash")

        with self.assertRaises(ContractValidationError):
            ScenarioRequestedEvent(
                event_id="evt_bad_01",
                event_type="ScenarioRequested",
                schema_version="2.0.0",
                scenario_id=context.scenario_id,
                occurred_at=context.occurred_at,
                data_mode=DataMode.SIMULATED,
                corridor_id=context.corridor_id,
                disruption=context.disruption,
                dataset_version="",
                engine_bundle_version="2.0.0",
                input_hash=context.input_hash,
            )

    def test_dynamo_single_table_keys_and_7_day_ttl(self) -> None:
        self.assertEqual(
            scenario_meta_key("scn_123"),
            {"PK": "SCENARIO#scn_123", "SK": "META"},
        )
        self.assertEqual(
            scenario_summary_key("scn_123"),
            {"PK": "SCENARIO#scn_123", "SK": "RESULT#SUMMARY"},
        )
        self.assertEqual(
            engine_result_key("scn_123", EngineName.FOGCAST),
            {"PK": "SCENARIO#scn_123", "SK": "ENGINE#FOGCAST"},
        )
        self.assertEqual(
            event_idempotency_key("evt_123"),
            {"PK": "EVENT#evt_123", "SK": "IDEMPOTENCY"},
        )

        t0 = compute_ttl_epoch("2026-12-17T00:00:00Z", ttl_days=7)
        t_ref = int(__import__("datetime").datetime(2026, 12, 24, 0, 0, tzinfo=__import__("datetime").timezone.utc).timestamp())
        self.assertEqual(t0, t_ref)

    def test_api_response_envelopes_carry_provenance(self) -> None:
        context = build_sample_scenario_context()
        prov = ProvenanceEnvelope.build(
            data_mode=DataMode.SIMULATED,
            generated_at="2026-12-17T03:06:00Z",
            input_hash=context.input_hash,
            freshness_status=FreshnessStatus.UNKNOWN,
            limitations=["Local contract check only; AWS not deployed."],
        )

        created = CreateScenarioResponse(
            scenario_id=context.scenario_id,
            state=ScenarioLifecycleState.ACCEPTED,
            provenance=prov,
        ).to_dict()
        self.assertEqual(created["state"], "ACCEPTED")
        self.assertEqual(created["dataset_version"], "demo-corridor-v1")
        self.assertEqual(created["engine_bundle_version"], "2.0.0")
        self.assertIn("provenance", created)

        status = ScenarioStatusResponse(
            scenario_id=context.scenario_id,
            state=ScenarioLifecycleState.PROCESSING,
            provenance=prov,
        ).to_dict()
        self.assertEqual(status["state"], "PROCESSING")
        self.assertEqual(status["freshness_status"], "UNKNOWN")

        err = PublicErrorResponse(
            error_code="INVALID_PAYLOAD",
            message="Validation failed.",
            provenance=prov,
        ).to_dict()
        self.assertEqual(err["error"]["code"], "INVALID_PAYLOAD")
        self.assertNotIn("traceback", str(err).lower())


if __name__ == "__main__":
    unittest.main()
