"""Integration regression tests for worker-to-passenger notification orchestration,
SQS duplicate replay idempotency, SUPPRESS non-persistence, failure recovery,
NOT_APPLICABLE engine preservation, and cross-passenger sub isolation.
"""

from __future__ import annotations

import copy
from dataclasses import replace
import json
from pathlib import Path
import sys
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
from railfrost.engines import run_coupled_engines as real_run_coupled_engines  # noqa: E402
from railfrost.events.publisher import EventBridgePublisher  # noqa: E402
from railfrost.events.worker_handler import (  # noqa: E402
    WorkerRuntime,
    _dispatch_canonical_passenger_notifications,
    build_worker_idempotency_config,
    build_worker_persistence_layer,
    lambda_handler as worker_handler,
)
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository  # noqa: E402
from railfrost.repositories.simulation_repo import SimulationRepository  # noqa: E402
from railfrost.repositories.s3_fixtures import S3FixtureRepository  # noqa: E402


def _jwt_event(
    method: str,
    path: str,
    *,
    claims: dict | None = None,
    body: dict | None = None,
) -> dict:
    req_ctx: dict = {"http": {"method": method, "path": path}}
    if claims is not None:
        req_ctx["authorizer"] = {"jwt": {"claims": claims}}
    event: dict = {
        "rawPath": path,
        "requestContext": req_ctx,
        "headers": {"content-type": "application/json"},
    }
    if body is not None:
        event["body"] = json.dumps(body)
    return event


def _passenger_claims(sub: str) -> dict:
    return {
        "sub": sub,
        "cognito:username": sub,
        "aud": "passenger-portal-client",
        "token_use": "id",
        "cognito:groups": ["passenger"],
    }


def _operator_claims(sub: str = "op-1") -> dict:
    return {
        "sub": sub,
        "cognito:username": "railfrost-command-operator",
        "aud": "operator-command-client",
        "token_use": "id",
        "cognito:groups": ["operator"],
    }


class TestWorkerPassengerNotifications(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.counter = 0

        def _seq_id(prefix: str) -> str:
            self.counter += 1
            return f"{prefix}_notif_{self.counter:03d}"

        self.repo = DynamoDBScenarioRepository(
            table_name="railfrost-dev-state", dynamodb_client=self.ddb
        )
        self.sim_repo = SimulationRepository(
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
            expected_passenger_client_id="passenger-portal-client",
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

    def _save_journey(
        self,
        *,
        passenger_sub: str,
        journey_id: str,
        service_id: str = "DEMO-SVC-101",
        board_stop_id: str = "DEMO-STN-01",
        alight_stop_id: str = "DEMO-STN-02",
    ) -> dict:
        return self.sim_repo.save_passenger_journey_selection(
            passenger_sub=passenger_sub,
            journey_id=journey_id,
            trip_instance_id=f"trip-{service_id}-01",
            service_id=service_id,
            service_date="2026-12-17",
            source_id="synthetic-timetable-v1",
            board_stop_id=board_stop_id,
            board_stop_sequence=1,
            alight_stop_id=alight_stop_id,
            alight_stop_sequence=2,
            selected_at_utc="2026-12-17T02:55:00Z",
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
            _jwt_event("POST", "/v1/scenarios", claims=_operator_claims(), body=body),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(resp["statusCode"], 202, resp)
        scn_id = json.loads(resp["body"])["scenario_id"]
        sqs_rec = self.eb.to_sqs_records()[-1]
        return scn_id, sqs_rec

    def _create_judge_scenario(self, judge_sub: str = "judge-sub-worker") -> tuple[str, dict]:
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
            "origin_node_id": "NODE-PF-1",
            "destination_node_id": "NODE-PF-2",
            "data_mode": "SIMULATED",
        }
        event = _jwt_event(
            "POST",
            "/v1/judge/scenarios",
            claims={
                "sub": judge_sub,
                "aud": "judge-workspace-client",
                "token_use": "id",
                "cognito:groups": ["judge"],
            },
            body=body,
        )
        event["headers"]["Idempotency-Key"] = "judge-worker-idempotency"
        response = command_handler(event, FakeLambdaContext(), runtime=self.cmd_runtime)
        self.assertEqual(response["statusCode"], 202, response)
        scenario_id = json.loads(response["body"])["scenario_id"]
        return scenario_id, self.eb.to_sqs_records()[-1]

    def _run_with_decision_override(self, decision: str, notification_eligible: bool, extra_result: dict | None = None):
        def _fake_engines(*args, **kwargs):
            bundle = real_run_coupled_engines(*args, **kwargs)
            bundle.alert_gate.result["decision"] = decision
            bundle.alert_gate.result["notification_eligible"] = notification_eligible
            if extra_result:
                bundle.alert_gate.result.update(extra_result)
            return bundle
        return patch("railfrost.events.worker_handler.run_coupled_engines", side_effect=_fake_engines)

    # Test 1 — affected passenger, actionable / PASSENGER_INFO decision
    def test_01_affected_passenger_actionable_notification_persisted(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-001")
        scenario_id, sqs_rec = self._create_scenario()

        with self._run_with_decision_override("PASSENGER_INFO", True):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res, {"batchItemFailures": []})

        persisted = self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")
        self.assertEqual(len(persisted), 1)
        notif = persisted[0]
        self.assertEqual(notif["passenger_sub"], "passenger-sub-a")
        self.assertEqual(notif["journey_id"], "jrn-a-001")
        self.assertEqual(notif["scenario_id"], scenario_id)
        self.assertEqual(notif["decision"], "PASSENGER_INFO")
        self.assertEqual(notif["status"], "AVAILABLE_IN_PORTAL")
        self.assertEqual(notif["delivery_channel"], "IN_APP_ONLY")
        self.assertTrue(notif["affected_legs"])

        api_resp = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_passenger_claims("passenger-sub-a")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(api_resp["statusCode"], 200)
        payload = json.loads(api_resp["body"])
        self.assertEqual(len(payload["notifications"]), 1)
        self.assertEqual(payload["notifications"][0]["notification_id"], notif["notification_id"])

    # Test 2 — affected passenger, STATUS_ONLY decision
    def test_02_affected_passenger_status_only_persisted_without_actionable_advice(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-status")
        scenario_id, sqs_rec = self._create_scenario()

        status_override = {
            "connection_notice": {"included": True, "summary": "Status only: service disruption observed; no alternative route verified."},
            "route_guidance": {"included": False, "steps": [], "note": "Route guidance withheld."},
        }
        with self._run_with_decision_override("STATUS_ONLY", True, extra_result=status_override):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res, {"batchItemFailures": []})

        persisted = self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["decision"], "STATUS_ONLY")
        self.assertEqual(persisted[0]["scenario_id"], scenario_id)
        self.assertIn("Status only", persisted[0]["message"])

        api_resp = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_passenger_claims("passenger-sub-a")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(api_resp["statusCode"], 200)
        notifs = json.loads(api_resp["body"])["notifications"]
        self.assertEqual(notifs[0]["decision"], "STATUS_ONLY")
        self.assertEqual(notifs[0]["severity"], "INFO")

    # Test 3 — SUPPRESS does not persist a notification
    def test_03_suppress_never_calls_persistence_and_creates_no_notification(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-sup")
        _, sqs_rec = self._create_scenario()

        with (
            self._run_with_decision_override("SUPPRESS", False),
            patch.object(
                SimulationRepository,
                "persist_passenger_notifications_idempotent",
                wraps=self.sim_repo.persist_passenger_notifications_idempotent,
            ) as spy_persist,
        ):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
            self.assertEqual(res, {"batchItemFailures": []})
            spy_persist.assert_not_called()

        self.assertEqual(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a"), [])
        api_resp = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_passenger_claims("passenger-sub-a")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(api_resp["statusCode"], 200)
        self.assertEqual(json.loads(api_resp["body"])["notifications"], [])

    # Test 4 — duplicate SQS replay
    def test_04_duplicate_sqs_replay_creates_only_one_notification(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-dup")
        scenario_id, sqs_rec = self._create_scenario()

        with self._run_with_decision_override("PASSENGER_INFO", True):
            res1 = worker_handler({"Records": [copy.deepcopy(sqs_rec)]}, FakeLambdaContext(), runtime=self.worker_runtime)
            res2 = worker_handler({"Records": [copy.deepcopy(sqs_rec)]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res1, {"batchItemFailures": []})
        self.assertEqual(res2, {"batchItemFailures": []})

        # Also replay the repository helper directly with identical inputs (simulating expired Powertools cache)
        first = self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")
        self.assertEqual(len(first), 1)
        dup_res = self.sim_repo.persist_passenger_notifications_idempotent(
            passenger_sub="passenger-sub-a",
            journey_id="jrn-a-dup",
            scenario_id=scenario_id,
            cycle_id=first[0]["cycle_id"],
            decision="PASSENGER_INFO",
            occurred_at="2026-12-17T03:05:04Z",
            affected_legs=first[0]["affected_legs"],
        )
        self.assertFalse(dup_res["persisted"])
        self.assertTrue(dup_res["duplicate"])
        self.assertEqual(dup_res["notification_id"], first[0]["notification_id"])
        self.assertEqual(len(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")), 1)

    # Test 5 — multiple passengers, only affected journey notified
    def test_05_multiple_passengers_only_affected_journey_notified(self) -> None:
        self._save_journey(
            passenger_sub="passenger-sub-a",
            journey_id="jrn-a-hit",
            service_id="DEMO-SVC-101",
            board_stop_id="DEMO-STN-01",
            alight_stop_id="DEMO-STN-02",
        )
        self._save_journey(
            passenger_sub="passenger-sub-b",
            journey_id="jrn-b-miss",
            service_id="UNRELATED-SVC-999",
            board_stop_id="UNRELATED-STN-88",
            alight_stop_id="UNRELATED-STN-89",
        )
        _, sqs_rec = self._create_scenario()

        with self._run_with_decision_override("PASSENGER_INFO", True):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res, {"batchItemFailures": []})

        notifs_a = self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")
        notifs_b = self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-b")
        self.assertEqual(len(notifs_a), 1)
        self.assertEqual(notifs_a[0]["passenger_sub"], "passenger-sub-a")
        self.assertEqual(notifs_b, [])

    # Test 6 — cross-passenger sub isolation
    def test_06_cross_passenger_sub_isolation_and_auth_boundaries(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-priv")
        self._save_journey(
            passenger_sub="passenger-sub-b",
            journey_id="jrn-b-priv",
            service_id="UNRELATED-SVC-999",
            board_stop_id="UNRELATED-STN-88",
            alight_stop_id="UNRELATED-STN-89",
        )
        _, sqs_rec = self._create_scenario()
        with self._run_with_decision_override("PASSENGER_INFO", True):
            worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)

        # Passenger A sees A's notification
        resp_a = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_passenger_claims("passenger-sub-a")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(resp_a["statusCode"], 200)
        self.assertEqual(len(json.loads(resp_a["body"])["notifications"]), 1)

        # Passenger B cannot see A's notifications or A's journey
        resp_b = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_passenger_claims("passenger-sub-b")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(resp_b["statusCode"], 200)
        self.assertEqual(json.loads(resp_b["body"])["notifications"], [])

        b_journeys = command_handler(
            _jwt_event("GET", "/v1/passenger/journeys", claims=_passenger_claims("passenger-sub-b")),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(b_journeys["statusCode"], 200)
        b_ids = [j["journey_id"] for j in json.loads(b_journeys["body"]).get("journeys", [])]
        self.assertNotIn("jrn-a-priv", b_ids)

        # Unauthenticated caller rejected with 401
        unauth = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=None),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertEqual(unauth["statusCode"], 401)

        # Operator identity cannot read passenger notifications
        op_resp = command_handler(
            _jwt_event("GET", "/v1/passenger/notifications", claims=_operator_claims()),
            FakeLambdaContext(),
            runtime=self.cmd_runtime,
        )
        self.assertIn(op_resp["statusCode"], (401, 403))

    # Test 7 — REVIEW_REQUIRED distinct from SUPPRESS and withholds actionable guidance
    def test_07_review_required_retained_and_withholds_actionable_notification(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-rev")
        scenario_id, sqs_rec = self._create_scenario()

        with self._run_with_decision_override("REVIEW_REQUIRED", False):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res, {"batchItemFailures": []})

        record = self.repo.get_scenario_bundle(scenario_id)
        self.assertEqual(record["summary"]["alert_gate_decision"], "REVIEW_REQUIRED")
        self.assertEqual(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a"), [])

    # Test 8 — failure and recovery (no false completion, retry succeeds without duplicates)
    def test_08_persistence_failure_triggers_batch_failure_and_retry_recovers_idempotently(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-retry")
        _, sqs_rec = self._create_scenario()

        transient_err = ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "Injected fault"}},
            "PutItem",
        )
        with (
            self._run_with_decision_override("PASSENGER_INFO", True),
            patch.object(
                SimulationRepository,
                "persist_passenger_notifications_idempotent",
                side_effect=transient_err,
            ),
        ):
            failed_res = worker_handler(
                {"Records": [copy.deepcopy(sqs_rec)]}, FakeLambdaContext(), runtime=self.worker_runtime
            )
        self.assertEqual(len(failed_res["batchItemFailures"]), 1)
        self.assertEqual(failed_res["batchItemFailures"][0]["itemIdentifier"], sqs_rec["messageId"])
        self.assertEqual(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a"), [])

        # Retry succeeds cleanly and persists exactly one notification
        with self._run_with_decision_override("PASSENGER_INFO", True):
            recovered_res = worker_handler(
                {"Records": [copy.deepcopy(sqs_rec)]}, FakeLambdaContext(), runtime=self.worker_runtime
            )
        self.assertEqual(recovered_res, {"batchItemFailures": []})
        self.assertEqual(len(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a")), 1)

    # Test 9 — NOT_APPLICABLE engine preserved and not converted to safe result
    def test_09_not_applicable_engine_preserved_in_persistence(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-a", journey_id="jrn-a-na")
        scenario_id, sqs_rec = self._create_scenario()

        def _with_not_applicable(*args, **kwargs):
            bundle = real_run_coupled_engines(*args, **kwargs)
            pf_na = replace(
                bundle.platformflow,
                status="NOT_APPLICABLE",
                explanation="Station crowd sensors not applicable for this synthetic stop.",
            )
            bundle.alert_gate.result["decision"] = "REVIEW_REQUIRED"
            bundle.alert_gate.result["notification_eligible"] = False
            return replace(bundle, platformflow=pf_na)

        with patch("railfrost.events.worker_handler.run_coupled_engines", side_effect=_with_not_applicable):
            res = worker_handler({"Records": [sqs_rec]}, FakeLambdaContext(), runtime=self.worker_runtime)
        self.assertEqual(res, {"batchItemFailures": []})

        record = self.repo.get_scenario_bundle(scenario_id)
        self.assertEqual(record["engines"]["platformflow"]["status"], "NOT_APPLICABLE")
        self.assertEqual(record["summary"]["alert_gate_decision"], "REVIEW_REQUIRED")
        self.assertEqual(self.sim_repo.list_passenger_notifications(passenger_sub="passenger-sub-a"), [])

    def test_judge_worker_suppresses_passenger_notifications_and_releases_quota(self) -> None:
        self._save_journey(passenger_sub="passenger-sub-untouched", journey_id="jrn-judge-test")
        scenario_id, sqs_record = self._create_judge_scenario()
        worker_handler(
            {"Records": [sqs_record]},
            FakeLambdaContext(),
            runtime=self.worker_runtime,
        )

        scenario_meta = self.repo.get_scenario_record(scenario_id)
        self.assertEqual(scenario_meta["state"], "COMPLETE")
        self.assertFalse(scenario_meta["judge_active"])
        quota = self.repo.get_judge_quota("judge-sub-worker", "2026-12-17")
        self.assertEqual(quota["active_executions"], 0)
        self.assertEqual(quota["scenarios_today"], 1)
        notification_items = [
            item
            for item in self.ddb.items.values()
            if item.get("entity_type", {}).get("S") == "PASSENGER_NOTIFICATION"
        ]
        self.assertEqual(notification_items, [])


if __name__ == "__main__":
    unittest.main()
