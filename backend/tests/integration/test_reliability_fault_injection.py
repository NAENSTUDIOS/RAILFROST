"""Fault-injection reliability tests for RAILFROST 3.1 atomic lifecycle, outbox dispatch, ordering & shared DLQ."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError

TESTS_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = TESTS_DIR.parent / "src"
for p in (str(SRC_DIR), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fixtures.aws_fakes import (
    FakeBedrockRuntimeClient,
    FakeLambdaContext,
    FakeSageMakerRuntimeClient,
    InMemoryDynamoDBClient,
    InMemoryEventBridgeClient,
    InMemoryS3Client,
    InMemorySQSClient,
)
from fixtures.sample_scenarios import build_sample_scenario_context, load_dataset_json
from railfrost.api.lambda_handler import CommandRuntime, lambda_handler as api_handler
from railfrost.domain.constants import (
    DATASET_VERSION,
    SIMULATION_DATASET_VERSION,
    ScenarioLifecycleState,
    SimulationRunState,
)
from railfrost.events.contracts import EVENT_TYPE_SCENARIO_REQUESTED, ScenarioRequestedEvent
from railfrost.events.simulation_controller import (
    SimulationControllerRuntime,
    lambda_handler as controller_handler,
)
from railfrost.events.worker_handler import WorkerRuntime, lambda_handler as worker_handler
from railfrost.provenance.freshness import format_utc_iso8601


class RailfrostReliabilityFaultInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.sqs = InMemorySQSClient()
        self.sm_client = FakeSageMakerRuntimeClient()
        self.bedrock_client = FakeBedrockRuntimeClient()
        self.clock = datetime(2026, 12, 18, 6, 30, 0, tzinfo=timezone.utc)
        self._id_counter = 0

        env = {
            "AWS_REGION": "ap-south-1",
            "RAILFROST_TABLE_NAME": "railfrost-test-table",
            "RAILFROST_FIXTURES_BUCKET": "railfrost-dev-fixtures",
            "RAILFROST_EVENT_BUS_NAME": "railfrost-bus",
            "RAILFROST_SIM_CYCLE_QUEUE_URL": "https://sqs.ap-south-1.amazonaws.com/123456789012/sim-cycles",
            "RAILFROST_SAGEMAKER_ENDPOINT_NAME": "railfrost-dev-delay-forecast",
            "RAILFROST_BEDROCK_MODEL_ID": "apac.amazon.nova-lite-v1:0",
            "RAILFROST_OPERATOR_CLIENT_ID": "operator-command-client",
            "RAILFROST_PAX_CLIENT_ID": "passenger-client",
            "RAILFROST_DESIGNATED_OPERATOR_USERNAME": "railfrost-command-operator",
            "RAILFROST_MAX_DAILY_SIM_RUNS": "20",
            "RAILFROST_MAX_DAILY_SIM_CYCLES": "50",
            "RAILFROST_MAX_DAILY_AI_CALLS": "50",
            "RAILFROST_DLQ_ARN": "arn:aws:sqs:ap-south-1:123456789012:railfrost-dlq",
            "RAILFROST_SQS_MAX_RECEIVE_COUNT": "3",
        }
        self._env_patch = patch.dict(os.environ, env, clear=False)
        self._env_patch.start()

        v1_dir = Path(__file__).resolve().parents[3] / "datasets" / "demo-corridor-v1"
        for name in ("stations.json", "services.json", "station_graphs.json", "baseline_counts.json"):
            self.s3.objects[("railfrost-dev-fixtures", f"{DATASET_VERSION}/{name}")] = (
                v1_dir / name
            ).read_bytes()

        v2_dir = Path(__file__).resolve().parents[3] / "datasets" / "demo-corridor-v2"
        for path in v2_dir.glob("*.json"):
            self.s3.objects[("railfrost-dev-fixtures", f"{SIMULATION_DATASET_VERSION}/{path.name}")] = (
                path.read_bytes()
            )

        def next_now() -> str:
            self.clock += timedelta(seconds=1)
            return format_utc_iso8601(self.clock)

        def next_id(prefix: str) -> str:
            self._id_counter += 1
            return f"{prefix}_fi_{self._id_counter:04d}"

        self.api_runtime = CommandRuntime.from_env(
            dynamodb_client=self.ddb,
            s3_client=self.s3,
            events_client=self.eb,
            sqs_client=self.sqs,
            now_fn=next_now,
            id_factory=next_id,
        )
        self.ctrl_runtime = SimulationControllerRuntime.from_env(
            dynamodb_client=self.ddb,
            s3_client=self.s3,
            sqs_client=self.sqs,
            sagemaker_client=self.sm_client,
            bedrock_client=self.bedrock_client,
            now_fn=next_now,
            id_factory=next_id,
        )
        self.worker_runtime = WorkerRuntime.from_env(
            dynamodb_client=self.ddb,
            s3_client=self.s3,
            now_fn=next_now,
        )
        self.op_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }

    def tearDown(self) -> None:
        self._env_patch.stop()

    def _start_run(self, *, max_cycles: int = 3) -> str:
        resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": self.op_claims}},
                },
                "body": json.dumps({"max_cycles": max_cycles, "interval_seconds": 60, "initial_template_id": "TPL-02"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(resp["statusCode"], 202)
        return json.loads(resp["body"])["run_id"]

    @staticmethod
    def _sqs_event(body: str | dict, msg_id: str, *, source_arn: str = "arn:aws:sqs:ap-south-1:123:q", rcv: int = 1) -> dict:
        return {
            "Records": [
                {
                    "messageId": msg_id,
                    "receiptHandle": f"rh-{msg_id}",
                    "body": body if isinstance(body, str) else json.dumps(body),
                    "attributes": {"ApproximateReceiveCount": str(rcv)},
                    "messageAttributes": {},
                    "md5OfBody": "0" * 32,
                    "eventSource": "aws:sqs",
                    "eventSourceARN": source_arn,
                    "awsRegion": "ap-south-1",
                }
            ]
        }

    # A1. Lifecycle race: Pause between final read and DynamoDB commit
    def test_a1_pause_race_between_read_and_commit_reconciles_without_rerunning_ml_ai(self) -> None:
        run_id = self._start_run(max_cycles=3)
        sqs_before = len(self.sqs.sent_messages)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])

        orig_persist = self.ctrl_runtime.sim_repo.atomic_persist_cycle_results
        injected = {"done": False}

        def racer_persist(*args, **kwargs):
            if not injected["done"]:
                injected["done"] = True
                # Simulate concurrent operator PAUSE right before controller commits RUNNING!
                self.ctrl_runtime.sim_repo.pause_simulation_run(
                    run_id=run_id,
                    now_utc=format_utc_iso8601(self.clock + timedelta(seconds=1)),
                )
            return orig_persist(*args, **kwargs)

        with patch.object(self.ctrl_runtime.sim_repo, "atomic_persist_cycle_results", side_effect=racer_persist):
            res = controller_handler(self._sqs_event(msg1, "sqs-race-pause"), FakeLambdaContext(), runtime=self.ctrl_runtime)

        self.assertEqual(res["batchItemFailures"], [])
        meta = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        # PAUSED must NOT be overwritten back to RUNNING, cycle 1 evidence persisted, 0 extra ML/AI, 0 Cycle 2 enqueued
        self.assertEqual(meta["state"], SimulationRunState.PAUSED.value)
        self.assertEqual(meta["current_cycle"], 1)
        self.assertEqual(len(self.sm_client.invocations), 1)
        self.assertEqual(len(self.bedrock_client.calls), 1)
        self.assertEqual(len(self.sqs.sent_messages), sqs_before)

    # A2. Lifecycle race: Emergency stop between final read and DynamoDB commit
    def test_a2_emergency_stop_race_between_read_and_commit_cannot_overwrite_aborted(self) -> None:
        run_id = self._start_run(max_cycles=3)
        sqs_before = len(self.sqs.sent_messages)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])

        orig_persist = self.ctrl_runtime.sim_repo.atomic_persist_cycle_results
        injected = {"done": False}

        def racer_stop(*args, **kwargs):
            if not injected["done"]:
                injected["done"] = True
                self.ctrl_runtime.sim_repo.request_stop_simulation(
                    run_id=run_id,
                    now_utc=format_utc_iso8601(self.clock + timedelta(seconds=1)),
                )
            return orig_persist(*args, **kwargs)

        with patch.object(self.ctrl_runtime.sim_repo, "atomic_persist_cycle_results", side_effect=racer_stop):
            res = controller_handler(self._sqs_event(msg1, "sqs-race-stop"), FakeLambdaContext(), runtime=self.ctrl_runtime)

        self.assertEqual(res["batchItemFailures"], [])
        meta = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta["state"], SimulationRunState.ABORTED.value)
        self.assertTrue(meta["stop_requested"])
        self.assertEqual(meta["current_cycle"], 1)
        self.assertEqual(len(self.sm_client.invocations), 1)
        self.assertEqual(len(self.bedrock_client.calls), 1)
        self.assertEqual(len(self.sqs.sent_messages), sqs_before)

    # B. Dispatch failure: DynamoDB commit succeeds, SQS send fails, replay recovers exact outbox event
    def test_b_sqs_send_failure_recovers_exact_pending_event_without_duplicate_ml_ai(self) -> None:
        run_id = self._start_run(max_cycles=3)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])

        with patch.object(
            self.sqs,
            "send_message",
            side_effect=ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "SQS down"}}, "SendMessage"),
        ):
            fail_res = controller_handler(
                self._sqs_event(msg1, "sqs-disp-fail-1"), FakeLambdaContext(), runtime=self.ctrl_runtime
            )

        # Failed enqueue MUST return message in batchItemFailures for SQS retry
        self.assertEqual(fail_res["batchItemFailures"], [{"itemIdentifier": "sqs-disp-fail-1"}])
        meta_pending = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_pending["current_cycle"], 1)
        self.assertEqual(meta_pending["state"], SimulationRunState.RUNNING.value)
        pending_outbox = meta_pending["pending_next_dispatch"]
        self.assertEqual(pending_outbox["dispatch_status"], "PENDING")
        expected_event_id = pending_outbox["cycle_event_id"]

        # Replay exact Cycle 1 message -> reconciles outbox, enqueues exact Cycle 2 event, ZERO extra ML/AI!
        sqs_count_before_replay = len(self.sqs.sent_messages)
        replay_res = controller_handler(
            self._sqs_event(msg1, "sqs-disp-retry-1"), FakeLambdaContext(), runtime=self.ctrl_runtime
        )
        self.assertEqual(replay_res["batchItemFailures"], [])
        self.assertEqual(len(self.sqs.sent_messages), sqs_count_before_replay + 1)
        enqueued_c2 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(enqueued_c2["cycle_event_id"], expected_event_id)
        self.assertEqual(enqueued_c2["cycle_index"], 2)
        self.assertEqual(len(self.sm_client.invocations), 1)
        self.assertEqual(len(self.bedrock_client.calls), 1)

        meta_after = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_after["pending_next_dispatch"]["dispatch_status"], "DISPATCHED")

    # C. Message ordering: Cycle 2 arrives before Cycle 1, Cycle 1 completes, duplicate C1 ignored, C2 recovers
    def test_c_out_of_order_future_cycle_retried_and_duplicate_c1_no_repeat_ml_ai(self) -> None:
        run_id = self._start_run(max_cycles=2)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        future_c2 = {"cycle_event_id": "cyc_future_02", "run_id": run_id, "cycle_index": 2}

        # 1. Cycle 2 arrives before Cycle 1 -> NOT dropped; returned in batchItemFailures
        ooo = controller_handler(self._sqs_event(future_c2, "sqs-c2-early"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(ooo["batchItemFailures"], [{"itemIdentifier": "sqs-c2-early"}])
        self.assertEqual(len(self.sm_client.invocations), 0)

        # 2. Cycle 1 arrives and succeeds
        c1 = controller_handler(self._sqs_event(msg1, "sqs-c1-ok"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(c1["batchItemFailures"], [])
        self.assertEqual(len(self.sm_client.invocations), 1)

        # 3. Duplicate Cycle 1 -> acknowledged safely with ZERO extra SageMaker/Bedrock calls
        dup_c1 = controller_handler(self._sqs_event(msg1, "sqs-c1-dup"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(dup_c1["batchItemFailures"], [])
        self.assertEqual(len(self.sm_client.invocations), 1)
        self.assertEqual(len(self.bedrock_client.calls), 1)

        # 4. Retry Cycle 2 -> succeeds cleanly and finishes run!
        c2 = controller_handler(self._sqs_event(future_c2, "sqs-c2-retry"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(c2["batchItemFailures"], [])
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)["state"], SimulationRunState.COMPLETED.value)

    # D. Lifecycle: Pause, Resume (exactly 1 valid next cycle), Stop never restarts, Terminal cannot resume
    def test_d_pause_resume_stop_and_terminal_resume_rejection(self) -> None:
        run_id = self._start_run(max_cycles=2)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(controller_handler(self._sqs_event(msg1, "sqs-d-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"], [])

        # Pause at cycle 1/2
        p = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/pause",
                "rawPath": f"/v1/operator/simulations/{run_id}/pause",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/pause"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(p["statusCode"], 200)

        # Resume schedules exactly ONE valid next cycle (cycle 2)
        sqs_before_resume = len(self.sqs.sent_messages)
        r = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(r["statusCode"], 200)
        self.assertEqual(len(self.sqs.sent_messages), sqs_before_resume + 1)
        resumed_msg = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(resumed_msg["cycle_index"], 2)

        # Execute Cycle 2 -> COMPLETED
        self.assertEqual(controller_handler(self._sqs_event(resumed_msg, "sqs-d-c2"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"], [])
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)["state"], SimulationRunState.COMPLETED.value)

        # Terminal COMPLETED run CANNOT be resumed (409)
        bad_resume = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(bad_resume["statusCode"], 409)

        # Emergency stop on a second run never restarts when an in-flight message arrives
        run2 = self._start_run(max_cycles=3)
        msg_r2 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run2}/stop",
                "rawPath": f"/v1/operator/simulations/{run2}/stop",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run2}/stop"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        sm_before_stop = len(self.sm_client.invocations)
        controller_handler(self._sqs_event(msg_r2, "sqs-stopped-r2"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(len(self.sm_client.invocations), sm_before_stop)
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run2)["state"], SimulationRunState.ABORTED.value)

    # E. Shared DLQ: Scenario vs Simulation-Cycle vs Malformed quarantine
    def test_e_shared_dlq_classifies_scenario_simulation_cycle_and_malformed_safely(self) -> None:
        ctx = build_sample_scenario_context(scenario_id="scn_dlq_target_01", include_unknown_fixtures=False)
        self.worker_runtime.repo.create_initial_scenario(
            context=ctx,
            event_id="evt_dlq_scn_01",
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            now_utc=format_utc_iso8601(self.clock),
        )
        eb_event = {
            "source": "railfrost.command",
            "detail-type": EVENT_TYPE_SCENARIO_REQUESTED,
            "detail": ScenarioRequestedEvent.from_scenario_context(
                ctx, event_id="evt_dlq_scn_01"
            ).to_dict(),
        }
        sim_cycle_dlq_body = {
            "cycle_event_id": "cyc_dlq_fail_02",
            "eventId": "cyc_dlq_fail_02",
            "run_id": "sim_dlq_run_09",
            "runId": "sim_dlq_run_09",
            "cycle_index": 2,
            "cycleNumber": 2,
            "stateVersion": 3,
            "occurredAt": "2026-12-18T06:35:00Z",
        }
        dlq_arn = "arn:aws:sqs:ap-south-1:123456789012:railfrost-dlq"
        batch_event = {
            "Records": [
                self._sqs_event(eb_event, "dlq-msg-scn", source_arn=dlq_arn, rcv=3)["Records"][0],
                self._sqs_event(sim_cycle_dlq_body, "dlq-msg-sim", source_arn=dlq_arn, rcv=3)["Records"][0],
                self._sqs_event("{not-valid-json", "dlq-msg-bad", source_arn=dlq_arn, rcv=3)["Records"][0],
            ]
        }
        res = worker_handler(batch_event, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res["batchItemFailures"], [])

        # Scenario marked FAILED cleanly
        scn_meta = self.worker_runtime.repo.get_scenario_record("scn_dlq_target_01")
        self.assertEqual(scn_meta["state"], ScenarioLifecycleState.FAILED.value)
        self.assertTrue(scn_meta["dlq_archived"])

        # Inspect INDEX#DLQ archive entries: all 3 distinct classifications preserved!
        archived = self.worker_runtime.repo.list_dlq_archived_events(limit=10)
        by_msg = {item["message_id"]: item for item in archived}
        self.assertEqual(by_msg["dlq-msg-scn"]["entity_type"], "DLQ_ARCHIVE")
        self.assertEqual(by_msg["dlq-msg-scn"]["scenario_id"], "scn_dlq_target_01")

        sim_entry = by_msg["dlq-msg-sim"]
        self.assertEqual(sim_entry["entity_type"], "SIMULATION_CYCLE_DLQ")
        self.assertEqual(sim_entry["dlq_classification"], "SIMULATION_CYCLE_DLQ")
        self.assertEqual(sim_entry["run_id"], "sim_dlq_run_09")
        self.assertEqual(sim_entry["cycle_event_id"], "cyc_dlq_fail_02")
        self.assertEqual(sim_entry["cycle_index"], 2)
        self.assertEqual(sim_entry["state_version"], 3)
        self.assertFalse(sim_entry["auto_restarted"])
        self.assertEqual(sim_entry["recovery_status"], "STALE_OR_MISMATCHED_IGNORED")
        self.assertFalse(sim_entry["manual_recovery_required"])

        mal_entry = by_msg["dlq-msg-bad"]
        self.assertEqual(mal_entry["entity_type"], "DLQ_ARCHIVE")
        self.assertFalse(mal_entry["correlated"])
        self.assertEqual(mal_entry["scenario_id"], "UNKNOWN")

    # F. Durable resume dispatch: SQS send failure preserves PENDING outbox & retry recovers exact event
    def test_f_durable_resume_dispatch_and_sqs_failure_recovery(self) -> None:
        run_id = self._start_run(max_cycles=2)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(
            controller_handler(self._sqs_event(msg1, "sqs-f-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )
        p = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/pause",
                "rawPath": f"/v1/operator/simulations/{run_id}/pause",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/pause"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(p["statusCode"], 200)

        # Resume fails at SQS send -> DynamoDB still holds state=RUNNING + pending_next_dispatch=PENDING
        with patch.object(
            self.sqs,
            "send_message",
            side_effect=ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "SQS down"}}, "SendMessage"),
        ):
            failed_resume = api_handler(
                {
                    "version": "2.0",
                    "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                    "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                    "headers": {},
                    "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.api_runtime,
            )
        self.assertEqual(failed_resume["statusCode"], 502)
        meta_pending = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_pending["state"], SimulationRunState.RUNNING.value)
        self.assertEqual(meta_pending["pending_next_dispatch"]["dispatch_status"], "PENDING")
        expected_eid = meta_pending["pending_next_dispatch"]["cycle_event_id"]

        # Retry POST /resume -> reconciles exact same deterministic event and marks DISPATCHED
        sqs_before = len(self.sqs.sent_messages)
        ok_resume = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(ok_resume["statusCode"], 200)
        body = json.loads(ok_resume["body"])
        self.assertEqual(body["next_cycle_event_id"], expected_eid)
        self.assertEqual(body["dispatch_status"], "DISPATCHED")
        self.assertEqual(len(self.sqs.sent_messages), sqs_before + 1)

        resumed_msg = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(resumed_msg["cycle_event_id"], expected_eid)
        self.assertEqual(
            controller_handler(self._sqs_event(resumed_msg, "sqs-f-c2"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)["state"], SimulationRunState.COMPLETED.value)

    # G. Actionable, authenticated simulation DLQ recovery + role isolation
    def test_g_authenticated_simulation_dlq_recovery_and_isolation(self) -> None:
        run_id = self._start_run(max_cycles=2)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(
            controller_handler(self._sqs_event(msg1, "sqs-g-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )

        # Cycle 2 fails into shared DLQ using authoritative pending dispatch event_id & state_version
        meta_c1 = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        pending_c2 = meta_c1["pending_next_dispatch"]
        dlq_arn = "arn:aws:sqs:ap-south-1:123456789012:railfrost-dlq"
        dlq_body = {
            "cycle_event_id": pending_c2["cycle_event_id"],
            "run_id": run_id,
            "cycle_index": 2,
            "stateVersion": meta_c1["state_version"],
        }
        worker_handler(
            self._sqs_event(dlq_body, "dlq-sim-g", source_arn=dlq_arn, rcv=3),
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        meta_after_dlq = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_after_dlq["state"], "RECOVERY_REQUIRED")
        self.assertIsNone(meta_after_dlq.get("pending_next_dispatch"))

        # Operator overview and simulations catalog surface the pending DLQ cycle
        sim_list = json.loads(
            api_handler(
                {
                    "version": "2.0",
                    "routeKey": "GET /v1/operator/simulations",
                    "rawPath": "/v1/operator/simulations",
                    "headers": {},
                    "requestContext": {"http": {"method": "GET", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.api_runtime,
            )["body"]
        )
        self.assertEqual(len(sim_list["dlq_simulation_cycles"]), 1)
        self.assertEqual(sim_list["dlq_simulation_cycles"][0]["run_id"], run_id)
        dlq_sk = sim_list["dlq_simulation_cycles"][0]["dlq_sk"]

        # Anonymous & Passenger attempts to recover simulation DLQ MUST fail closed (401 / 403)
        anon_rec = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "anon"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(anon_rec["statusCode"], 401)

        pax_rec = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"},
                    "authorizer": {"jwt": {"claims": {"sub": "pax-1", "aud": "passenger-client", "token_use": "id", "cognito:groups": ["passenger"]}}},
                },
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "pax"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(pax_rec["statusCode"], 403)

        # Designated operator recovers DLQ cycle -> dispatches Cycle 2 & audit-marks DLQ record resolved
        op_rec = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "Verified transient Bedrock/SQS recovery."}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(op_rec["statusCode"], 200)
        rec_body = json.loads(op_rec["body"])
        self.assertEqual(rec_body["dispatch_status"], "DISPATCHED")
        self.assertEqual(rec_body["next_cycle_index"], 2)

        meta_after_rec = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_after_rec["state"], "RUNNING")
        self.assertEqual(meta_after_rec["recovered_from_event_id"], pending_c2["cycle_event_id"])
        self.assertEqual(meta_after_rec["recovered_from_cycle"], 2)
        self.assertEqual(meta_after_rec["pending_next_dispatch"]["recovered_from_dlq_sk"], dlq_sk)
        self.assertEqual(meta_after_rec["recovery_note"], "Verified transient Bedrock/SQS recovery.")

        archived = self.worker_runtime.repo.list_dlq_archived_events(limit=10)
        sim_dlq = next(a for a in archived if a.get("entity_type") == "SIMULATION_CYCLE_DLQ")
        self.assertEqual(sim_dlq["recovery_status"], "RECOVERED_RESUMED")
        self.assertFalse(sim_dlq["manual_recovery_required"])

        # Duplicate recovery request for an already-resolved DLQ record MUST return 409 Conflict
        dup_rec = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "Duplicate"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(dup_rec["statusCode"], 409)

        # Complete Cycle 2, then confirm terminal run CANNOT be recovered via RECOVER_DLQ_CYCLE (409)
        rec_msg = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(
            controller_handler(self._sqs_event(rec_msg, "sqs-g-c2"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )
        terminal_rec = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "Terminal check"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(terminal_rec["statusCode"], 409)

    # H. Stale/mismatched DLQ records ignored & missing dlq_sk rejected
    def test_h_stale_dlq_ignored_and_missing_dlq_sk_rejected(self) -> None:
        run_id = self._start_run(max_cycles=3)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(
            controller_handler(self._sqs_event(msg1, "sqs-h-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )
        meta_before = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_before["state"], "RUNNING")

        # Stale DLQ message with mismatched cycle_event_id and state_version MUST NOT mutate run state
        dlq_arn = "arn:aws:sqs:ap-south-1:123456789012:railfrost-dlq"
        stale_body = {
            "cycle_event_id": "cyc_stale_wrong_id",
            "run_id": run_id,
            "cycle_index": 2,
            "stateVersion": 99,
        }
        worker_handler(
            self._sqs_event(stale_body, "dlq-sim-h-stale", source_arn=dlq_arn, rcv=3),
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        meta_after = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_after["state"], "RUNNING")
        self.assertEqual(meta_after["state_version"], meta_before["state_version"])

        archived = self.worker_runtime.repo.list_dlq_archived_events(limit=10)
        stale_rec = next(a for a in archived if a.get("cycle_event_id") == "cyc_stale_wrong_id")
        self.assertEqual(stale_rec["recovery_status"], "STALE_OR_MISMATCHED_IGNORED")
        self.assertFalse(stale_rec["manual_recovery_required"])

        # Missing dlq_sk on RECOVER_DLQ_CYCLE MUST return 400
        missing_sk_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "note": "missing sk"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(missing_sk_resp["statusCode"], 400)

    # I. Missing queue configuration fails closed, dispatch status checks event_id, and PENDING recovery replays idempotently
    def test_i_resume_missing_queue_fails_and_dispatch_conflict_checks_event_id(self) -> None:
        from dataclasses import replace
        from railfrost.domain.exceptions import IdempotencyConflictError

        run_id = self._start_run(max_cycles=3)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(
            controller_handler(self._sqs_event(msg1, "sqs-i-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)["batchItemFailures"],
            [],
        )
        meta_c1 = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        pending_c2 = meta_c1["pending_next_dispatch"]

        # Mismatched cycle_event_id on update_next_cycle_dispatch_status raises DISPATCH_STATE_CONFLICT
        wrong_dispatch = dict(pending_c2)
        wrong_dispatch["cycle_event_id"] = "cyc_wrong_event_id"
        with self.assertRaises(IdempotencyConflictError):
            self.ctrl_runtime.sim_repo.update_next_cycle_dispatch_status(
                run_id=run_id,
                expected_state_version=meta_c1["state_version"],
                pending_dispatch=wrong_dispatch,
                dispatch_status="DISPATCHED",
                now_utc="2026-12-18T12:00:00Z",
            )

        # Put run into RECOVERY_REQUIRED via matching DLQ
        dlq_arn = "arn:aws:sqs:ap-south-1:123456789012:railfrost-dlq"
        worker_handler(
            self._sqs_event(
                {
                    "cycle_event_id": pending_c2["cycle_event_id"],
                    "run_id": run_id,
                    "cycle_index": 2,
                    "stateVersion": meta_c1["state_version"],
                },
                "dlq-sim-i",
                source_arn=dlq_arn,
                rcv=3,
            ),
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        archived = self.worker_runtime.repo.list_dlq_archived_events(limit=10)
        sim_dlq = next(a for a in archived if a.get("entity_type") == "SIMULATION_CYCLE_DLQ")
        dlq_sk = sim_dlq["SK"]

        # Missing queue URL on API runtime MUST fail (never 200)
        no_queue_runtime = replace(self.api_runtime, sim_cycle_queue_url="")
        no_q_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "no queue"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=no_queue_runtime,
        )
        self.assertEqual(no_q_resp["statusCode"], 503)
        # Run remains RECOVERY_REQUIRED because no transition happened without queue
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)["state"], "RECOVERY_REQUIRED")

        # Simulate SQS send failure on first recovery attempt -> transitions to RUNNING with PENDING dispatch, returns 502
        with patch.object(
            self.sqs,
            "send_message",
            side_effect=ClientError({"Error": {"Code": "ServiceUnavailable", "Message": "SQS down"}}, "SendMessage"),
        ):
            fail_sqs_resp = api_handler(
                {
                    "version": "2.0",
                    "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                    "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                    "headers": {"Content-Type": "application/json"},
                    "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                    "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "SQS transient fail"}),
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.api_runtime,
            )
        self.assertEqual(fail_sqs_resp["statusCode"], 502)
        meta_pending = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_pending["state"], "RUNNING")
        pending_rec_id = meta_pending["pending_next_dispatch"]["cycle_event_id"]

        # Retry same recovery request -> reuses persisted pending event ID and marks DISPATCHED (200)
        retry_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"}, "authorizer": {"jwt": {"claims": self.op_claims}}},
                "body": json.dumps({"action": "RECOVER_DLQ_CYCLE", "dlq_sk": dlq_sk, "note": "SQS retry"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(retry_resp["statusCode"], 200)
        retry_body = json.loads(retry_resp["body"])
        self.assertEqual(retry_body["dispatch_status"], "DISPATCHED")
        sent_payload = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        self.assertEqual(sent_payload["cycle_event_id"], pending_rec_id)


if __name__ == "__main__":
    unittest.main()
