"""Integration tests for RAILFROST 3.0 dual Cognito auth triggers, single-use 128-bit operator codes & passenger isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = TESTS_DIR.parent / "src"
for p in (str(SRC_DIR), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fixtures.aws_fakes import (
    FakeCognitoIdpClient,
    FakeLambdaContext,
    InMemoryDynamoDBClient,
    InMemoryEventBridgeClient,
    InMemoryS3Client,
    InMemorySQSClient,
)
from railfrost.api.lambda_handler import CommandRuntime, lambda_handler as api_handler
from railfrost.auth.cognito_triggers import (
    create_auth_challenge_handler,
    define_auth_challenge_handler,
    post_confirmation_handler,
    verify_auth_challenge_handler,
)
from railfrost.provenance.freshness import format_utc_iso8601
from railfrost.repositories.dynamo_keys import operator_code_challenge_key
from railfrost.repositories.simulation_repo import SimulationRepository, normalize_access_code


def _http_event(
    method: str,
    path: str,
    *,
    body: dict | None = None,
    jwt_claims: dict | None = None,
    query: dict[str, str] | None = None,
) -> dict:
    event: dict = {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "rawPath": path,
        "headers": {"Content-Type": "application/json"},
        "queryStringParameters": query,
        "requestContext": {
            "http": {"method": method, "path": path},
        },
        "isBase64Encoded": False,
    }
    if body is not None:
        event["body"] = json.dumps(body)
    if jwt_claims is not None:
        event["requestContext"]["authorizer"] = {"jwt": {"claims": jwt_claims}}
    return event


class RailfrostV3AuthAndIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.sqs = InMemorySQSClient()
        self.cognito = FakeCognitoIdpClient()
        self.clock = datetime(2026, 12, 17, 6, 0, 0, tzinfo=timezone.utc)
        self.sim_repo = SimulationRepository(
            table_name="railfrost-dev-state", dynamodb_client=self.ddb
        )
        env = {
            "AWS_REGION": "ap-south-1",
            "RAILFROST_TABLE_NAME": "railfrost-dev-state",
            "RAILFROST_FIXTURES_BUCKET": "railfrost-dev-fixtures",
            "RAILFROST_EVENT_BUS_NAME": "railfrost-dev-scenarios",
            "RAILFROST_SIM_CYCLE_QUEUE_URL": "https://sqs.ap-south-1.amazonaws.com/000000000000/railfrost-dev-sim-cycle-queue",
        }
        with patch.dict(os.environ, env, clear=False):
            self.runtime = CommandRuntime.from_env(
                dynamodb_client=self.ddb,
                s3_client=self.s3,
                events_client=self.eb,
                sqs_client=self.sqs,
                now_fn=lambda: format_utc_iso8601(self.clock),
            )

    def test_post_confirmation_assigns_only_passenger_group(self) -> None:
        evt = {
            "triggerSource": "PostConfirmation_ConfirmSignUp",
            "userPoolId": "ap-south-1_PaxPool99",
            "userName": "pax-user-sub-123",
            "request": {"userAttributes": {"email_verified": "true"}},
        }
        res = post_confirmation_handler(evt, FakeLambdaContext(), cognito_client=self.cognito)
        self.assertEqual(res["userName"], "pax-user-sub-123")
        self.assertEqual(
            self.cognito.group_assignments,
            [
                {
                    "UserPoolId": "ap-south-1_PaxPool99",
                    "Username": "pax-user-sub-123",
                    "GroupName": "passenger",
                }
            ],
        )

        # Non-ConfirmSignUp triggers (e.g. ForgotPassword) must NOT modify groups
        self.cognito.group_assignments.clear()
        post_confirmation_handler(
            {
                "triggerSource": "PostConfirmation_ConfirmForgotPassword",
                "userPoolId": "ap-south-1_PaxPool99",
                "userName": "pax-user-sub-123",
            },
            FakeLambdaContext(),
            cognito_client=self.cognito,
        )
        self.assertEqual(self.cognito.group_assignments, [])

    def test_operator_128_bit_code_hash_only_single_use_expiry_and_5_attempt_lockout(self) -> None:
        now_utc = format_utc_iso8601(self.clock)
        issued = self.sim_repo.issue_operator_access_code(
            operator_username="railfrost-command-operator",
            now_utc=now_utc,
        )
        plaintext = issued["access_code"]
        self.assertGreaterEqual(len(normalize_access_code(plaintext)), 32)  # >= 128 bits

        # Verify DynamoDB stores salted SHA-256 hash ONLY — never plaintext
        raw_item = self.ddb.items[(operator_code_challenge_key("CURRENT")["PK"], operator_code_challenge_key("CURRENT")["SK"])]
        serialized_blob = json.dumps(raw_item)
        self.assertNotIn(plaintext, serialized_blob)
        self.assertNotIn(normalize_access_code(plaintext), serialized_blob)
        self.assertEqual(raw_item["hash_algorithm"]["S"], "sha256-salted-v1")

        # 1. Define + Create Auth Challenge never leak code and reject non-designated user
        with patch.dict(os.environ, {"RAILFROST_OPERATOR_USERNAME": "railfrost-command-operator"}):
            denied_def = define_auth_challenge_handler(
                {"userName": "random-attacker", "request": {"session": []}},
                FakeLambdaContext(),
            )
            self.assertTrue(denied_def["response"]["failAuthentication"])
            self.assertFalse(denied_def["response"]["issueTokens"])

            start_def = define_auth_challenge_handler(
                {"userName": "railfrost-command-operator", "request": {"session": []}},
                FakeLambdaContext(),
            )
            self.assertEqual(start_def["response"]["challengeName"], "CUSTOM_CHALLENGE")
            self.assertFalse(start_def["response"]["failAuthentication"])

            created = create_auth_challenge_handler(
                {"userName": "railfrost-command-operator", "request": {}},
                FakeLambdaContext(),
            )
            self.assertEqual(created["response"]["privateChallengeParameters"], {})
            self.assertEqual(created["response"]["publicChallengeParameters"]["entropy_bits"], "128")

            # 2. Verify happy path via AWS challengeAnswer & single-use replay rejection
            verify_ok = verify_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {"challengeAnswer": plaintext},
                },
                FakeLambdaContext(),
                sim_repo=self.sim_repo,
                now_fn=lambda: now_utc,
            )
            self.assertTrue(verify_ok["response"]["answerCorrect"])

            pass_def = define_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {
                        "session": [{"challengeName": "CUSTOM_CHALLENGE", "challengeResult": True}]
                    },
                },
                FakeLambdaContext(),
            )
            self.assertTrue(pass_def["response"]["issueTokens"])

            # Single-use replay with same valid code must fail immediately
            replay = verify_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {"challengeAnswer": plaintext},
                },
                FakeLambdaContext(),
                sim_repo=self.sim_repo,
                now_fn=lambda: now_utc,
            )
            self.assertFalse(replay["response"]["answerCorrect"])

            # 3. 5 wrong attempts permanently lock out the fresh code even before expiry
            issued2 = self.sim_repo.issue_operator_access_code(
                operator_username="railfrost-command-operator",
                now_utc=now_utc,
            )
            for _ in range(5):
                bad = verify_auth_challenge_handler(
                    {
                        "userName": "railfrost-command-operator",
                        "request": {"challengeAnswer": "0000-1111-2222-3333-4444-5555-6666-7777"},
                    },
                    FakeLambdaContext(),
                    sim_repo=self.sim_repo,
                    now_fn=lambda: now_utc,
                )
                self.assertFalse(bad["response"]["answerCorrect"])

            locked_attempt = verify_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {"challengeAnswer": issued2["access_code"]},
                },
                FakeLambdaContext(),
                sim_repo=self.sim_repo,
                now_fn=lambda: now_utc,
            )
            self.assertFalse(locked_attempt["response"]["answerCorrect"])

            # 4. 10-minute TTL expiry check (at +601s)
            issued3 = self.sim_repo.issue_operator_access_code(
                operator_username="railfrost-command-operator",
                now_utc=now_utc,
            )
            expired_time = format_utc_iso8601(self.clock + timedelta(seconds=601))
            expired_attempt = verify_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {"challengeAnswer": issued3["access_code"]},
                },
                FakeLambdaContext(),
                sim_repo=self.sim_repo,
                now_fn=lambda: expired_time,
            )
            self.assertFalse(expired_attempt["response"]["answerCorrect"])

            # 5. Immediate revocation invalidates a fresh valid code even before 10m TTL
            issued4 = self.sim_repo.issue_operator_access_code(
                operator_username="railfrost-command-operator",
                now_utc=now_utc,
            )
            self.sim_repo.revoke_operator_access_code(now_utc=now_utc)
            revoked_attempt = verify_auth_challenge_handler(
                {
                    "userName": "railfrost-command-operator",
                    "request": {"challengeAnswer": issued4["access_code"]},
                },
                FakeLambdaContext(),
                sim_repo=self.sim_repo,
                now_fn=lambda: now_utc,
            )
            self.assertFalse(revoked_attempt["response"]["answerCorrect"])

    def test_passenger_and_operator_strict_route_and_record_isolation(self) -> None:
        operator_claims = {
            "sub": "op-designated-001",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        pax_a_claims = {
            "sub": "pax-sub-alpha",
            "aud": "passenger-user-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }
        pax_b_claims = {
            "sub": "pax-sub-beta",
            "aud": "passenger-user-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }

        # Passenger CANNOT start operator simulation or read operator simulation telemetry
        denied_op = api_handler(
            _http_event(
                "POST",
                "/v1/operator/simulations",
                body={"max_cycles": 6, "interval_seconds": 60, "initial_template_id": "TPL-02"},
                jwt_claims=pax_a_claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(denied_op["statusCode"], 403)
        self.assertEqual(json.loads(denied_op["body"])["error"]["code"], "OPERATOR_GROUP_REQUIRED")

        # Operator CANNOT call passenger endpoints without passenger group
        denied_pax = api_handler(
            _http_event("GET", "/v1/passenger/journeys", jwt_claims=operator_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(denied_pax["statusCode"], 403)
        self.assertEqual(json.loads(denied_pax["body"])["error"]["code"], "PASSENGER_GROUP_REQUIRED")

        # Anonymous cannot call passenger endpoints
        anon_pax = api_handler(
            _http_event("GET", "/v1/passenger/journeys"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(anon_pax["statusCode"], 401)

        # Operator simulation lifecycle remains independent of passenger journeys.
        started = api_handler(
            _http_event(
                "POST",
                "/v1/operator/simulations",
                body={"max_cycles": 4, "interval_seconds": 60, "initial_template_id": "TPL-02"},
                jwt_claims=operator_claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(started["statusCode"], 202)
        started_body = json.loads(started["body"])
        self.assertIn("run_id", started_body)
        self.assertNotIn("journey_access_code", started_body)

        test_trip = {
            "trip_instance_id": "test-trip-instance-20261220-02",
            "service_id": "test-service-02",
            "service_date": "2026-12-20",
            "source_id": "SYNTHETIC_TEST_SCHEDULE",
            "schedule_status": "SCHEDULED",
            "stops": [
                {"stop_id": "test-stop-a", "stop_sequence": 1},
                {"stop_id": "test-stop-b", "stop_sequence": 2},
            ],
        }
        self.runtime.scheduled_trip_lookup_fn = lambda trip_id, service_date: (
            test_trip
            if trip_id == test_trip["trip_instance_id"]
            and service_date == test_trip["service_date"]
            else None
        )
        selection = api_handler(
            _http_event(
                "POST",
                "/v1/passenger/journeys/select",
                body={
                    "trip_instance_id": test_trip["trip_instance_id"],
                    "service_date": test_trip["service_date"],
                    "board_stop_id": "test-stop-a",
                    "board_stop_sequence": 1,
                    "alight_stop_id": "test-stop-b",
                    "alight_stop_sequence": 2,
                },
                jwt_claims=pax_a_claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(selection["statusCode"], 201)
        journey = json.loads(selection["body"])["journey"]
        self.assertEqual(journey["trip_instance_id"], test_trip["trip_instance_id"])
        self.assertNotIn("passenger_sub", journey)
        self.assertEqual(
            self.sim_repo.get_passenger_journey(
                passenger_sub="pax-sub-alpha", journey_id=journey["journey_id"]
            )["passenger_sub"],
            "pax-sub-alpha",
        )

        # Passenger B does not see Passenger A's saved trip.
        list_b = api_handler(
            _http_event("GET", "/v1/passenger/journeys", jwt_claims=pax_b_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(list_b["statusCode"], 200)
        list_b_body = json.loads(list_b["body"])
        self.assertEqual(list_b_body["journeys"], [])
        self.assertEqual(list_b_body["journeys"], [])

        # Direct journey lookup by Passenger B is strictly denied.
        direct_b = api_handler(
            _http_event("GET", f"/v1/passenger/journeys/{journey['journey_id']}", jwt_claims=pax_b_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(direct_b["statusCode"], 403)
        self.assertEqual(json.loads(direct_b["body"])["error"]["code"], "PASSENGER_JOURNEY_NOT_OWNED")

    def test_security_regression_client_audience_username_group_and_cross_isolation(self) -> None:
        valid_scenario_body = {
            "corridor_id": "DEMO-FOG-CORRIDOR-1",
            "origin_node_id": "NODE-PF-1",
            "destination_node_id": "NODE-PF-2",
            "disruption": {
                "disruption_type": "DENSE_WINTER_FOG",
                "severity": "HIGH",
                "seed_delay_minutes": 30,
                "origin_station_id": "DEMO-STN-01",
                "affected_service_id": "DEMO-SVC-101",
            },
        }
        valid_op_id = {
            "sub": "op-designated-001",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        valid_op_access = {
            "sub": "op-designated-001",
            "username": "railfrost-command-operator",
            "client_id": "operator-command-client",
            "token_use": "access",
            "cognito:groups": ["operator"],
        }
        legacy_srp_claims = {
            "sub": "op-designated-001",
            "cognito:username": "railfrost-command-operator",
            "aud": "OperatorUserPoolClient-legacy-srp",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        wrong_username_claims = {
            "sub": "op-wrong-002",
            "cognito:username": "unauthorized-user",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        missing_group_claims = {
            "sub": "op-designated-001",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": [],
        }
        passenger_claims = {
            "sub": "pax-user-99",
            "aud": "passenger-user-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }

        # 1. Command CUSTOM_AUTH client (ID & Access token) accepted on POST /v1/scenarios
        for op_token in (valid_op_id, valid_op_access):
            accepted = api_handler(
                _http_event("POST", "/v1/scenarios", body=valid_scenario_body, jwt_claims=op_token),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(accepted["statusCode"], 202)

        # 2. Legacy SRP client JWT rejected across scenario submission and operator routes
        for route_method, route_path, payload in (
            ("POST", "/v1/scenarios", valid_scenario_body),
            ("GET", "/v1/operator/overview", None),
            ("POST", "/v1/operator/simulations", {"max_cycles": 4, "interval_seconds": 60}),
        ):
            res_legacy = api_handler(
                _http_event(route_method, route_path, body=payload, jwt_claims=legacy_srp_claims),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(res_legacy["statusCode"], 403)
            self.assertEqual(json.loads(res_legacy["body"])["error"]["code"], "OPERATOR_CLIENT_REQUIRED")

        # 3. Wrong username & missing operator group rejected
        res_wrong_user = api_handler(
            _http_event("POST", "/v1/scenarios", body=valid_scenario_body, jwt_claims=wrong_username_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res_wrong_user["statusCode"], 403)
        self.assertEqual(json.loads(res_wrong_user["body"])["error"]["code"], "DESIGNATED_OPERATOR_REQUIRED")

        res_no_group = api_handler(
            _http_event("POST", "/v1/scenarios", body=valid_scenario_body, jwt_claims=missing_group_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res_no_group["statusCode"], 403)
        self.assertEqual(json.loads(res_no_group["body"])["error"]["code"], "OPERATOR_GROUP_REQUIRED")

        # 4. Passenger JWT rejected from scenario submission & ALL operator endpoints
        for route_method, route_path, payload in (
            ("POST", "/v1/scenarios", valid_scenario_body),
            ("GET", "/v1/operator/overview", None),
            ("GET", "/v1/operator/simulations", None),
            ("POST", "/v1/operator/simulations", {"max_cycles": 4, "interval_seconds": 60}),
        ):
            res_pax_to_op = api_handler(
                _http_event(route_method, route_path, body=payload, jwt_claims=passenger_claims),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(res_pax_to_op["statusCode"], 403)
            self.assertEqual(json.loads(res_pax_to_op["body"])["error"]["code"], "OPERATOR_GROUP_REQUIRED")

        # 5. Operator JWT rejected from ALL passenger endpoints (both group check & client isolation)
        for route_method, route_path, payload in (
            ("GET", "/v1/passenger/journeys", None),
            ("POST", "/v1/passenger/journeys/join", {"journey_access_code": "RF3-TEST"}),
        ):
            res_op_to_pax = api_handler(
                _http_event(route_method, route_path, body=payload, jwt_claims=valid_op_id),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(res_op_to_pax["statusCode"], 403)
            self.assertEqual(json.loads(res_op_to_pax["body"])["error"]["code"], "PASSENGER_GROUP_REQUIRED")

        # Even if a token falsely asserts passenger group using the operator command client -> blocked
        forged_cross_client = {
            "sub": "op-designated-001",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }
        res_forged = api_handler(
            _http_event("GET", "/v1/passenger/journeys", jwt_claims=forged_cross_client),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res_forged["statusCode"], 403)
        self.assertEqual(json.loads(res_forged["body"])["error"]["code"], "PASSENGER_CLIENT_REQUIRED")

        # 6. Fail-closed inside AWS Lambda env if operator username/client env vars are missing/blank
        with patch.dict(
            os.environ,
            {
                "AWS_LAMBDA_FUNCTION_NAME": "railfrost-demo-command",
                "AWS_REGION": "ap-south-1",
                "RAILFROST_TABLE_NAME": "railfrost-dev-state",
                "RAILFROST_FIXTURES_BUCKET": "railfrost-dev-fixtures",
                "RAILFROST_EVENT_BUS_NAME": "railfrost-dev-scenarios",
            },
            clear=False,
        ):
            os.environ.pop("RAILFROST_OPERATOR_USERNAME", None)
            os.environ.pop("RAILFROST_OPERATOR_COMMAND_CLIENT_ID", None)
            misconfigured_runtime = CommandRuntime.from_env(
                dynamodb_client=self.ddb,
                s3_client=self.s3,
                events_client=self.eb,
                sqs_client=self.sqs,
            )
            res_fail_closed = api_handler(
                _http_event("POST", "/v1/scenarios", body=valid_scenario_body, jwt_claims=valid_op_id),
                FakeLambdaContext(),
                runtime=misconfigured_runtime,
            )
            self.assertEqual(res_fail_closed["statusCode"], 403)
            self.assertEqual(
                json.loads(res_fail_closed["body"])["error"]["code"], "OPERATOR_AUTH_MISCONFIGURED"
            )

        # 7. Public read-only GET routes stay accessible without Authorization for V2 fixtures
        corridor_get = api_handler(
            _http_event("GET", "/v1/corridors/DEMO-FOG-CORRIDOR-1"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(corridor_get["statusCode"], 200)

    def test_public_and_passenger_endpoints_never_disclose_internal_simulation_config(self) -> None:
        from railfrost.domain.constants import SIMULATION_DATASET_VERSION, SimulationRunState
        from railfrost.schemas.simulation import CycleIncidentPlan
        from railfrost.simulation.corridor_sim import (
            compare_baseline_vs_candidate,
            project_passenger_safe_cycle_view,
            run_shared_cycle_simulation,
        )

        operator_claims = {
            "sub": "op-designated-001",
            "cognito:username": "railfrost-command-operator",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
        }
        pax_a_claims = {
            "sub": "pax-privacy-alpha",
            "aud": "passenger-user-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }
        pax_b_claims = {
            "sub": "pax-privacy-beta",
            "aud": "passenger-user-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }

        # 1. Start two simulation runs and persist full internal Cycle 1 simulation state into Run 1
        started_1 = json.loads(
            api_handler(
                _http_event(
                    "POST",
                    "/v1/operator/simulations",
                    body={"max_cycles": 6, "interval_seconds": 60, "initial_template_id": "TPL-02"},
                    jwt_claims=operator_claims,
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )["body"]
        )
        run_1 = started_1["run_id"]

        bundle_v2 = self.runtime.s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)
        tpl = bundle_v2.incident_templates["templates"][1]
        plan = CycleIncidentPlan.from_template_dict(tpl, director_source="TEMPLATE_SEED")
        baseline = run_shared_cycle_simulation(
            run_id=run_1,
            cycle_index=1,
            dataset_bundle=bundle_v2,
            plan=plan,
            occurred_at_utc="2026-12-17T06:00:00Z",
        )
        pax_view = project_passenger_safe_cycle_view(
            run_id=run_1,
            cycle_index=1,
            occurred_at="2026-12-17T06:00:00Z",
            plan=plan,
            baseline=baseline,
        )
        comparison = compare_baseline_vs_candidate(baseline, baseline)
        self.sim_repo.atomic_persist_cycle_results(
            run_id=run_1,
            cycle_index=1,
            started_at="2026-12-17T06:00:00Z",
            occurred_at="2026-12-17T06:00:00Z",
            plan=plan.to_dict(),
            baseline=baseline,
            sagemaker_forecast={"status": "OK", "model_version": "rf-delay-gbdt-v3.0.1", "predictions": []},
            candidate_comparison=comparison,
            bedrock_analysis={"director_source": "DETERMINISTIC_FALLBACK"},
            passenger_projection=pax_view,
            covered_template_ids=["TPL-02"],
            finished_run=False,
            final_state=SimulationRunState.RUNNING,
            playbook_entry=None,
        )
        # Halt active lock so a second isolated run can exist
        self.sim_repo.request_stop_simulation(run_id=run_1, now_utc="2026-12-17T06:01:00Z")

        started_2 = json.loads(
            api_handler(
                _http_event(
                    "POST",
                    "/v1/operator/simulations",
                    body={"max_cycles": 8, "interval_seconds": 60, "initial_template_id": "TPL-01"},
                    jwt_claims=operator_claims,
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )["body"]
        )
        run_2 = started_2["run_id"]

        # The legacy access-code join flow is retired. Operator runs are not passenger journeys.
        retired_join_resp = api_handler(
            _http_event(
                "POST",
                "/v1/passenger/journeys/join",
                body={},
                jwt_claims=pax_a_claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(retired_join_resp["statusCode"], 404)
        self.assertEqual(
            json.loads(retired_join_resp["body"])["error"]["code"],
            "ROUTE_NOT_FOUND",
        )

        list_a_resp = api_handler(
            _http_event("GET", "/v1/passenger/journeys", jwt_claims=pax_a_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        get_a_resp = api_handler(
            _http_event("GET", f"/v1/passenger/journeys/{run_1}", jwt_claims=pax_a_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(list_a_resp["statusCode"], 200)
        self.assertEqual(json.loads(list_a_resp["body"])["journeys"], [])
        self.assertEqual(get_a_resp["statusCode"], 403)
        self.assertEqual(json.loads(get_a_resp["body"])["error"]["code"], "PASSENGER_JOURNEY_NOT_OWNED")

        # Passenger responses must not expose internal simulation configuration or AI/ML details.
        for body_text in (retired_join_resp["body"], list_a_resp["body"], get_a_resp["body"]):
            for needle in (
                "published_runs", "max_cycles", "current_cycle", "cycle_index",
                "interval_seconds", "DEMO-CORRIDOR-V2", "SageMaker", "Bedrock",
                "rf-delay-gbdt", "journey_code_hash",
            ):
                self.assertNotIn(needle, body_text)



        # 2. Public GET routes MUST NOT serve internal V3 demo-corridor-v2 config anonymously
        for pub_path in ("/v1/corridors/DEMO-CORRIDOR-V2", "/v1/stations/DEMO-STN-03/zones"):
            anon_v2 = api_handler(
                _http_event("GET", pub_path, query={"dataset_version": SIMULATION_DATASET_VERSION}),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(anon_v2["statusCode"], 401)
            op_v2 = api_handler(
                _http_event(
                    "GET",
                    pub_path,
                    query={"dataset_version": SIMULATION_DATASET_VERSION},
                    jwt_claims=operator_claims,
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(op_v2["statusCode"], 200)

        # 3. Verify operator CUSTOM_AUTH access code never stores plaintext or '0000' in DynamoDB
        now_utc = format_utc_iso8601(self.clock)
        issued = self.sim_repo.issue_operator_access_code(
            operator_username="railfrost-command-operator",
            now_utc=now_utc,
        )
        self.assertEqual(len(normalize_access_code(issued["access_code"])), 32)
        raw_ddb_dump = json.dumps(list(self.ddb.items.values()))
        self.assertNotIn(issued["access_code"], raw_ddb_dump)
        self.assertNotIn(normalize_access_code(issued["access_code"]), raw_ddb_dump)
        ok_0000, _ = self.sim_repo.verify_and_consume_operator_code(
            candidate_code="0000",
            operator_username="railfrost-command-operator",
            now_utc=now_utc,
        )
        self.assertFalse(ok_0000)


if __name__ == "__main__":
    unittest.main()
