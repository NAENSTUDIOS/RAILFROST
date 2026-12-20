"""AWS Command & HTTP API handler tests (routing, Cognito JWT, PII safety, EventBridge)."""

from __future__ import annotations

import io
import json
import logging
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
    InMemorySQSClient,
)
from railfrost.api.lambda_handler import (  # noqa: E402
    CommandRuntime,
    lambda_handler,
    logger as command_logger,
)
from railfrost.domain.constants import (  # noqa: E402
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    PipelineStage,
    ScenarioLifecycleState,
)
from railfrost.events.publisher import EventBridgePublisher  # noqa: E402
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


def _valid_post_body(**overrides) -> dict:
    payload = {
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
        "data_mode": "SIMULATED",
        "dataset_version": DATASET_VERSION,
        "engine_bundle_version": ENGINE_BUNDLE_VERSION,
    }
    payload.update(overrides)
    return payload


def _http_event(
    method: str,
    path: str,
    *,
    body: dict | str | None = None,
    headers: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    jwt_claims: dict | None = None,
) -> dict:
    req_ctx: dict = {"http": {"method": method, "path": path}}
    if jwt_claims is not None:
        req_ctx["authorizer"] = {"jwt": {"claims": jwt_claims}}
    raw_body = body if isinstance(body, str) else (json.dumps(body) if body is not None else None)
    return {
        "rawPath": path,
        "headers": headers if headers is not None else {"Content-Type": "application/json"},
        "queryStringParameters": query,
        "requestContext": req_ctx,
        "body": raw_body,
        "isBase64Encoded": False,
    }


def _default_user_claims() -> dict:
    return {
        "sub": "op-sub-1",
        "cognito:username": "railfrost-command-operator",
        "aud": "operator-command-client",
        "token_use": "id",
        "cognito:groups": ["operator"],
    }


class TestCommandApiLambda(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.sqs = InMemorySQSClient(visible=2, not_visible=0)
        self.counter = 0

        def _seq_id(prefix: str) -> str:
            self.counter += 1
            return f"{prefix}_test_{self.counter:03d}"

        self.runtime = CommandRuntime(
            table_name="railfrost-dev-state",
            fixtures_bucket="railfrost-dev-fixtures",
            event_bus_name="railfrost-dev-scenarios",
            region_name="ap-south-1",
            repo=DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=self.ddb
            ),
            s3_repo=S3FixtureRepository(
                bucket_name="railfrost-dev-fixtures", s3_client=self.s3
            ),
            publisher=EventBridgePublisher(
                event_bus_name="railfrost-dev-scenarios", events_client=self.eb
            ),
            sqs_client=self.sqs,
            dlq_url="https://sqs.ap-south-1.amazonaws.com/000000000000/railfrost-dev-dlq",
            now_fn=lambda: "2026-12-17T03:05:00Z",
            id_factory=_seq_id,
        )

    def test_scenario_submission_enforces_designated_operator_client_while_public_gets_succeed(
        self,
    ) -> None:
        # Anonymous POST /v1/scenarios -> 401 UNAUTHORIZED, zero side effects
        anon_res = lambda_handler(
            _http_event("POST", "/v1/scenarios", body=_valid_post_body()),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(anon_res["statusCode"], 401)
        self.assertEqual(json.loads(anon_res["body"])["error"]["code"], "UNAUTHORIZED")
        self.assertEqual(len(self.ddb.items), 0)
        self.assertEqual(len(self.eb.published_entries), 0)

        # Missing or malformed sub claim -> 401 UNAUTHORIZED
        for bad_sub in ({}, {"sub": ""}, {"sub": 12345}, {"cognito:groups": ["operator"]}):
            bad_sub_res = lambda_handler(
                _http_event(
                    "POST",
                    "/v1/scenarios",
                    body=_valid_post_body(),
                    jwt_claims=bad_sub,
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(bad_sub_res["statusCode"], 401)

        # Provisioned non-operator Cognito user -> POST /v1/scenarios REJECTED (403 OPERATOR_GROUP_REQUIRED)
        non_op_res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims={
                    "sub": "provisioned-user-1",
                    "cognito:username": "provisioned-user-1",
                    "aud": "operator-command-client",
                    "token_use": "id",
                    "cognito:groups": [],
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(non_op_res["statusCode"], 403)
        self.assertEqual(
            json.loads(non_op_res["body"])["error"]["code"], "OPERATOR_GROUP_REQUIRED"
        )
        self.assertEqual(len(self.ddb.items), 0)
        self.assertEqual(len(self.eb.published_entries), 0)

        # Legacy SRP client (OperatorUserPoolClient) rejected even with designated operator + operator group
        legacy_srp_res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims={
                    "sub": "op-sub-1",
                    "cognito:username": "railfrost-command-operator",
                    "aud": "legacy-srp-client-id",
                    "token_use": "id",
                    "cognito:groups": ["operator"],
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(legacy_srp_res["statusCode"], 403)
        self.assertEqual(
            json.loads(legacy_srp_res["body"])["error"]["code"], "OPERATOR_CLIENT_REQUIRED"
        )

        # Wrong username rejected even with OperatorCommandClient + operator group
        wrong_user_res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims={
                    "sub": "op-sub-other",
                    "cognito:username": "other-operator",
                    "aud": "operator-command-client",
                    "token_use": "id",
                    "cognito:groups": ["operator"],
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(wrong_user_res["statusCode"], 403)
        self.assertEqual(
            json.loads(wrong_user_res["body"])["error"]["code"], "DESIGNATED_OPERATOR_REQUIRED"
        )

        # Malformed or missing client/username claims fail closed (403)
        for bad_claims in (
            {
                "sub": "op-sub-1",
                "cognito:username": "railfrost-command-operator",
                "cognito:groups": ["operator"],
            },
            {
                "sub": "op-sub-1",
                "aud": "operator-command-client",
                "cognito:groups": ["operator"],
            },
            {
                "sub": "op-sub-1",
                "cognito:username": ["railfrost-command-operator"],
                "aud": "operator-command-client",
                "cognito:groups": ["operator"],
            },
            {
                "sub": "op-sub-1",
                "cognito:username": "railfrost-command-operator",
                "aud": [],
                "cognito:groups": ["operator"],
            },
            {
                "sub": "op-sub-1",
                "cognito:username": "railfrost-command-operator",
                "aud": "operator-command-client",
                "cognito:groups": {"operator": True},
            },
        ):
            malformed_res = lambda_handler(
                _http_event(
                    "POST",
                    "/v1/scenarios",
                    body=_valid_post_body(),
                    jwt_claims=bad_claims,
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(malformed_res["statusCode"], 403)

        # Designated operator with OperatorCommandClient + 'operator' group -> 202 Accepted
        ok_res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(ok_res["statusCode"], 202)
        scn_id = json.loads(ok_res["body"])["scenario_id"]

        # Public GET /v1/scenarios/{scenarioId} remains accessible anonymously
        public_get_scn = lambda_handler(
            _http_event("GET", f"/v1/scenarios/{scn_id}"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(public_get_scn["statusCode"], 200)
        self.assertEqual(json.loads(public_get_scn["body"])["scenario_id"], scn_id)

        # Same non-operator user remains forbidden (403) on operator routes
        op_ack_denied = lambda_handler(
            _http_event(
                "POST",
                f"/v1/operator/scenarios/{scn_id}/acknowledge",
                body={"action": "ACKNOWLEDGE", "note": "Should be denied"},
                jwt_claims={
                    "sub": "provisioned-user-1",
                    "cognito:username": "provisioned-user-1",
                    "aud": "operator-command-client",
                    "cognito:groups": [],
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(op_ack_denied["statusCode"], 403)

    def test_valid_scenario_submission_accepts_persists_publishes_and_preserves_provenance(self) -> None:
        res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res["statusCode"], 202)
        payload = json.loads(res["body"])
        self.assertEqual(payload["state"], ScenarioLifecycleState.ACCEPTED.value)
        self.assertTrue(PROVENANCE_KEYS.issubset(payload.keys()))
        self.assertEqual(len(self.eb.published_entries), 1)
        eb_detail = json.loads(self.eb.published_entries[0]["Detail"])
        self.assertEqual(eb_detail["scenario_id"], payload["scenario_id"])
        self.assertEqual(eb_detail["input_hash"], payload["input_hash"])
        stages = [item["stage"] for item in payload["pipeline_telemetry"]]
        self.assertEqual(
            stages,
            [
                PipelineStage.COMMAND_ACCEPTED.value,
                PipelineStage.EVENTBRIDGE_PUBLISH_ACCEPTED.value,
            ],
        )

    def test_judge_scenarios_are_authenticated_owner_scoped_and_quota_limited(self) -> None:
        body = _valid_post_body()
        headers = {"Content-Type": "application/json", "Idempotency-Key": "judge-idem-001"}
        anonymous = lambda_handler(
            _http_event("POST", "/v1/judge/scenarios", body=body, headers=headers),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(anonymous["statusCode"], 401)
        self.assertEqual(self.ddb.items, {})
        self.assertEqual(self.eb.published_entries, [])

        wrong_client = lambda_handler(
            _http_event(
                "POST",
                "/v1/judge/scenarios",
                body=body,
                headers=headers,
                jwt_claims={
                    "sub": "judge-sub-a",
                    "aud": "operator-command-client",
                    "token_use": "id",
                    "cognito:groups": ["judge"],
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(wrong_client["statusCode"], 403)

        claims_a = {
            "sub": "judge-sub-a",
            "aud": "judge-workspace-client",
            "token_use": "id",
            "cognito:groups": ["judge"],
        }
        created = lambda_handler(
            _http_event(
                "POST",
                "/v1/judge/scenarios",
                body=body,
                headers=headers,
                jwt_claims=claims_a,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(created["statusCode"], 202)
        scenario_id = json.loads(created["body"])["scenario_id"]
        meta = self.runtime.repo.get_scenario_record(scenario_id)
        self.assertEqual(meta["owner_role"], "JUDGE")
        self.assertEqual(meta["owner_sub"], "judge-sub-a")
        self.assertEqual(meta["data_mode"], "SIMULATED")
        self.assertTrue(meta["judge_active"])

        private_list = lambda_handler(
            _http_event("GET", "/v1/judge/scenarios", jwt_claims=claims_a),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(private_list["statusCode"], 200)
        self.assertEqual(
            json.loads(private_list["body"])["scenarios"][0]["scenario_id"],
            scenario_id,
        )
        claims_b = {**claims_a, "sub": "judge-sub-b"}
        stolen = lambda_handler(
            _http_event(
                "GET",
                f"/v1/judge/scenarios/{scenario_id}/results",
                jwt_claims=claims_b,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(stolen["statusCode"], 404)

        public_route = lambda_handler(
            _http_event("GET", f"/v1/scenarios/{scenario_id}"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(public_route["statusCode"], 404)
        operator_cross_role = lambda_handler(
            _http_event(
                "POST",
                f"/v1/operator/scenarios/{scenario_id}/acknowledge",
                body={"action": "ACKNOWLEDGE", "note": "Cross-role check"},
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(operator_cross_role["statusCode"], 404)

        self.runtime.max_judge_scenarios_per_day = 1
        quota_blocked = lambda_handler(
            _http_event(
                "POST",
                "/v1/judge/scenarios",
                body=body,
                headers={"Content-Type": "application/json", "Idempotency-Key": "judge-idem-002"},
                jwt_claims=claims_a,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(quota_blocked["statusCode"], 429)

    def test_judge_rejects_live_data_overrides_and_uses_idempotency(self) -> None:
        claims = {
            "sub": "judge-sub-c",
            "aud": "judge-workspace-client",
            "token_use": "id",
            "cognito:groups": ["judge"],
        }
        invalid = lambda_handler(
            _http_event(
                "POST",
                "/v1/judge/scenarios",
                body=_valid_post_body(data_mode="DEMO_DATA"),
                headers={"Content-Type": "application/json", "Idempotency-Key": "judge-invalid-1"},
                jwt_claims=claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(invalid["statusCode"], 400)
        self.assertEqual(self.ddb.items, {})

        body = _valid_post_body()
        headers = {"Content-Type": "application/json", "Idempotency-Key": "judge-replay-1"}
        first = lambda_handler(
            _http_event("POST", "/v1/judge/scenarios", body=body, headers=headers, jwt_claims=claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        replay = lambda_handler(
            _http_event("POST", "/v1/judge/scenarios", body=body, headers=headers, jwt_claims=claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(first["statusCode"], 202)
        self.assertEqual(replay["statusCode"], 202)
        self.assertTrue(json.loads(replay["body"])["idempotent_replay"])
        self.assertEqual(len(self.eb.published_entries), 1)

    def test_judge_identity_cannot_use_operator_or_passenger_routes(self) -> None:
        judge_claims = {
            "sub": "judge-cross-role-sub",
            "aud": "judge-workspace-client",
            "token_use": "id",
            "cognito:groups": ["judge"],
        }
        operator_submit = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=judge_claims,
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(operator_submit["statusCode"], 403)
        operator_overview = lambda_handler(
            _http_event("GET", "/v1/operator/overview", jwt_claims=judge_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(operator_overview["statusCode"], 403)
        passenger_data = lambda_handler(
            _http_event("GET", "/v1/passenger/notifications", jwt_claims=judge_claims),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(passenger_data["statusCode"], 403)
        self.assertEqual(self.eb.published_entries, [])
        self.assertEqual(self.ddb.items, {})

    def test_invalid_json_media_type_and_payload_bounds(self) -> None:
        bad_json = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body="{not-json",
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(bad_json["statusCode"], 400)
        self.assertEqual(json.loads(bad_json["body"])["error"]["code"], "INVALID_JSON")

        bad_ct = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                headers={"Content-Type": "text/plain"},
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(bad_ct["statusCode"], 415)

        too_big = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=json.dumps({"padding": "a" * 70000}),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(too_big["statusCode"], 413)

    def test_invalid_schema_and_unsupported_dataset_version(self) -> None:
        missing_disruption = _valid_post_body()
        missing_disruption.pop("disruption")
        res1 = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=missing_disruption,
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res1["statusCode"], 400)

        bad_ds = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(dataset_version="other-v9"),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(bad_ds["statusCode"], 400)
        self.assertEqual(json.loads(bad_ds["body"])["error"]["code"], "UNSUPPORTED_DATASET_VERSION")

    def test_pii_rejection_and_no_pii_or_token_leakage_into_logs(self) -> None:
        log_buf = io.StringIO()
        handler = logging.StreamHandler(log_buf)
        command_logger.addHandler(handler)
        try:
            pii_body = _valid_post_body(pnr="9988776655", phone_number="+919876543210")
            res = lambda_handler(
                _http_event(
                    "POST",
                    "/v1/scenarios",
                    body=pii_body,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer TOP_SECRET_JWT_TOKEN_XYZ",
                    },
                    jwt_claims=_default_user_claims(),
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(res["statusCode"], 400)
            self.assertEqual(json.loads(res["body"])["error"]["code"], "FORBIDDEN_PII_FIELD")

            # Also verify operator log does not emit JWT token
            op_res = lambda_handler(
                _http_event(
                    "GET",
                    "/v1/operator/overview",
                    headers={"Authorization": "Bearer SECRET_OPERATOR_TOKEN_999"},
                    jwt_claims=_default_user_claims(),
                ),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
            self.assertEqual(op_res["statusCode"], 200)
        finally:
            command_logger.removeHandler(handler)

        logs_text = log_buf.getvalue()
        self.assertNotIn("9988776655", logs_text)
        self.assertNotIn("+919876543210", logs_text)
        self.assertNotIn("TOP_SECRET_JWT_TOKEN_XYZ", logs_text)
        self.assertNotIn("SECRET_OPERATOR_TOKEN_999", logs_text)
        self.assertNotIn("user-123", logs_text)

    def test_eventbridge_partial_failure_transitions_meta_failed_and_never_returns_202(self) -> None:
        self.eb.next_response_override = {
            "FailedEntryCount": 1,
            "Entries": [{"ErrorCode": "ThrottlingException", "ErrorMessage": "Slow down"}],
        }
        res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res["statusCode"], 502)
        self.assertEqual(json.loads(res["body"])["error"]["code"], "EVENTBRIDGE_ENTRY_REJECTED")
        meta = self.runtime.repo.get_scenario_record("scn_test_001")
        self.assertEqual(meta["state"], ScenarioLifecycleState.FAILED.value)
        stages = [s["stage"] for s in meta["pipeline_telemetry"]]
        self.assertIn(PipelineStage.EVENTBRIDGE_PUBLISH_FAILED.value, stages)
        self.assertIn(PipelineStage.SCENARIO_FAILED.value, stages)

    def test_dynamodb_initial_failure_prevents_eventbridge_publish(self) -> None:
        self.ddb.fail_on_operation["put_meta"] = ClientError(
            {"Error": {"Code": "InternalServerError", "Message": "DDB unavailable"}},
            "PutItem",
        )
        res = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res["statusCode"], 503)
        self.assertEqual(len(self.eb.published_entries), 0)

    def test_client_idempotency_key_replay_and_conflict(self) -> None:
        body = _valid_post_body()
        res1 = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=body,
                headers={"Content-Type": "application/json", "Idempotency-Key": "client_req_01"},
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res1["statusCode"], 202)
        id1 = json.loads(res1["body"])["scenario_id"]
        self.assertEqual(len(self.eb.published_entries), 1)

        # Replay exact same inputs + same Idempotency-Key -> same scenario_id, zero extra publish
        res2 = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=body,
                headers={"Content-Type": "application/json", "Idempotency-Key": "client_req_01"},
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res2["statusCode"], 202)
        p2 = json.loads(res2["body"])
        self.assertEqual(p2["scenario_id"], id1)
        self.assertTrue(p2["idempotent_replay"])
        self.assertEqual(len(self.eb.published_entries), 1)

        # Different payload + same Idempotency-Key -> HTTP 409 Conflict
        changed = _valid_post_body()
        changed["disruption"]["seed_delay_minutes"] = 12.0
        res3 = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=changed,
                headers={"Content-Type": "application/json", "Idempotency-Key": "client_req_01"},
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(res3["statusCode"], 409)
        self.assertEqual(json.loads(res3["body"])["error"]["code"], "IDEMPOTENCY_KEY_CONFLICT")

    def test_corridor_and_station_zone_reads_use_s3_and_preserve_unknown(self) -> None:
        corridor_res = lambda_handler(
            _http_event("GET", "/v1/corridors/DEMO-FOG-CORRIDOR-1"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(corridor_res["statusCode"], 200)
        corridor_data = json.loads(corridor_res["body"])
        self.assertEqual(corridor_data["corridor_id"], "DEMO-FOG-CORRIDOR-1")
        self.assertTrue(PROVENANCE_KEYS.issubset(corridor_data.keys()))

        zones_res = lambda_handler(
            _http_event("GET", "/v1/stations/DEMO-STN-03/zones"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(zones_res["statusCode"], 200)
        zones_data = json.loads(zones_res["body"])
        annex = next(z for z in zones_data["zones"] if z["zone_id"] == "ZONE-WAITING-ANNEX")
        self.assertEqual(annex["configured_capacity"], "UNKNOWN")

    def test_operator_auth_groups_dlq_overview_and_controlled_replay(self) -> None:
        # Unauthenticated -> 401
        no_auth = lambda_handler(
            _http_event("GET", "/v1/operator/overview"),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(no_auth["statusCode"], 401)

        # Authenticated without 'operator' group -> 403
        wrong_group = lambda_handler(
            _http_event(
                "GET",
                "/v1/operator/overview",
                jwt_claims={"sub": "guest-1", "cognito:groups": "[viewer]"},
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(wrong_group["statusCode"], 403)

        # Create scenario first (designated Cognito operator with OperatorCommandClient)
        created = lambda_handler(
            _http_event(
                "POST",
                "/v1/scenarios",
                body=_valid_post_body(),
                jwt_claims=_default_user_claims(),
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        created_body = json.loads(created["body"])
        scn_id = created_body["scenario_id"]
        orig_evt_id = created_body["event_id"]

        # Operator overview shows scenario & real DLQ status (handles bracketed group format too)
        overview = lambda_handler(
            _http_event(
                "GET",
                "/v1/operator/overview",
                jwt_claims={
                    **_default_user_claims(),
                    "cognito:groups": "[operator]",
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(overview["statusCode"], 200)
        ov_body = json.loads(overview["body"])
        self.assertEqual(ov_body["count"], 1)
        self.assertEqual(ov_body["dlq_status"]["approximate_messages"], 2)

        # Controlled duplicate replay preserves exact original event_id
        replay_res = lambda_handler(
            _http_event(
                "POST",
                f"/v1/operator/scenarios/{scn_id}/acknowledge",
                body={"action": "REPLAY_DUPLICATE_EVENT", "note": "Verify idempotent SQS handling"},
                jwt_claims={
                    **_default_user_claims(),
                    "cognito:groups": "operator",
                },
            ),
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(replay_res["statusCode"], 200)
        replay_body = json.loads(replay_res["body"])
        self.assertEqual(replay_body["replayed_event_id"], orig_evt_id)
        self.assertEqual(len(self.eb.published_entries), 2)
        self.assertEqual(
            json.loads(self.eb.published_entries[1]["Detail"])["event_id"], orig_evt_id
        )

    def test_unexpected_internal_exception_hides_stack_trace(self) -> None:
        with patch.object(
            self.runtime.repo,
            "get_scenario_bundle",
            side_effect=RuntimeError("SECRET_DB_CONNECTION_STRING_XYZ"),
        ):
            res = lambda_handler(
                _http_event("GET", "/v1/scenarios/scn_boom_01"),
                FakeLambdaContext(),
                runtime=self.runtime,
            )
        self.assertEqual(res["statusCode"], 500)
        self.assertNotIn("SECRET_DB_CONNECTION_STRING_XYZ", res["body"])
        self.assertEqual(json.loads(res["body"])["error"]["code"], "INTERNAL_ERROR")

    def test_post_scenarios_synthetic_disruption_generator_publishes_and_replays_idempotently(self) -> None:
        published = []
        orig_publish = self.runtime.publisher.publish_scenario_requested
        def _spy_publish(evt):
            published.append(evt)
            return orig_publish(evt)
        self.runtime.publisher.publish_scenario_requested = _spy_publish

        payload = {
            "corridor_id": "DEMO-FOG-CORRIDOR-1",
            "dataset_version": "demo-corridor-v1",
            "synthetic_disruption_request": {
                "scenario_seed": "winter-fog-01",
                "service_date": "2026-12-20",
                "disruption_types": ["FOG", "SIGNAL_FAULT"],
                "severity": "CASCADING",
            },
        }
        headers = {"content-type": "application/json", "idempotency-key": "idem-synth-gen-001"}
        event = {
            "version": "2.0",
            "routeKey": "POST /v1/scenarios",
            "rawPath": "/v1/scenarios",
            "headers": headers,
            "body": json.dumps(payload),
            "requestContext": {
                "http": {"method": "POST", "path": "/v1/scenarios"},
                "authorizer": {"jwt": {"claims": {"sub": "op-1", "cognito:groups": ["operator"], "cognito:username": self.runtime.expected_operator_username, "username": self.runtime.expected_operator_username, "client_id": self.runtime.expected_operator_client_id, "aud": self.runtime.expected_operator_client_id, "token_use": "access"}}},
            },
            "isBase64Encoded": False,
        }
        resp1 = lambda_handler(event, FakeLambdaContext(), runtime=self.runtime)
        self.assertEqual(resp1["statusCode"], 202)
        body1 = json.loads(resp1["body"])
        self.assertEqual(body1["provenance"]["data_mode"], "SIMULATED")
        self.assertEqual(len(published), 1)

        resp2 = lambda_handler(event, FakeLambdaContext(), runtime=self.runtime)
        self.assertEqual(resp2["statusCode"], 202)
        body2 = json.loads(resp2["body"])
        self.assertTrue(body2.get("idempotent_replay"))
        self.assertEqual(body2["scenario_id"], body1["scenario_id"])
        self.assertEqual(len(published), 1)

    def test_post_scenarios_synthetic_disruption_rejects_invalid_input(self) -> None:
        published = []
        orig_publish = self.runtime.publisher.publish_scenario_requested
        def _spy_publish(evt):
            published.append(evt)
            return orig_publish(evt)
        self.runtime.publisher.publish_scenario_requested = _spy_publish

        payload = {
            "corridor_id": "DEMO-FOG-CORRIDOR-1",
            "dataset_version": "demo-corridor-v1",
            "synthetic_disruption_request": {
                "scenario_seed": "",
                "service_date": "2026-12-20",
                "disruption_types": ["FOG"],
                "severity": "INVALID_SEV",
            },
        }
        event = {
            "version": "2.0",
            "routeKey": "POST /v1/scenarios",
            "rawPath": "/v1/scenarios",
            "headers": {"content-type": "application/json"},
            "body": json.dumps(payload),
            "requestContext": {
                "http": {"method": "POST", "path": "/v1/scenarios"},
                "authorizer": {"jwt": {"claims": {"sub": "op-1", "cognito:groups": ["operator"], "cognito:username": self.runtime.expected_operator_username, "username": self.runtime.expected_operator_username, "client_id": self.runtime.expected_operator_client_id, "aud": self.runtime.expected_operator_client_id, "token_use": "access"}}},
            },
            "isBase64Encoded": False,
        }
        resp = lambda_handler(event, FakeLambdaContext(), runtime=self.runtime)
        self.assertEqual(resp["statusCode"], 400)
        self.assertEqual(len(published), 0)

    def test_post_scenarios_synthetic_disruption_handles_eventbridge_failure(self) -> None:
        from railfrost.api.lambda_handler import EventPublishError

        def _fail_publish(_evt):
            raise EventPublishError("EVENTBRIDGE_PARTIAL_FAILURE", "Simulated EventBridge put_events failure")

        self.runtime.publisher.publish_scenario_requested = _fail_publish
        payload = {
            "corridor_id": "DEMO-FOG-CORRIDOR-1",
            "dataset_version": "demo-corridor-v1",
            "synthetic_disruption_request": {
                "scenario_seed": "eb-fail-seed-01",
                "service_date": "2026-12-20",
                "disruption_types": ["FOG"],
                "severity": "MODERATE",
            },
        }
        event = {
            "version": "2.0",
            "routeKey": "POST /v1/scenarios",
            "rawPath": "/v1/scenarios",
            "headers": {"content-type": "application/json"},
            "body": json.dumps(payload),
            "requestContext": {
                "http": {"method": "POST", "path": "/v1/scenarios"},
                "authorizer": {"jwt": {"claims": {"sub": "op-1", "cognito:groups": ["operator"], "cognito:username": self.runtime.expected_operator_username, "username": self.runtime.expected_operator_username, "client_id": self.runtime.expected_operator_client_id, "aud": self.runtime.expected_operator_client_id, "token_use": "access"}}},
            },
            "isBase64Encoded": False,
        }
        resp = lambda_handler(event, FakeLambdaContext(), runtime=self.runtime)
        self.assertGreaterEqual(resp["statusCode"], 500)


if __name__ == "__main__":
    unittest.main()
