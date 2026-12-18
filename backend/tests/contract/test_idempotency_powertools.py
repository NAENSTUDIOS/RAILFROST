"""Unit & integration tests for AWS Lambda Powertools 3.42.1 DynamoDB idempotency."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.aws_fakes import (  # noqa: E402
    FakeLambdaContext,
    InMemoryDynamoDBClient,
    InMemoryEventBridgeClient,
    InMemoryS3Client,
)
from railfrost.api.lambda_handler import CommandRuntime  # noqa: E402
from railfrost.api.lambda_handler import lambda_handler as command_handler  # noqa: E402
from railfrost.domain.constants import DATASET_VERSION, ScenarioLifecycleState  # noqa: E402
from railfrost.events.publisher import EventBridgePublisher  # noqa: E402
from railfrost.events.worker_handler import (  # noqa: E402
    WorkerRuntime,
    build_worker_idempotency_config,
    build_worker_persistence_layer,
    lambda_handler as worker_handler,
)
from railfrost.repositories.dynamo_keys import POWERTOOLS_IDEMPOTENCY_PK  # noqa: E402
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository  # noqa: E402
from railfrost.repositories.s3_fixtures import S3FixtureRepository  # noqa: E402


class TestPowertoolsIdempotency(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.repo = DynamoDBScenarioRepository(
            table_name="railfrost-dev-state", dynamodb_client=self.ddb
        )
        self.s3_repo = S3FixtureRepository(
            bucket_name="railfrost-dev-fixtures", s3_client=self.s3
        )
        self.publisher = EventBridgePublisher(
            event_bus_name="railfrost-dev-scenarios", events_client=self.eb
        )
        self.cmd_runtime = CommandRuntime(
            table_name="railfrost-dev-state",
            fixtures_bucket="railfrost-dev-fixtures",
            event_bus_name="railfrost-dev-scenarios",
            region_name="ap-south-1",
            repo=self.repo,
            s3_repo=self.s3_repo,
            publisher=self.publisher,
            now_fn=lambda: "2026-12-17T03:05:00Z",
        )
        self.worker_runtime = WorkerRuntime(
            table_name="railfrost-dev-state",
            fixtures_bucket="railfrost-dev-fixtures",
            region_name="ap-south-1",
            repo=self.repo,
            s3_repo=self.s3_repo,
            persistence_store=build_worker_persistence_layer(
                table_name="railfrost-dev-state", dynamodb_client=self.ddb
            ),
            idempotency_config=build_worker_idempotency_config(),
            now_fn=lambda: "2026-12-17T03:05:05Z",
        )

    def _submit_scenario_and_get_sqs_event(self, delay: float = 45.0) -> tuple[str, dict]:
        api_event = {
            "rawPath": "/v1/scenarios",
            "requestContext": {
                "http": {"method": "POST", "path": "/v1/scenarios"},
                "authorizer": {
                    "jwt": {
                        "claims": {
                            "sub": "op-sub-1",
                            "cognito:username": "railfrost-command-operator",
                            "aud": "operator-command-client",
                            "token_use": "id",
                            "cognito:groups": ["operator"],
                        }
                    }
                },
            },
            "headers": {"content-type": "application/json"},
            "body": json.dumps(
                {
                    "corridor_id": "DEMO-FOG-CORRIDOR-1",
                    "occurred_at": "2026-12-17T03:05:00Z",
                    "disruption": {
                        "disruption_type": "DENSE_WINTER_FOG",
                        "severity": "HIGH",
                        "seed_delay_minutes": delay,
                        "origin_station_id": "DEMO-STN-01",
                        "affected_service_id": "DEMO-SVC-101",
                    },
                    "passenger_routing_preferences": {
                        "step_free_required": False,
                        "avoid_crowded_zones": True,
                    },
                    "origin_node_id": "NODE-PF-1",
                    "destination_node_id": "NODE-PF-2",
                    "include_unknown_fixtures": False,
                }
            ),
        }
        resp = command_handler(api_event, FakeLambdaContext(), runtime=self.cmd_runtime)
        self.assertEqual(resp["statusCode"], 202)
        scenario_id = json.loads(resp["body"])["scenario_id"]
        records = self.eb.to_sqs_records()
        return scenario_id, {"Records": [records[-1]]}

    def test_first_execution_and_completed_duplicate_are_idempotent(self) -> None:
        scenario_id, sqs_event = self._submit_scenario_and_get_sqs_event()
        ctx = FakeLambdaContext()

        # First execution
        res1 = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(res1, {"batchItemFailures": []})

        idem_items = [
            v for (pk, _), v in self.ddb.items.items() if pk == POWERTOOLS_IDEMPOTENCY_PK
        ]
        self.assertEqual(len(idem_items), 1)
        idem_record = idem_items[0]
        self.assertTrue(idem_record["SK"]["S"].startswith("ScenarioRequested#"))
        self.assertEqual(idem_record["idempotency_status"]["S"], "COMPLETED")
        self.assertIn("expires_at", idem_record)
        self.assertIn("idempotency_validation", idem_record)

        puts_after_first = self.ddb.call_counts["put_item"]
        s3_calls_after_first = len(self.s3.get_calls)

        # Duplicate SQS delivery with identical event_id & payload
        with patch(
            "railfrost.events.worker_handler.run_coupled_engines",
            side_effect=AssertionError("Engines must not re-run on completed duplicate!"),
        ):
            res2 = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(res2, {"batchItemFailures": []})
        # Powertools attempts a conditional put_item, gets ConditionalCheckFailedException with ALL_OLD, returns cached response;
        # zero scenario engine/summary writes or S3 calls occur.
        self.assertEqual(len(self.s3.get_calls), s3_calls_after_first)
        self.assertEqual(self.ddb.call_counts["put_item"], puts_after_first + 1)
        bundle = self.repo.get_scenario_bundle(scenario_id)
        self.assertEqual(bundle["meta"]["state"], ScenarioLifecycleState.COMPLETE.value)

    def test_same_event_id_with_changed_payload_is_rejected_without_corrupting_results(self) -> None:
        scenario_id, sqs_event = self._submit_scenario_and_get_sqs_event()
        ctx = FakeLambdaContext()
        res1 = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(res1, {"batchItemFailures": []})

        tampered = copy.deepcopy(sqs_event)
        body = json.loads(tampered["Records"][0]["body"])
        body["detail"]["disruption"]["seed_delay_minutes"] = 99.0
        tampered["Records"][0]["body"] = json.dumps(body)

        res2 = worker_handler(tampered, ctx, runtime=self.worker_runtime)
        self.assertEqual(
            res2,
            {"batchItemFailures": [{"itemIdentifier": tampered["Records"][0]["messageId"]}]},
        )
        # Stored scenario remains COMPLETE and uncorrupted
        bundle = self.repo.get_scenario_bundle(scenario_id)
        self.assertEqual(bundle["meta"]["state"], ScenarioLifecycleState.COMPLETE.value)
        self.assertEqual(
            bundle["meta"]["scenario_context"]["disruption"]["seed_delay_minutes"], 45.0
        )
        self.assertEqual(bundle["engines"]["fogcast"]["input_hash"], bundle["meta"]["input_hash"])

    def test_transient_failure_deletes_lock_and_allows_retry_completion(self) -> None:
        scenario_id, sqs_event = self._submit_scenario_and_get_sqs_event()
        ctx = FakeLambdaContext()

        # Inject transient DynamoDB failure on RESULT#SUMMARY write
        self.ddb.fail_on_operation["put_result_summary"] = ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "retry"}},
            "PutItem",
        )
        res1 = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(
            res1,
            {"batchItemFailures": [{"itemIdentifier": sqs_event["Records"][0]["messageId"]}]},
        )
        # Powertools deletes INPROGRESS lock on exception; since receive_count=1 < max_receive_count=3,
        # scenario must remain nonterminal RETRY_PENDING (NOT FAILED!).
        idem_items = [
            v for (pk, _), v in self.ddb.items.items() if pk == POWERTOOLS_IDEMPOTENCY_PK
        ]
        self.assertEqual(len(idem_items), 0)
        self.assertGreaterEqual(self.ddb.call_counts["delete_item"], 1)
        meta_after_attempt1 = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(
            meta_after_attempt1["state"],
            ScenarioLifecycleState.RETRY_PENDING.value,
        )
        self.assertEqual(meta_after_attempt1["retry_count"], 1)

        # Retry attempt 2 succeeds when transient DynamoDB condition clears
        retry_sqs = copy.deepcopy(sqs_event)
        retry_sqs["Records"][0]["attributes"]["ApproximateReceiveCount"] = "2"
        res2 = worker_handler(retry_sqs, ctx, runtime=self.worker_runtime)
        self.assertEqual(res2, {"batchItemFailures": []})
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

    def test_in_progress_lock_blocks_unexpired_duplicate_and_allows_expired_recovery(self) -> None:
        scenario_id, sqs_event = self._submit_scenario_and_get_sqs_event()
        ctx = FakeLambdaContext()
        # Run once first to obtain canonical PK/SK and validation hash via Powertools, then switch it to INPROGRESS
        res_ok = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(res_ok, {"batchItemFailures": []})

        idem_key = next(
            k for k in self.ddb.items if k[0] == POWERTOOLS_IDEMPOTENCY_PK
        )
        # Simulate another worker currently holding an active UNEXPIRED in-progress lock
        now_ms = int(time.time() * 1000)
        self.ddb.items[idem_key]["idempotency_status"] = {"S": "INPROGRESS"}
        self.ddb.items[idem_key]["in_progress_expiration"] = {"N": str(now_ms + 60_000)}
        self.ddb.items[(f"SCENARIO#{scenario_id}", "META")]["state"] = {"S": "PROCESSING"}

        blocked_res = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(
            blocked_res,
            {"batchItemFailures": [{"itemIdentifier": sqs_event["Records"][0]["messageId"]}]},
        )

        # Now expire in_progress_expiration -> Powertools ConditionExpression lets retry acquire and complete
        self.ddb.items[idem_key]["in_progress_expiration"] = {"N": str(now_ms - 5_000)}
        recovered_res = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(recovered_res, {"batchItemFailures": []})
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

    def test_completed_record_expiration_allows_reexecution(self) -> None:
        scenario_id, sqs_event = self._submit_scenario_and_get_sqs_event()
        ctx = FakeLambdaContext()
        self.assertEqual(worker_handler(sqs_event, ctx, runtime=self.worker_runtime), {"batchItemFailures": []})

        idem_key = next(
            k for k in self.ddb.items if k[0] == POWERTOOLS_IDEMPOTENCY_PK
        )
        # Force completed idempotency record's expires_at into the past
        past_epoch = int(time.time()) - 10
        self.ddb.items[idem_key]["expires_at"] = {"N": str(past_epoch)}

        engines_ran = False
        orig_runner = self.worker_runtime.repo.persist_execution_results

        def _spy_persist(*args, **kwargs):
            nonlocal engines_ran
            engines_ran = True
            return orig_runner(*args, **kwargs)

        with patch.object(self.worker_runtime.repo, "persist_execution_results", side_effect=_spy_persist):
            res2 = worker_handler(sqs_event, ctx, runtime=self.worker_runtime)
        self.assertEqual(res2, {"batchItemFailures": []})
        self.assertTrue(engines_ran)
        # New 7-day future expiry restored
        new_expiry = int(self.ddb.items[idem_key]["expires_at"]["N"])
        self.assertGreater(new_expiry, int(time.time()) + 86400)


if __name__ == "__main__":
    unittest.main()
