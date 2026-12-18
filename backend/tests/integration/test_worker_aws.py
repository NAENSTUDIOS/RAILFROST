"""AWS SQS Worker & end-to-end Command -> EventBridge -> SQS -> Worker -> Read integration tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import unittest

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
from railfrost.domain.constants import (  # noqa: E402
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    PipelineStage,
    ScenarioLifecycleState,
)
from railfrost.events.publisher import EventBridgePublisher  # noqa: E402
from railfrost.events.worker_handler import (  # noqa: E402
    WorkerRuntime,
    build_worker_idempotency_config,
    build_worker_persistence_layer,
    lambda_handler as worker_handler,
)
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository  # noqa: E402
from railfrost.repositories.s3_fixtures import S3FixtureRepository  # noqa: E402

PROVENANCE_KEYS = {
    "data_mode",
    "dataset_version",
    "engine_bundle_version",
    "generated_at",
    "input_hash",
    "freshness_status",
    "limitations",
}


class TestWorkerLambdaAndPipelineIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.counter = 0

        def _seq_id(prefix: str) -> str:
            self.counter += 1
            return f"{prefix}_int_{self.counter:03d}"

        self.repo = DynamoDBScenarioRepository(
            table_name="railfrost-dev-state", dynamodb_client=self.ddb
        )
        self.s3_repo = S3FixtureRepository(
            bucket_name="railfrost-dev-fixtures", s3_client=self.s3
        )
        self.cmd_runtime = CommandRuntime(
            table_name="railfrost-dev-state",
            fixtures_bucket="railfrost-dev-fixtures",
            event_bus_name="railfrost-dev-scenarios",
            region_name="ap-south-1",
            repo=self.repo,
            s3_repo=self.s3_repo,
            publisher=EventBridgePublisher(
                event_bus_name="railfrost-dev-scenarios", events_client=self.eb
            ),
            now_fn=lambda: "2026-12-17T03:05:00Z",
            id_factory=_seq_id,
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
            now_fn=lambda: "2026-12-17T03:05:04Z",
        )

    def _create_scenario(self, **overrides) -> tuple[str, dict]:
        body = {
            "corridor_id": "DEMO-FOG-CORRIDOR-1",
            "occurred_at": "2026-12-17T03:05:00Z",
            "disruption": {
                "disruption_type": "DENSE_WINTER_FOG",
                "severity": "HIGH",
                "seed_delay_minutes": 45.0,
                "origin_station_id": "DEMO-STN-01",
                "affected_service_id": "DEMO-SVC-101",
            },
            "passenger_routing_preferences": {
                "step_free_required": True,
                "avoid_crowded_zones": True,
            },
            "origin_node_id": "NODE-PF-1",
            "destination_node_id": "NODE-PF-2",
        }
        body.update(overrides)
        resp = command_handler(
            {
                "rawPath": "/v1/scenarios",
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/scenarios"},
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "sub": "op-1",
                                "cognito:username": "railfrost-command-operator",
                                "aud": "operator-command-client",
                                "token_use": "id",
                                "cognito:groups": ["operator"],
                            }
                        }
                    },
                },
                "headers": {"content-type": "application/json"},
                "body": json.dumps(body),
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(resp["statusCode"], 202)
        scn_id = json.loads(resp["body"])["scenario_id"]
        sqs_record = self.eb.to_sqs_records()[-1]
        return scn_id, sqs_record

    def test_end_to_end_command_eventbridge_sqs_worker_and_get_read(self) -> None:
        scenario_id, sqs_rec = self._create_scenario()
        worker_res = worker_handler(
            {"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(worker_res, {"batchItemFailures": []})

        get_res = command_handler(
            {
                "rawPath": f"/v1/scenarios/{scenario_id}",
                "requestContext": {
                    "http": {"method": "GET", "path": f"/v1/scenarios/{scenario_id}"}
                },
                "headers": {},
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(get_res["statusCode"], 200)
        data = json.loads(get_res["body"])
        self.assertEqual(data["state"], ScenarioLifecycleState.COMPLETE.value)
        self.assertTrue(PROVENANCE_KEYS.issubset(data.keys()))
        self.assertEqual(data["dataset_version"], DATASET_VERSION)
        self.assertEqual(data["engine_bundle_version"], ENGINE_BUNDLE_VERSION)

        # Verify all five engine results exist and share the exact input_hash
        bundle = data["bundle"]
        self.assertEqual(set(bundle["engines"].keys()), {"fogcast", "fogbridge", "platformflow", "journeyguard", "alert_gate"})
        for eng_name, eng_item in bundle["engines"].items():
            self.assertEqual(eng_item["input_hash"], data["input_hash"], msg=f"Mismatch in {eng_name}")

        self.assertEqual(
            bundle["engines"]["alert_gate"]["result"]["dispatch_status"],
            "NOT_DISPATCHED_POLICY_ONLY",
        )
        self.assertEqual(
            bundle["engines"]["journeyguard"]["result"]["route_status"],
            "NO_KNOWN_STEP_FREE_ROUTE",
        )

        # Verify authentic end-to-end pipeline telemetry progression
        stages = [item["stage"] for item in data["pipeline_telemetry"]]
        self.assertEqual(
            stages,
            [
                PipelineStage.COMMAND_ACCEPTED.value,
                PipelineStage.EVENTBRIDGE_PUBLISH_ACCEPTED.value,
                PipelineStage.SQS_MESSAGE_RECEIVED.value,
                PipelineStage.WORKER_STARTED.value,
                PipelineStage.ENGINE_EXECUTION_COMPLETED.value,
                PipelineStage.RESULTS_PERSISTED.value,
                PipelineStage.SCENARIO_COMPLETED.value,
            ],
        )

    def test_invalid_event_version_and_missing_scenario_report_batch_failures(self) -> None:
        _, valid_rec = self._create_scenario()
        bad_version_rec = copy.deepcopy(valid_rec)
        bad_version_rec["messageId"] = "msg-bad-ver"
        body = json.loads(bad_version_rec["body"])
        body["detail"]["schema_version"] = "9.9.9"
        bad_version_rec["body"] = json.dumps(body)

        missing_scn_rec = copy.deepcopy(valid_rec)
        missing_scn_rec["messageId"] = "msg-missing-scn"
        body2 = json.loads(missing_scn_rec["body"])
        body2["detail"]["scenario_id"] = "scn_does_not_exist"
        missing_scn_rec["body"] = json.dumps(body2)

        res = worker_handler(
            {"Records": [bad_version_rec, missing_scn_rec]},
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        self.assertEqual(
            res,
            {
                "batchItemFailures": [
                    {"itemIdentifier": "msg-bad-ver"},
                    {"itemIdentifier": "msg-missing-scn"},
                ]
            },
        )

    def test_input_hash_mismatch_fails_worker_and_marks_failed(self) -> None:
        scenario_id, sqs_rec = self._create_scenario()
        tampered = copy.deepcopy(sqs_rec)
        body = json.loads(tampered["body"])
        body["detail"]["input_hash"] = "0" * 64
        tampered["body"] = json.dumps(body)

        res = worker_handler(
            {"Records": [tampered]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(
            res, {"batchItemFailures": [{"itemIdentifier": tampered["messageId"]}]}
        )
        meta = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta["state"], ScenarioLifecycleState.FAILED.value)
        self.assertEqual(meta["failure_reason_code"], "INPUT_HASH_MISMATCH")

    def test_missing_s3_object_during_worker_execution_fails_without_local_fallback(self) -> None:
        scenario_id, sqs_rec = self._create_scenario()
        self.s3.objects.pop(("railfrost-dev-fixtures", "demo-corridor-v1/station_graphs.json"))

        # Attempt 1 (< maxReceiveCount=5): no local fallback, nonterminal RETRY_PENDING
        res = worker_handler(
            {"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(
            res, {"batchItemFailures": [{"itemIdentifier": sqs_rec["messageId"]}]}
        )
        meta1 = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta1["state"], ScenarioLifecycleState.RETRY_PENDING.value)
        self.assertEqual(meta1["last_error_code"], "DATASET_OBJECT_MISSING")

        # Attempt 5 (== maxReceiveCount=5): exhausted retries mark terminal FAILED
        final_rec = copy.deepcopy(sqs_rec)
        final_rec["attributes"]["ApproximateReceiveCount"] = "5"
        res3 = worker_handler(
            {"Records": [final_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(
            res3, {"batchItemFailures": [{"itemIdentifier": final_rec["messageId"]}]}
        )
        meta3 = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta3["state"], ScenarioLifecycleState.FAILED.value)
        self.assertEqual(meta3["failure_reason_code"], "DATASET_OBJECT_MISSING")

    def test_partial_batch_response_succeeds_for_valid_item_and_retries_only_bad_item(self) -> None:
        scn_ok, rec_ok = self._create_scenario()
        rec_ok["messageId"] = "msg-good-1"

        rec_bad = copy.deepcopy(rec_ok)
        rec_bad["messageId"] = "msg-bad-2"
        rec_bad["body"] = "{invalid-json"

        res = worker_handler(
            {"Records": [rec_ok, rec_bad]},
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        self.assertEqual(
            res,
            {"batchItemFailures": [{"itemIdentifier": "msg-bad-2"}]},
        )
        self.assertEqual(
            self.repo.get_scenario_record(scn_ok)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

    def test_recoverable_failure_lifecycle_accepted_processing_retry_pending_then_complete(self) -> None:
        scenario_id, sqs_rec = self._create_scenario()
        # 1. Starts ACCEPTED
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.ACCEPTED.value,
        )

        # 2. Verify PROCESSING mid-flight & fail attempt 1 transiently
        observed_midflight_states: list[str] = []
        orig_load = self.s3_repo.load_dataset_bundle
        from railfrost.domain.exceptions import DatasetLoadError

        attempt = 0

        def _flaky_load(version: str):
            nonlocal attempt
            attempt += 1
            observed_midflight_states.append(
                self.repo.get_scenario_record(scenario_id)["state"]
            )
            if attempt == 1:
                raise DatasetLoadError("DATASET_S3_ERROR", "Transient S3 throttling")
            return orig_load(version)

        orig_impl = self.worker_runtime.s3_repo.load_dataset_bundle
        self.worker_runtime.s3_repo.load_dataset_bundle = _flaky_load  # type: ignore[method-assign]
        try:
            res1 = worker_handler(
                {"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
            )
            self.assertEqual(
                res1, {"batchItemFailures": [{"itemIdentifier": sqs_rec["messageId"]}]}
            )
            self.assertEqual(
                observed_midflight_states, [ScenarioLifecycleState.PROCESSING.value]
            )
            # 3. Nonterminal RETRY_PENDING after first failure
            meta1 = self.repo.get_scenario_record(scenario_id)
            self.assertEqual(meta1["state"], ScenarioLifecycleState.RETRY_PENDING.value)
            self.assertEqual(meta1["retry_count"], 1)
            self.assertEqual(meta1["max_receive_count"], 5)

            # 4 & 5. SQS retries (ApproximateReceiveCount=2) and succeeds -> COMPLETE
            retry_rec = copy.deepcopy(sqs_rec)
            retry_rec["attributes"]["ApproximateReceiveCount"] = "2"
            res2 = worker_handler(
                {"Records": [retry_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
            )
            self.assertEqual(res2, {"batchItemFailures": []})
            self.assertEqual(
                observed_midflight_states,
                [
                    ScenarioLifecycleState.PROCESSING.value,
                    ScenarioLifecycleState.PROCESSING.value,
                ],
            )
            meta2 = self.repo.get_scenario_record(scenario_id)
            self.assertEqual(meta2["state"], ScenarioLifecycleState.COMPLETE.value)
            stages = [item["stage"] for item in meta2["pipeline_telemetry"]]
            self.assertIn(PipelineStage.RETRY_PENDING.value, stages)
            self.assertIn(PipelineStage.SCENARIO_COMPLETED.value, stages)
        finally:
            self.worker_runtime.s3_repo.load_dataset_bundle = orig_impl  # type: ignore[method-assign]

    def test_exhausted_retries_and_dlq_observer_visible_to_operator_including_silent_timeout(self) -> None:
        from fixtures.aws_fakes import InMemorySQSClient
        from unittest.mock import patch

        self.cmd_runtime.sqs_client = InMemorySQSClient(visible=0, not_visible=0)
        self.cmd_runtime.dlq_url = "https://sqs.ap-south-1.amazonaws.com/000000000000/railfrost-dev-scenario-dlq"
        scenario_id, sqs_rec = self._create_scenario()

        # Simulate attempt 1 & attempt 2 recoverable failures -> RETRY_PENDING
        with patch.object(
            self.worker_runtime.s3_repo,
            "load_dataset_bundle",
            side_effect=RuntimeError("S3 outage"),
        ):
            for attempt_num in (1, 2):
                rec = copy.deepcopy(sqs_rec)
                rec["attributes"]["ApproximateReceiveCount"] = str(attempt_num)
                res = worker_handler(
                    {"Records": [rec]}, FakeLambdaContext(), runtime=self.worker_runtime
                )
                self.assertEqual(
                    res, {"batchItemFailures": [{"itemIdentifier": rec["messageId"]}]}
                )
                self.assertEqual(
                    self.repo.get_scenario_record(scenario_id)["state"],
                    ScenarioLifecycleState.RETRY_PENDING.value,
                )

        # Simulate attempt 5 crashing/timing out before catch block runs -> SQS moves message to DLQ while META still says RETRY_PENDING
        dlq_rec = self.eb.to_dlq_sqs_records(receive_count=5)[-1]
        dlq_res = worker_handler(
            {"Records": [dlq_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(dlq_res, {"batchItemFailures": []})

        meta_after_dlq = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta_after_dlq["state"], ScenarioLifecycleState.FAILED.value)
        self.assertTrue(meta_after_dlq["dlq_archived"])
        self.assertEqual(meta_after_dlq["failure_reason_code"], "SQS_DLQ_EXHAUSTED")
        self.assertIn(
            PipelineStage.SQS_DLQ_ARCHIVED.value,
            [s["stage"] for s in meta_after_dlq["pipeline_telemetry"]],
        )

        # Operator overview detects exhausted DLQ event & terminal FAILED state with zero scan
        ov_res = command_handler(
            {
                "rawPath": "/v1/operator/overview",
                "requestContext": {
                    "http": {"method": "GET", "path": "/v1/operator/overview"},
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "sub": "op-1",
                                "cognito:username": "railfrost-command-operator",
                                "aud": "operator-command-client",
                                "token_use": "id",
                                "cognito:groups": ["operator"],
                            }
                        }
                    },
                },
                "headers": {},
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(ov_res["statusCode"], 200)
        ov_data = json.loads(ov_res["body"])
        self.assertTrue(ov_data["dlq_status"]["exhausted_detected"])
        self.assertEqual(ov_data["dlq_status"]["archived_dlq_count"], 1)
        self.assertEqual(ov_data["failed_count"], 1)
        self.assertEqual(
            ov_data["dlq_status"]["dlq_exhausted_scenarios"][0]["scenario_id"],
            scenario_id,
        )

    def test_terminal_failure_cannot_become_complete_without_explicit_operator_recovery(self) -> None:
        scenario_id, sqs_rec = self._create_scenario()
        # Reach terminal failure via retry exhaustion on attempt 5
        final_rec = copy.deepcopy(sqs_rec)
        final_rec["attributes"]["ApproximateReceiveCount"] = "5"
        self.ddb.fail_on_operation["put_result_summary"] = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "DDB failed"}},
            "PutItem",
        )
        res_fail = worker_handler(
            {"Records": [final_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(
            res_fail, {"batchItemFailures": [{"itemIdentifier": final_rec["messageId"]}]}
        )
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.FAILED.value,
        )

        # Subsequent normal worker invocation (even with healthy DDB/S3) MUST NOT overwrite FAILED -> COMPLETE
        blocked_res = worker_handler(
            {"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(
            blocked_res, {"batchItemFailures": [{"itemIdentifier": sqs_rec["messageId"]}]}
        )
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.FAILED.value,
        )
        self.assertIsNone(self.repo.get_scenario_bundle(scenario_id)["summary"])

        # Non-operator cannot invoke recovery
        forbidden = command_handler(
            {
                "rawPath": f"/v1/operator/scenarios/{scenario_id}/acknowledge",
                "requestContext": {
                    "http": {"method": "POST"},
                    "authorizer": {"jwt": {"claims": {"sub": "guest", "cognito:groups": ["viewer"]}}},
                },
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"action": "REPROCESS_FAILED_SCENARIO", "note": "unauthorized"}),
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(forbidden["statusCode"], 403)

        # Explicit authorized operator recovery reopens FAILED -> ACCEPTED & publishes new recovery event
        recover_res = command_handler(
            {
                "rawPath": f"/v1/operator/scenarios/{scenario_id}/acknowledge",
                "requestContext": {
                    "http": {"method": "POST"},
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "sub": "op-1",
                                "cognito:username": "railfrost-command-operator",
                                "aud": "operator-command-client",
                                "token_use": "id",
                                "cognito:groups": ["operator"],
                            }
                        }
                    },
                },
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps(
                    {
                        "action": "REPROCESS_FAILED_SCENARIO",
                        "note": "DynamoDB transient outage cleared; reprocess scenario.",
                    }
                ),
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(recover_res["statusCode"], 200)
        rec_body = json.loads(recover_res["body"])
        self.assertEqual(rec_body["state"], ScenarioLifecycleState.ACCEPTED.value)

        recovered_sqs = self.eb.to_sqs_records()[-1]
        worker_ok = worker_handler(
            {"Records": [recovered_sqs]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(worker_ok, {"batchItemFailures": []})
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

    def test_completed_scenario_never_becomes_failed_on_duplicate_or_late_dlq(self) -> None:
        from railfrost.repositories.dynamo_keys import POWERTOOLS_IDEMPOTENCY_PK
        from unittest.mock import patch

        scenario_id, sqs_rec = self._create_scenario()
        self.assertEqual(
            worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime),
            {"batchItemFailures": []},
        )
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

        # 1. Exact duplicate -> remains COMPLETE
        self.assertEqual(
            worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime),
            {"batchItemFailures": []},
        )
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

        # 2. Tampered payload duplicate (IdempotencyValidationError) -> remains COMPLETE
        tampered = copy.deepcopy(sqs_rec)
        b = json.loads(tampered["body"])
        b["detail"]["input_hash"] = "f" * 64
        tampered["body"] = json.dumps(b)
        worker_handler({"Records": [tampered]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

        # 3. Simulate expired idempotency record + failure on attempt 5 -> ConditionExpression blocks FAILED overwrite
        for k in [k for k in self.ddb.items if k[0] == POWERTOOLS_IDEMPOTENCY_PK]:
            self.ddb.items.pop(k)
        final_dup = copy.deepcopy(sqs_rec)
        final_dup["attributes"]["ApproximateReceiveCount"] = "5"
        with patch.object(
            self.worker_runtime.s3_repo,
            "load_dataset_bundle",
            side_effect=RuntimeError("Late failure"),
        ):
            worker_handler({"Records": [final_dup]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

        # 4. Late DLQ message for completed scenario -> archived cleanly without changing COMPLETE state
        dlq_rec = self.eb.to_dlq_sqs_records(receive_count=5)[-1]
        worker_handler({"Records": [dlq_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.COMPLETE.value,
        )

    def test_partial_batch_recoverable_failure_keeps_sibling_complete(self) -> None:
        scn_ok, rec_ok = self._create_scenario(occurred_at="2026-12-17T03:05:00Z")
        scn_retry, rec_retry = self._create_scenario(occurred_at="2026-12-17T03:06:00Z")
        rec_ok["messageId"] = "msg-ok-1"
        rec_retry["messageId"] = "msg-retry-2"

        # Inject missing S3 object ONLY on scn_retry by tampering nothing in body and failing on second call
        orig_load = self.worker_runtime.s3_repo.load_dataset_bundle
        call_num = 0

        def _fail_second_record(version: str):
            nonlocal call_num
            call_num += 1
            if call_num == 2:
                raise RuntimeError("Transient error on second batch item")
            return orig_load(version)

        self.worker_runtime.s3_repo.load_dataset_bundle = _fail_second_record  # type: ignore[method-assign]
        try:
            res = worker_handler(
                {"Records": [rec_ok, rec_retry]},
                FakeLambdaContext(),
                runtime=self.worker_runtime,
            )
            self.assertEqual(res, {"batchItemFailures": [{"itemIdentifier": "msg-retry-2"}]})
            self.assertEqual(
                self.repo.get_scenario_record(scn_ok)["state"],
                ScenarioLifecycleState.COMPLETE.value,
            )
            self.assertEqual(
                self.repo.get_scenario_record(scn_retry)["state"],
                ScenarioLifecycleState.RETRY_PENDING.value,
            )
        finally:
            self.worker_runtime.s3_repo.load_dataset_bundle = orig_load  # type: ignore[method-assign]

    def test_eventbridge_target_delivery_failure_dlq_archival_and_operator_visibility(self) -> None:
        from railfrost.api.lambda_handler import lambda_handler as command_handler
        from railfrost.repositories.dynamo_keys import DLQ_INDEX_PK

        scenario_id, _ = self._create_scenario()
        # Scenario was ACCEPTED and EventBridge PutEvents succeeded, then EventBridge-to-SQS target
        # delivery failed past RetryPolicy and EventBridge DeadLetterConfig routed it to ScenarioProcessingDLQ.
        eb_dlq_rec = self.eb.to_eventbridge_dlq_sqs_records(
            error_code="ERROR_FROM_TARGET",
            error_message="SQS destination throttled across retries.",
        )[-1]

        res = worker_handler(
            {"Records": [eb_dlq_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(res, {"batchItemFailures": []})

        meta = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta["state"], ScenarioLifecycleState.FAILED.value)
        self.assertTrue(meta["dlq_archived"])
        self.assertEqual(meta["dlq_origin"], "EVENTBRIDGE_TARGET_DELIVERY")
        self.assertEqual(meta["failure_reason_code"], "EVENTBRIDGE_TARGET_ERROR_FROM_TARGET")

        dlq_items = self.repo.list_dlq_archived_events(limit=10)
        self.assertEqual(len(dlq_items), 1)
        self.assertEqual(dlq_items[0]["PK"], DLQ_INDEX_PK)
        self.assertTrue(dlq_items[0]["correlated"])
        self.assertEqual(dlq_items[0]["dlq_origin"], "EVENTBRIDGE_TARGET_DELIVERY")
        self.assertEqual(
            dlq_items[0]["eventbridge_failure"]["error_code"],
            "ERROR_FROM_TARGET",
        )
        self.assertIn(
            "railfrost-dev-scenario-requested",
            dlq_items[0]["eventbridge_failure"]["rule_arn"],
        )

        # Operator overview surfaces the EventBridge failure entry cleanly without scans
        ov_res = command_handler(
            {
                "rawPath": "/v1/operator/overview",
                "requestContext": {
                    "http": {"method": "GET", "path": "/v1/operator/overview"},
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "sub": "op-1",
                                "cognito:username": "railfrost-command-operator",
                                "aud": "operator-command-client",
                                "token_use": "id",
                                "cognito:groups": ["operator"],
                            }
                        }
                    },
                },
                "headers": {},
            },
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(ov_res["statusCode"], 200)
        ov_body = json.loads(ov_res["body"])
        self.assertTrue(ov_body["dlq_status"]["exhausted_detected"])
        self.assertEqual(ov_body["dlq_status"]["archived_dlq_count"], 1)
        self.assertEqual(
            ov_body["dlq_status"]["dlq_exhausted_scenarios"][0]["dlq_origin"],
            "EVENTBRIDGE_TARGET_DELIVERY",
        )
        self.assertEqual(
            ov_body["dlq_status"]["dlq_exhausted_scenarios"][0]["reason_code"],
            "EVENTBRIDGE_TARGET_ERROR_FROM_TARGET",
        )

    def test_malformed_and_uncorrelated_dlq_messages_cannot_fail_active_scenarios(self) -> None:
        scenario_id, _ = self._create_scenario()
        initial_meta = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(initial_meta["state"], ScenarioLifecycleState.ACCEPTED.value)

        # 1. Poison/malformed JSON payload in DLQ naming existing scenario_id -> safely quarantined as RAW
        malformed_dlq = {
            "messageId": "dlq-malformed-1",
            "receiptHandle": "rh-malformed-1",
            "body": json.dumps({"detail": {"scenario_id": scenario_id}}),
            "attributes": {"ApproximateReceiveCount": "1"},
            "messageAttributes": {
                "ERROR_CODE": {"stringValue": "CONNECTION_FAILURE", "dataType": "String"},
            },
            "md5OfBody": "",
            "eventSource": "aws:sqs",
            "eventSourceARN": "arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-scenario-dlq",
            "awsRegion": "ap-south-1",
        }
        res1 = worker_handler(
            {"Records": [malformed_dlq]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(res1, {"batchItemFailures": []})
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.ACCEPTED.value,
        )

        # 2. Valid EventBridge DLQ structure with mismatched event_id targeting active scenario -> active scenario stays untouched
        uncorrelated_rec = self.eb.to_eventbridge_dlq_sqs_records(error_code="ERROR_FROM_TARGET")[-1]
        uncorrelated_rec["messageId"] = "dlq-mismatched-eid"
        body = json.loads(uncorrelated_rec["body"])
        body["detail"]["event_id"] = "evt_stale_other_attempt"
        uncorrelated_rec["body"] = json.dumps(body)

        res2 = worker_handler(
            {"Records": [uncorrelated_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(res2, {"batchItemFailures": []})
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.ACCEPTED.value,
        )
        dlq_items = self.repo.list_dlq_archived_events(limit=10)
        self.assertEqual(len(dlq_items), 2)
        self.assertFalse(any(item["SK"].endswith(f"#{scenario_id}") and item.get("correlated") and item["event_id"] == "evt_stale_other_attempt" for item in dlq_items) is False)

    def test_dlq_archive_failure_returns_batch_item_failure_for_safe_retry(self) -> None:
        scenario_id, _ = self._create_scenario()
        eb_dlq_rec = self.eb.to_eventbridge_dlq_sqs_records(error_code="CONNECTION_FAILURE")[-1]

        # Simulate transient DynamoDB failure during INDEX#DLQ archive put_item
        self.ddb.fail_on_operation["put_item"] = ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "DDB busy"}},
            "PutItem",
        )
        failed_res = worker_handler(
            {"Records": [eb_dlq_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        # Must NOT acknowledge/delete DLQ message while DynamoDB archive fails
        self.assertEqual(
            failed_res,
            {"batchItemFailures": [{"itemIdentifier": eb_dlq_rec["messageId"]}]},
        )
        self.assertEqual(self.repo.list_dlq_archived_events(limit=10), [])
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.ACCEPTED.value,
        )

        # Retry succeeds -> archived cleanly & correlated scenario marked FAILED
        retry_res = worker_handler(
            {"Records": [eb_dlq_rec]}, FakeLambdaContext(), runtime=self.worker_runtime
        )
        self.assertEqual(retry_res, {"batchItemFailures": []})
        self.assertEqual(len(self.repo.list_dlq_archived_events(limit=10)), 1)
        self.assertEqual(
            self.repo.get_scenario_record(scenario_id)["state"],
            ScenarioLifecycleState.FAILED.value,
        )


if __name__ == "__main__":
    unittest.main()
