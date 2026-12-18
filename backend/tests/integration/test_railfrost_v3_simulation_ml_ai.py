"""Integration & ML/AI unit tests for RAILFROST 3.0 bounded autonomous loop, DynamoDB 7-item reconciliation, SageMaker batch & Bedrock Converse."""

from __future__ import annotations

from datetime import datetime, timezone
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
from railfrost.ai.bedrock_director import BedrockScenarioDirector
from railfrost.api.lambda_handler import CommandRuntime, lambda_handler as api_handler
from railfrost.domain.constants import (
    AlertGateDecision,
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    SIMULATION_DATASET_VERSION,
    SimulationRunState,
)
from railfrost.engines.orchestrator import run_coupled_engines
from railfrost.events.simulation_controller import (
    SimulationControllerRuntime,
    lambda_handler as controller_handler,
)
from railfrost.events.worker_handler import WorkerRuntime, lambda_handler as worker_handler
from railfrost.ml.forecaster_client import SageMakerDelayClient
from railfrost.provenance.freshness import format_utc_iso8601
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.repositories.simulation_repo import SimulationRepository
from railfrost.schemas.simulation import CycleIncidentPlan
from railfrost.simulation.corridor_sim import (
    compare_baseline_vs_candidate,
    evaluate_playbook_applicability,
    project_passenger_safe_cycle_view,
    run_shared_cycle_simulation,
)


class RailfrostV3SimulationMlAiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.sqs = InMemorySQSClient()
        self.sm_client = FakeSageMakerRuntimeClient()
        self.bedrock_client = FakeBedrockRuntimeClient()
        self.clock = datetime(2026, 12, 17, 6, 30, 0, tzinfo=timezone.utc)
        self._id_counter = 0

        env = {
            "AWS_REGION": "ap-south-1",
            "RAILFROST_TABLE_NAME": "railfrost-dev-state",
            "RAILFROST_FIXTURES_BUCKET": "railfrost-dev-fixtures",
            "RAILFROST_EVENT_BUS_NAME": "railfrost-dev-scenarios",
            "RAILFROST_SIM_CYCLE_QUEUE_URL": "https://sqs.ap-south-1.amazonaws.com/000000000000/railfrost-dev-sim-cycle-queue",
            "RAILFROST_SAGEMAKER_ENDPOINT_NAME": "railfrost-dev-delay-forecast",
            "RAILFROST_BEDROCK_MODEL_ID": "apac.amazon.nova-lite-v1:0",
        }
        with patch.dict(os.environ, env, clear=False):
            self.api_runtime = CommandRuntime.from_env(
                dynamodb_client=self.ddb,
                s3_client=self.s3,
                events_client=self.eb,
                sqs_client=self.sqs,
                now_fn=lambda: format_utc_iso8601(self.clock),
                id_factory=self._next_id,
            )
            self.ctrl_runtime = SimulationControllerRuntime.from_env(
                dynamodb_client=self.ddb,
                s3_client=self.s3,
                sqs_client=self.sqs,
                sagemaker_client=self.sm_client,
                bedrock_client=self.bedrock_client,
                now_fn=lambda: format_utc_iso8601(self.clock),
                id_factory=self._next_id,
            )
            self.worker_runtime = WorkerRuntime.from_env(
                dynamodb_client=self.ddb,
                s3_client=self.s3,
                now_fn=lambda: format_utc_iso8601(self.clock),
            )

    def _next_id(self, prefix: str) -> str:
        self._id_counter += 1
        return f"{prefix}_v3test_{self._id_counter:04d}"

    def _sqs_event(self, payload: dict, msg_id: str = "sqs-cyc-01") -> dict:
        return {
            "Records": [
                {
                    "messageId": msg_id,
                    "receiptHandle": "rh-01",
                    "body": json.dumps(payload),
                    "attributes": {"ApproximateReceiveCount": "1"},
                    "messageAttributes": {},
                    "md5OfBody": "",
                    "eventSource": "aws:sqs",
                    "eventSourceARN": "arn:aws:sqs:ap-south-1:000000000000:railfrost-dev-sim-cycle-queue",
                    "awsRegion": "ap-south-1",
                }
            ]
        }

    def test_v2_seven_record_partition_reconciliation_and_manifest(self) -> None:
        operator_jwt = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        res = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/scenarios",
                "rawPath": "/v1/scenarios",
                "headers": {"Content-Type": "application/json", "Idempotency-Key": "recon-key-001"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/scenarios"}, "authorizer": {"jwt": {"claims": operator_jwt}}},
                "body": json.dumps(
                    {
                        "corridor_id": "DEMO-FOG-CORRIDOR-1",
                        "origin_node_id": "NODE-PF-1",
                        "destination_node_id": "NODE-PF-2",
                        "passenger_routing_preferences": {
                            "step_free_required": True,
                            "avoid_crowded_zones": True,
                        },
                        "disruption": {
                            "disruption_type": "DENSE_WINTER_FOG",
                            "severity": "HIGH",
                            "affected_service_id": "DEMO-SVC-101",
                            "origin_station_id": "DEMO-STN-01",
                            "seed_delay_minutes": 35,
                        },
                    }
                ),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(res["statusCode"], 202)
        scn_id = json.loads(res["body"])["scenario_id"]

        worker_res = worker_handler(
            {"Records": self.eb.to_sqs_records(receive_count=1)},
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )
        self.assertEqual(worker_res["batchItemFailures"], [])

        # Exact partition count == 7 (META, RESULT#SUMMARY, 5x ENGINE#*), while full table holds 10 (adding INDEX#SCENARIOS + API_IDEMPOTENCY + POWERTOOLS EVENT#IDEMPOTENCY)
        partition_items = [k for k in self.ddb.items if k[0] == f"SCENARIO#{scn_id}"]
        self.assertEqual(len(partition_items), 7)
        self.assertEqual(len(self.ddb.items), 10)
        self.assertIn(("IDEMPOTENCY#API#recon-key-001", "REQUEST"), self.ddb.items)
        self.assertEqual(self.ddb.items[("IDEMPOTENCY#API#recon-key-001", "REQUEST")]["entity_type"]["S"], "API_IDEMPOTENCY")
        manifest = self.api_runtime.repo.get_scenario_record(scn_id)["record_manifest"]
        self.assertEqual(manifest["expected_partition_items"], 7)

    def test_dataset_v2_and_five_coupled_engines_plus_candidate_comparison(self) -> None:
        s3_repo = S3FixtureRepository(bucket_name="railfrost-dev-fixtures", s3_client=self.s3)
        bundle = s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)
        self.assertEqual(len(bundle.services["services"]), 5)
        self.assertEqual(len(bundle.stations["stations"][1]["zones"]), 2)
        self.assertEqual(bundle.passenger_cohorts["total_passengers"], 500)
        self.assertEqual(len(bundle.incident_templates["templates"]), 20)

        tpl02 = bundle.incident_templates["templates"][1]  # TPL-02: lift UNKNOWN
        plan = CycleIncidentPlan.from_template_dict(tpl02)
        base = run_shared_cycle_simulation(
            run_id="sim_unit_01",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=plan,
            occurred_at_utc="2026-12-17T06:30:00Z",
        )
        self.assertEqual(len(base["trains"]), 5)
        self.assertEqual(len(base["platforms"]), 2)
        self.assertEqual(base["passenger_summary"]["total_passengers"], 500)
        for eng in ("fogcast", "fogbridge", "platformflow", "journeyguard", "alert_gate"):
            self.assertIn(eng, base["engines"])
        # Lift UNKNOWN -> JourneyGuard blocks step-free rather than fabricating working lift
        self.assertEqual(base["engines"]["journeyguard"]["status"], "UNKNOWN")

        cand = run_shared_cycle_simulation(
            run_id="sim_unit_01",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=plan,
            occurred_at_utc="2026-12-17T06:30:00Z",
            adjustment=plan.candidate_adjustment,
            mode_label="CANDIDATE",
        )
        comp = compare_baseline_vs_candidate(base, cand)
        self.assertIn("Candidate adjustment applied strictly in synthetic simulation", comp["safety_note"])
        self.assertIn("mean_train_delay_minutes_delta", comp["deltas"])

    def test_sagemaker_batch_inference_and_bedrock_anti_repeat_and_atomic_rollback(self) -> None:
        # 1. Verify SageMaker batches all 5 trains in 1 invocation and degrades to UNKNOWN on error
        sm = SageMakerDelayClient(
            endpoint_name="railfrost-dev-delay-forecast",
            runtime_client=self.sm_client,
        )
        feats = [
            {
                "service_id": f"DEMO-SVC-{i}01",
                "seed_delay_minutes": 20.0 + i * 5,
                "severity_ordinal": 3.0,
                "leg_count": 4.0,
                "scheduled_dwell_minutes": 4.0,
                "affected_service_flag": 1.0 if i <= 2 else 0.0,
                "corridor_disrupted_trains": 2.0,
                "platform_load_ratio": 0.78,
                "cohort_demand_factor": 1.05,
            }
            for i in range(1, 6)
        ]
        sim_delays = {f["service_id"]: 18.0 + i * 3 for i, f in enumerate(feats, start=1)}
        pred = sm.predict_batch(
            train_features=feats,
            simulated_delays_by_service=sim_delays,
            predicted_at_utc="2026-12-17T06:30:00Z",
        )
        self.assertEqual(pred["status"], "OK")
        self.assertEqual(pred["model_version"], "rf-delay-gbdt-v3.0.1")
        self.assertEqual(len(self.sm_client.invocations), 1)
        self.assertEqual(len(pred["predictions"]), 5)
        self.assertIsNotNone(pred["error_metrics"]["mae_minutes"])
        self.assertIn("synthetic", pred["limitation_notice"].lower())

        self.sm_client.fail_error = ClientError(
            {"Error": {"Code": "ModelError", "Message": "Cold start timeout"}}, "InvokeEndpoint"
        )
        degraded = sm.predict_batch(
            train_features=feats,
            simulated_delays_by_service=sim_delays,
            predicted_at_utc="2026-12-17T06:30:00Z",
        )
        self.assertEqual(degraded["status"], "UNKNOWN")

        # 2. Verify Bedrock PII / duplicate-template anti-repeat guards fall back cleanly
        self.bedrock_client.queued_outputs = [
            {
                "executive_summary": "Passenger phone +919876543210 leaked",
                "pnr": "9988776655",  # forbidden PII must reject AI output!
                "evidence_findings": ["x"],
                "discrepancies_identified": ["x"],
                "limitations_disclosed": ["x"],
                "recommended_simulation_adjustments": ["x"],
                "next_template_id": "TPL-02",
                "next_rationale": "repeat",
                "dwell_absorption_bonus_minutes": 1.0,
                "staggered_boarding_relief_ratio": 0.1,
                "pre_transfer_advisory_lead_minutes": 2.0,
            }
        ]

        operator_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        pax_claims = {"sub": "pax-1", "cognito:groups": ["passenger"]}

        # Start bounded 2-cycle run
        start_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "body": json.dumps({"max_cycles": 2, "interval_seconds": 60, "initial_template_id": "TPL-02"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start_resp["statusCode"], 202)
        run_info = json.loads(start_resp["body"])
        run_id = run_info["run_id"]
        self.assertEqual(len(self.sqs.sent_messages), 1)

        # Singleton lock blocks concurrent second simulation start (409)
        conflict_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "body": json.dumps({"max_cycles": 2, "interval_seconds": 60}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(conflict_resp["statusCode"], 409)

        # Process Cycle 1 (hits queued PII Bedrock output -> triggers deterministic fallback & anti-repeat next template!)
        msg1 = json.loads(self.sqs.sent_messages[0]["MessageBody"])
        res1 = controller_handler(self._sqs_event(msg1, "sqs-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res1["batchItemFailures"], [])
        self.assertEqual(len(self.sqs.sent_messages), 2)
        # Verify >= 60s SQS DelaySeconds on next scheduled cycle!
        self.assertGreaterEqual(self.sqs.sent_messages[1]["DelaySeconds"], 60)
        msg2 = json.loads(self.sqs.sent_messages[1]["MessageBody"])
        self.assertEqual(msg2["cycle_index"], 2)

        # Replay duplicate Cycle 1 SQS message -> Powertools idempotency prevents re-running Bedrock/SageMaker
        calls_before = len(self.bedrock_client.calls)
        dup_res = controller_handler(self._sqs_event(msg1, "sqs-c1-dup"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(dup_res["batchItemFailures"], [])
        self.assertEqual(len(self.bedrock_client.calls), calls_before)
        self.assertEqual(len(self.sqs.sent_messages), 2)

        # Process Cycle 2 -> completes run & releases active lock
        res2 = controller_handler(self._sqs_event(msg2, "sqs-c2"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res2["batchItemFailures"], [])
        self.assertEqual(len(self.sqs.sent_messages), 2)  # No Cycle 3 enqueued!

        # Inspect Operator detail API
        detail_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/operator/simulations/{run_id}",
                "rawPath": f"/v1/operator/simulations/{run_id}",
                "headers": {},
                "requestContext": {"http": {"method": "GET", "path": f"/v1/operator/simulations/{run_id}"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(detail_resp["statusCode"], 200)
        detail = json.loads(detail_resp["body"])
        self.assertEqual(detail["meta"]["state"], SimulationRunState.COMPLETED.value)
        self.assertEqual(len(detail["cycles"]), 2)
        self.assertEqual(
            detail["cycles"][0]["artifacts"]["AI#BEDROCK"]["director_source"],
            "DETERMINISTIC_FALLBACK_ON_BEDROCK_REJECT",
        )
        self.assertNotEqual(detail["cycles"][1]["artifacts"]["STATE"]["plan"]["template_id"], "TPL-02")

        # Passenger join & view contains ZERO AI/ML/hash/Dynamo/SQS/SUPPRESS leaks
        api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/passenger/journeys/join",
                "rawPath": "/v1/passenger/journeys/join",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/passenger/journeys/join"}, "authorizer": {"jwt": {"claims": pax_claims}}},
                "body": json.dumps({"journey_access_code": run_info["journey_access_code"]}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        pax_view_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/passenger/journeys/{run_id}",
                "rawPath": f"/v1/passenger/journeys/{run_id}",
                "headers": {},
                "requestContext": {"http": {"method": "GET", "path": f"/v1/passenger/journeys/{run_id}"}, "authorizer": {"jwt": {"claims": pax_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(pax_view_resp["statusCode"], 200)
        pax_blob = pax_view_resp["body"]
        for forbidden in ("SAGEMAKER", "BEDROCK", "rf-delay-gbdt", "input_hash", "NOT_DISPATCHED_POLICY_ONLY", "DynamoDB", "SQS", "journey_code_hash"):
            self.assertNotIn(forbidden, pax_blob)

        # Verify TransactWriteItems atomic rollback leaves 0 partial items on failure
        self.ddb.fail_on_operation["transact_write_items"] = ClientError(
            {"Error": {"Code": "TransactionCanceledException", "Message": "Injected rollback test"}},
            "TransactWriteItems",
        )
        items_before = len(self.ddb.items)
        with self.assertRaises(Exception):
            self.ctrl_runtime.sim_repo.create_simulation_run(
                run_id="sim_rollback_test",
                corridor_id="DEMO-CORRIDOR-V2",
                started_at="2026-12-17T06:40:00Z",
                max_cycles=6,
                interval_seconds=60,
                initial_plan=json.loads(detail_resp["body"])["cycles"][0]["artifacts"]["STATE"]["plan"],
                journey_access_code="RF3-TEST-ROLL-BACK",
            )
        self.assertEqual(len(self.ddb.items), items_before)

    def test_bounds_validation_and_emergency_stop_halts_loop(self) -> None:
        operator_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        too_many = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "body": json.dumps({"max_cycles": 21, "interval_seconds": 60}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(too_many["statusCode"], 400)
        self.assertEqual(json.loads(too_many["body"])["error"]["code"], "SIMULATION_BOUND_EXCEEDED")

        too_fast = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "body": json.dumps({"max_cycles": 6, "interval_seconds": 59}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(too_fast["statusCode"], 400)

        # Start run, then issue STOP before Cycle 1 runs -> controller must skip with 0 Bedrock/SageMaker calls
        started = json.loads(
            api_handler(
                {
                    "version": "2.0",
                    "routeKey": "POST /v1/operator/simulations",
                    "rawPath": "/v1/operator/simulations",
                    "headers": {"Content-Type": "application/json"},
                    "requestContext": {"http": {"method": "POST", "path": "/v1/operator/simulations"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                    "body": json.dumps({"max_cycles": 6, "interval_seconds": 60, "initial_template_id": "TPL-01"}),
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.api_runtime,
            )["body"]
        )
        run_id = started["run_id"]
        stop_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/stop",
                "rawPath": f"/v1/operator/simulations/{run_id}/stop",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {"http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/stop"}, "authorizer": {"jwt": {"claims": operator_claims}}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(stop_resp["statusCode"], 200)
        self.assertEqual(json.loads(stop_resp["body"])["state"], "ABORTED")

        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        sm_before = len(self.sm_client.invocations)
        bd_before = len(self.bedrock_client.calls)
        controller_handler(self._sqs_event(msg1, "sqs-stopped"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(len(self.sm_client.invocations), sm_before)
        self.assertEqual(len(self.bedrock_client.calls), bd_before)

    def test_dynamic_composition_memory_applicability_and_pause_resume_lifecycle(self) -> None:
        s3_repo = S3FixtureRepository(bucket_name="railfrost-dev-fixtures", s3_client=self.s3)
        bundle = s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)

        # 1. Dynamic composition with conflicting telemetry forces STALE -> Alert Gate SUPPRESS
        dyn_plan = CycleIncidentPlan.compose_dynamic(
            title="Cross-Corridor Conflicting Telemetry Test",
            severity="HIGH",
            scenario_category="RARE_CONFLICT",
            disruptions=[
                {
                    "disruption_type": "DENSE_WINTER_FOG",
                    "affected_service_id": "DEMO-SVC-101",
                    "origin_station_id": "DEMO-STN-01",
                    "seed_delay_minutes": 35,
                }
            ],
            platform_1_surge=22,
            platform_2_surge=12,
            lift_pf2_status="AVAILABLE",
            conflicting_source=True,
        )
        self.assertTrue(dyn_plan.template_id.startswith("DYN-"))
        self.assertEqual(dyn_plan.composition_mode, "DYNAMIC_COMPOSED")

        dyn_sim = run_shared_cycle_simulation(
            run_id="sim_dyn_unit",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=dyn_plan,
            occurred_at_utc="2026-12-17T06:30:00Z",
        )
        self.assertEqual(dyn_sim["engines"]["alert_gate"]["result"]["decision"], "SUPPRESS")
        self.assertEqual(dyn_sim["freshness_status"], "STALE")
        self.assertEqual(dyn_sim["engines"]["alert_gate"]["result"]["overall_freshness_status"], "STALE")

        # 2. Playbook applicability filtering: skip REJECTED_NO_GAIN and mismatched conditions
        fresh_plan = CycleIncidentPlan.compose_dynamic(
            title="Fresh Compatible Composition",
            severity="MODERATE",
            scenario_category="COMPOUND",
            disruptions=[
                {
                    "disruption_type": "DENSE_WINTER_FOG",
                    "affected_service_id": "DEMO-SVC-101",
                    "origin_station_id": "DEMO-STN-01",
                    "seed_delay_minutes": 20,
                }
            ],
            platform_1_surge=10,
            platform_2_surge=5,
            lift_pf2_status="AVAILABLE",
            conflicting_source=False,
        )
        app_eval = evaluate_playbook_applicability(
            current_plan=fresh_plan,
            memory_records=[
                {
                    "playbook_id": "pb_rejected_01",
                    "validation_status": "REJECTED_NO_GAIN",
                    "applicable_conditions": {
                        "affected_services": ["DEMO-SVC-101"],
                        "stale_telemetry": False,
                        "lift_pf2_status": "AVAILABLE",
                    },
                    "adjustment": {"dwell_absorption_bonus_minutes": 1},
                },
                {
                    "playbook_id": "pb_mismatch_svc",
                    "validation_status": "VALIDATED",
                    "applicable_conditions": {
                        "affected_services": ["DEMO-SVC-901"],
                        "stale_telemetry": False,
                        "lift_pf2_status": "AVAILABLE",
                    },
                    "adjustment": {"dwell_absorption_bonus_minutes": 3},
                },
                {
                    "playbook_id": "pb_mismatch_lift",
                    "validation_status": "VALIDATED",
                    "applicable_conditions": {
                        "affected_services": ["DEMO-SVC-101"],
                        "stale_telemetry": False,
                        "lift_pf2_status": "UNKNOWN",
                    },
                    "adjustment": {"dwell_absorption_bonus_minutes": 2.5},
                },
                {
                    "playbook_id": "pb_valid_match",
                    "validation_status": "VALIDATED",
                    "applicable_conditions": {
                        "affected_services": ["DEMO-SVC-101"],
                        "stale_telemetry": False,
                        "lift_pf2_status": "AVAILABLE",
                    },
                    "adjustment": {"dwell_absorption_bonus_minutes": 2},
                },
            ],
        )
        self.assertEqual(app_eval["selected_playbook_id"], "pb_valid_match")
        eval_by_id = {row["playbook_id"]: row for row in app_eval["evaluations"]}
        self.assertFalse(eval_by_id["pb_rejected_01"]["applicable"])
        self.assertFalse(eval_by_id["pb_mismatch_svc"]["applicable"])
        self.assertFalse(eval_by_id["pb_mismatch_lift"]["applicable"])
        self.assertTrue(eval_by_id["pb_valid_match"]["applicable"])

        # 3. Happy-path Bedrock DYNAMIC_COMPOSED generation + Pause/Resume lifecycle
        operator_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        start_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "body": json.dumps({"max_cycles": 2, "interval_seconds": 60, "initial_template_id": "TPL-01"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start_resp["statusCode"], 202)
        run_id = json.loads(start_resp["body"])["run_id"]

        # Cycle 1 runs against default FakeBedrockRuntimeClient (returns valid DYNAMIC_COMPOSED plan)
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res1 = controller_handler(self._sqs_event(msg1, "sqs-pr-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res1["batchItemFailures"], [])
        self.assertEqual(len(self.sqs.sent_messages), 2)

        # Pause simulation before queued Cycle 2 arrives
        pause_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/pause",
                "rawPath": f"/v1/operator/simulations/{run_id}/pause",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/pause"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(pause_resp["statusCode"], 200)
        self.assertEqual(json.loads(pause_resp["body"])["state"], SimulationRunState.PAUSED.value)

        # Deliver stale queued Cycle 2 message while PAUSED -> must skip ML/AI and remain PAUSED
        queued_c2 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        sm_before_pause = len(self.sm_client.invocations)
        bd_before_pause = len(self.bedrock_client.calls)
        paused_res = controller_handler(
            self._sqs_event(queued_c2, "sqs-pr-c2-while-paused"),
            FakeLambdaContext(),
            runtime=self.ctrl_runtime,
        )
        self.assertEqual(paused_res["batchItemFailures"], [])
        self.assertEqual(len(self.sm_client.invocations), sm_before_pause)
        self.assertEqual(len(self.bedrock_client.calls), bd_before_pause)

        # Resume simulation -> re-enqueues Cycle 2 and runs DYNAMIC_COMPOSED cycle to COMPLETED
        resume_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"POST /v1/operator/simulations/{run_id}/resume",
                "rawPath": f"/v1/operator/simulations/{run_id}/resume",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": f"/v1/operator/simulations/{run_id}/resume"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(resume_resp["statusCode"], 200)
        resume_body = json.loads(resume_resp["body"])
        self.assertEqual(resume_body["state"], SimulationRunState.RUNNING.value)
        self.assertEqual(resume_body["next_cycle_index"], 2)
        self.assertEqual(len(self.sqs.sent_messages), 3)

        resumed_c2 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res2 = controller_handler(
            self._sqs_event(resumed_c2, "sqs-pr-c2-resumed"),
            FakeLambdaContext(),
            runtime=self.ctrl_runtime,
        )
        self.assertEqual(res2["batchItemFailures"], [])

        detail_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/operator/simulations/{run_id}",
                "rawPath": f"/v1/operator/simulations/{run_id}",
                "headers": {},
                "requestContext": {
                    "http": {"method": "GET", "path": f"/v1/operator/simulations/{run_id}"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        detail = json.loads(detail_resp["body"])
        self.assertEqual(detail["meta"]["state"], SimulationRunState.COMPLETED.value)
        self.assertEqual(len(detail["cycles"]), 2)
        self.assertEqual(
            detail["cycles"][0]["artifacts"]["AI#BEDROCK"]["director_source"],
            "BEDROCK:apac.amazon.nova-lite-v1:0",
        )
        c2_plan = detail["cycles"][1]["artifacts"]["STATE"]["plan"]
        self.assertTrue(c2_plan["template_id"].startswith("DYN-"))
        self.assertEqual(c2_plan["composition_mode"], "DYNAMIC_COMPOSED")

    def test_cumulative_daily_and_monthly_ai_quota_safeguards(self) -> None:
        operator_claims = {
            "sub": "op-quota-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        # Set tight cumulative limits: max 2 runs/day, max 1 cycle/AI call per day across BOTH runtimes
        self.api_runtime.max_daily_sim_runs = 2
        self.api_runtime.max_daily_sim_cycles = 1
        self.api_runtime.max_daily_ai_calls = 1
        self.ctrl_runtime.max_daily_sim_cycles = 1
        self.ctrl_runtime.max_daily_ai_calls = 1

        # Start Run 1 -> allowed (daily runs_started=1)
        start1 = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "body": json.dumps({"max_cycles": 3, "interval_seconds": 60, "initial_template_id": "TPL-01"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start1["statusCode"], 202)
        run_id = json.loads(start1["body"])["run_id"]

        # Cycle 1 succeeds and consumes daily cycle=1 / ai=1
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res1 = controller_handler(self._sqs_event(msg1, "sqs-q-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res1["batchItemFailures"], [])
        self.assertEqual(len(self.bedrock_client.calls), 1)
        self.assertEqual(len(self.sm_client.invocations), 1)

        # Cycle 2 hits max_daily_ai_calls=1 BEFORE invoking SageMaker or Bedrock -> safe ABORTED + SIM_LOCK released
        msg2 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res2 = controller_handler(self._sqs_event(msg2, "sqs-q-c2"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res2["batchItemFailures"], [])
        self.assertEqual(len(self.bedrock_client.calls), 1)  # NO extra Bedrock call!
        self.assertEqual(len(self.sm_client.invocations), 1)  # NO extra SageMaker call!

        halted_meta = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(halted_meta["state"], SimulationRunState.ABORTED.value)
        self.assertEqual(halted_meta["halt_reason_code"], "CUMULATIVE_AI_QUOTA_EXCEEDED")

        # Starting Run 2 after daily cycle/AI quota is already exhausted must fail HTTP 429 cleanly
        start2 = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "body": json.dumps({"max_cycles": 2, "interval_seconds": 60, "initial_template_id": "TPL-02"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start2["statusCode"], 429)
        self.assertEqual(json.loads(start2["body"])["error"]["code"], "CUMULATIVE_SIMULATION_QUOTA_EXCEEDED")

    def test_five_engine_dataset_v2_provenance_consistency_and_v1_compatibility(self) -> None:
        s3_repo = S3FixtureRepository(bucket_name="railfrost-dev-fixtures", s3_client=self.s3)
        v2_bundle = s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)

        # TPL-02 (lift UNKNOWN) + TPL-01 (fresh verified baseline) + candidate pass must all emit demo-corridor-v2
        for tpl_idx, is_healthy_baseline in ((1, False), (0, True)):
            plan = CycleIncidentPlan.from_template_dict(v2_bundle.incident_templates["templates"][tpl_idx])
            base = run_shared_cycle_simulation(
                run_id=f"sim_prov_{tpl_idx}",
                cycle_index=1,
                dataset_bundle=v2_bundle,
                plan=plan,
                occurred_at_utc="2026-12-18T06:30:00Z",
            )
            cand = run_shared_cycle_simulation(
                run_id=f"sim_prov_{tpl_idx}",
                cycle_index=1,
                dataset_bundle=v2_bundle,
                plan=plan,
                occurred_at_utc="2026-12-18T06:30:00Z",
                adjustment=plan.candidate_adjustment,
                mode_label="CANDIDATE",
            )
            for label, outcome in (("baseline", base), ("candidate", cand)):
                for engine_key in ("fogcast", "fogbridge", "platformflow", "journeyguard", "alert_gate"):
                    prov = outcome["engines"][engine_key]["provenance"]
                    self.assertEqual(
                        prov["dataset_version"],
                        SIMULATION_DATASET_VERSION,
                        f"{plan.template_id} {label} {engine_key} emitted {prov['dataset_version']}",
                    )
                    self.assertEqual(prov["engine_bundle_version"], ENGINE_BUNDLE_VERSION)
                reasons = outcome["engines"]["alert_gate"]["result"]["reason_codes"]
                self.assertFalse(
                    any(str(code).startswith("DATASET_VERSION_MISMATCH:") for code in reasons),
                    f"Unexpected DATASET_VERSION_MISMATCH in {plan.template_id} {label}: {reasons}",
                )
            if is_healthy_baseline:
                ag_res = base["engines"]["alert_gate"]["result"]
                self.assertNotIn("UPSTREAM_ERROR_OR_CONTRADICTION", ag_res["reason_codes"])
                self.assertNotEqual(ag_res["decision"], AlertGateDecision.SUPPRESS.value)

        # Legacy V2 path (demo-corridor-v1) must still preserve demo-corridor-v1 provenance across all 5 engines
        v1_station_graphs = load_dataset_json("station_graphs.json")
        v1_ctx = build_sample_scenario_context(seed_delay_minutes=15.0, include_unknown_fixtures=False)
        v1_out = run_coupled_engines(
            v1_ctx,
            station_graph=v1_station_graphs["station_graphs"][0],
            origin_node_id="NODE-ENTRANCE-MAIN",
            destination_node_id="NODE-PF-1",
            generated_at="2026-12-17T03:06:00Z",
        )
        for engine_res in (
            v1_out.fogcast,
            v1_out.fogbridge,
            v1_out.platformflow,
            v1_out.journeyguard,
            v1_out.alert_gate,
        ):
            self.assertEqual(engine_res.provenance.dataset_version, DATASET_VERSION)

    def test_single_cycle_bedrock_throttling_fallback_no_retry_and_completed_polling(self) -> None:
        # 1. Default Bedrock client must enforce max_attempts=1 (zero automatic SDK retries)
        with patch("railfrost.ai.bedrock_director.boto3.client") as mock_boto_client:
            BedrockScenarioDirector(model_id="apac.amazon.nova-lite-v1:0", region_name="ap-south-1")
            mock_boto_client.assert_called_once()
            _, boto_kwargs = mock_boto_client.call_args
            self.assertEqual(boto_kwargs["config"].retries, {"max_attempts": 1})

        # 2. Simulate Bedrock ThrottlingException on a bounded 1-cycle production run
        self.bedrock_client.fail_error = ClientError(
            {"Error": {"Code": "ThrottlingException", "Message": "Rate exceeded"}},
            "Converse",
        )
        operator_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        start_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "body": json.dumps({"max_cycles": 1, "interval_seconds": 60, "initial_template_id": "TPL-02"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start_resp["statusCode"], 202)
        run_id = json.loads(start_resp["body"])["run_id"]

        # Poll BEFORE cycle execution -> RUNNING (0/1)
        poll_before = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/operator/simulations/{run_id}",
                "rawPath": f"/v1/operator/simulations/{run_id}",
                "headers": {},
                "pathParameters": {"runId": run_id},
                "requestContext": {
                    "http": {"method": "GET", "path": f"/v1/operator/simulations/{run_id}"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(poll_before["statusCode"], 200)
        self.assertEqual(json.loads(poll_before["body"])["meta"]["state"], SimulationRunState.RUNNING.value)

        # Execute Cycle 1 controller -> ThrottlingException triggers fallback, 1 Bedrock call only
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res1 = controller_handler(self._sqs_event(msg1, "sqs-throttle-c1"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res1["batchItemFailures"], [])
        self.assertEqual(len(self.bedrock_client.calls), 1)
        self.assertEqual(len(self.sm_client.invocations), 1)

        # Poll AFTER cycle execution -> COMPLETED (1/1), consistent demo-corridor-v2, deterministic fallback recorded
        poll_after = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/operator/simulations/{run_id}",
                "rawPath": f"/v1/operator/simulations/{run_id}",
                "headers": {},
                "pathParameters": {"runId": run_id},
                "requestContext": {
                    "http": {"method": "GET", "path": f"/v1/operator/simulations/{run_id}"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(poll_after["statusCode"], 200)
        bundle_after = json.loads(poll_after["body"])
        self.assertEqual(bundle_after["meta"]["state"], SimulationRunState.COMPLETED.value)
        self.assertEqual(bundle_after["meta"]["current_cycle"], 1)
        self.assertEqual(bundle_after["meta"]["max_cycles"], 1)
        self.assertEqual(len(bundle_after["cycles"]), 1)

        artifacts = bundle_after["cycles"][0]["artifacts"]
        for engine_artifact in (
            "ENGINE#FOGCAST",
            "ENGINE#FOGBRIDGE",
            "ENGINE#PLATFORMFLOW",
            "ENGINE#JOURNEYGUARD",
            "ENGINE#ALERT_GATE",
        ):
            self.assertEqual(artifacts[engine_artifact]["provenance"]["dataset_version"], SIMULATION_DATASET_VERSION)
        alert_reasons = artifacts["ENGINE#ALERT_GATE"]["result"]["reason_codes"]
        self.assertFalse(any(str(code).startswith("DATASET_VERSION_MISMATCH:") for code in alert_reasons))

        ai_art = artifacts["AI#BEDROCK"]
        self.assertEqual(ai_art["status"], "UNKNOWN")
        self.assertEqual(ai_art["director_source"], "DETERMINISTIC_FALLBACK_ON_BEDROCK_REJECT")
        self.assertEqual(ai_art["reason_code"], "BEDROCK_REJECTED:ClientError")
        self.assertEqual(ai_art["invocation_count"], 1)

    def test_monotonic_state_version_out_of_order_and_stale_event_rejection(self) -> None:
        operator_claims = {
            "sub": "op-1",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        start_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/simulations",
                "rawPath": "/v1/operator/simulations",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/simulations"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "body": json.dumps({"max_cycles": 3, "interval_seconds": 60, "initial_template_id": "TPL-02"}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(start_resp["statusCode"], 202)
        started = json.loads(start_resp["body"])
        run_id = started["run_id"]
        self.assertTrue(started["journey_access_code"])

        # DynamoDB META must start at state_version=1 and NOT store plaintext journey_access_code
        raw_meta = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(raw_meta["state_version"], 1)
        self.assertNotIn("journey_access_code", raw_meta)

        # Operator GET catalog/detail must NOT expose journey_access_code permanently
        get_detail = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/operator/simulations/{run_id}",
                "rawPath": f"/v1/operator/simulations/{run_id}",
                "headers": {},
                "pathParameters": {"runId": run_id},
                "requestContext": {
                    "http": {"method": "GET", "path": f"/v1/operator/simulations/{run_id}"},
                    "authorizer": {"jwt": {"claims": operator_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.api_runtime,
        )
        self.assertEqual(get_detail["statusCode"], 200)
        self.assertNotIn("journey_access_code", json.loads(get_detail["body"])["meta"])

        # Out-of-order Cycle 2 before Cycle 1 -> NOT silently dropped; returned in batchItemFailures for SQS retry!
        ooo_res = controller_handler(
            self._sqs_event(
                {"cycle_event_id": "cyc_ooo_02", "run_id": run_id, "cycle_index": 2, "stateVersion": 1},
                "sqs-ooo-2",
            ),
            FakeLambdaContext(),
            runtime=self.ctrl_runtime,
        )
        self.assertEqual(ooo_res["batchItemFailures"], [{"itemIdentifier": "sqs-ooo-2"}])
        self.assertEqual(len(self.bedrock_client.calls), 0)
        self.assertEqual(len(self.sm_client.invocations), 0)

        # Stale Cycle 1 with stateVersion=0 (< current state_version=1)? Parse rejects 0; test version 1 after advancing!
        # Execute valid Cycle 1 -> increments state_version 1 -> 2
        msg1 = json.loads(self.sqs.sent_messages[-1]["MessageBody"])
        res1 = controller_handler(self._sqs_event(msg1, "sqs-valid-1"), FakeLambdaContext(), runtime=self.ctrl_runtime)
        self.assertEqual(res1["batchItemFailures"], [])
        meta_after_1 = self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)
        self.assertEqual(meta_after_1["current_cycle"], 1)
        self.assertEqual(meta_after_1["state_version"], 2)

        # Stale stateVersion=1 event arriving after state_version=2 -> rejected cleanly
        stale_res = controller_handler(
            self._sqs_event(
                {"cycle_event_id": "cyc_stale_sv1", "run_id": run_id, "cycle_index": 2, "stateVersion": 1},
                "sqs-stale-sv1",
            ),
            FakeLambdaContext(),
            runtime=self.ctrl_runtime,
        )
        self.assertEqual(stale_res["batchItemFailures"], [])
        self.assertEqual(len(self.bedrock_client.calls), 1)

        # Duplicate Cycle 1 with new event_id -> rejected without mutating state_version
        dup_res = controller_handler(
            self._sqs_event(
                {"cycle_event_id": "cyc_dup_1", "run_id": run_id, "cycle_index": 1, "stateVersion": 2},
                "sqs-dup-1",
            ),
            FakeLambdaContext(),
            runtime=self.ctrl_runtime,
        )
        self.assertEqual(dup_res["batchItemFailures"], [])
        self.assertEqual(self.ctrl_runtime.sim_repo.get_simulation_run_meta(run_id)["state_version"], 2)

    def test_canonical_accessibility_states_never_promote_generic_route_found(self) -> None:
        s3_repo = S3FixtureRepository(bucket_name="railfrost-dev-fixtures", s3_client=self.s3)
        bundle = s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)

        # TPL-01 (FRESH + verified step-free ramp) -> STEP_FREE_VERIFIED
        tpl01 = CycleIncidentPlan.from_template_dict(bundle.incident_templates["templates"][0])
        base_ok = run_shared_cycle_simulation(
            run_id="sim_acc_01",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=tpl01,
            occurred_at_utc="2026-12-18T06:30:00Z",
        )
        pax_ok = project_passenger_safe_cycle_view(
            run_id="sim_acc_01", cycle_index=1, occurred_at="2026-12-18T06:30:00Z", plan=tpl01, baseline=base_ok
        )
        self.assertEqual(pax_ok["accessibility_state"], "STEP_FREE_VERIFIED")

        # Stale telemetry with ROUTE_FOUND -> must be STALE, never STEP_FREE_VERIFIED
        stale_plan = CycleIncidentPlan.from_template_dict(
            {**bundle.incident_templates["templates"][0], "stale_telemetry": True}
        )
        base_stale = run_shared_cycle_simulation(
            run_id="sim_acc_02",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=stale_plan,
            occurred_at_utc="2026-12-18T06:30:00Z",
        )
        pax_stale = project_passenger_safe_cycle_view(
            run_id="sim_acc_02", cycle_index=1, occurred_at="2026-12-18T06:30:00Z", plan=stale_plan, baseline=base_stale
        )
        self.assertEqual(pax_stale["accessibility_state"], "STALE")

        # Conflicting source -> CONFLICTED
        conflict_plan = CycleIncidentPlan.from_template_dict(
            {**bundle.incident_templates["templates"][0], "conflicting_source": True}
        )
        pax_conf = project_passenger_safe_cycle_view(
            run_id="sim_acc_03", cycle_index=1, occurred_at="2026-12-18T06:30:00Z", plan=conflict_plan, baseline=base_ok
        )
        self.assertEqual(pax_conf["accessibility_state"], "CONFLICTED")

        # Lift UNAVAILABLE -> UNAVAILABLE
        unavail_plan = CycleIncidentPlan.from_template_dict(
            {**bundle.incident_templates["templates"][1], "lift_pf2_status": "UNAVAILABLE"}
        )
        base_unavail = run_shared_cycle_simulation(
            run_id="sim_acc_04",
            cycle_index=1,
            dataset_bundle=bundle,
            plan=unavail_plan,
            occurred_at_utc="2026-12-18T06:30:00Z",
        )
        pax_unavail = project_passenger_safe_cycle_view(
            run_id="sim_acc_04", cycle_index=1, occurred_at="2026-12-18T06:30:00Z", plan=unavail_plan, baseline=base_unavail
        )
        self.assertEqual(pax_unavail["accessibility_state"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
