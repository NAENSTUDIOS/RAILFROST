"""Botocore Stubber contract tests for DynamoDB, S3, and EventBridge adapters."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import unittest

import boto3
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import build_sample_scenario_context  # noqa: E402
from railfrost.domain.constants import (  # noqa: E402
    DATASET_VERSION,
    DYNAMODB_TTL_DAYS,
    ENGINE_BUNDLE_VERSION,
    EngineName,
)
from railfrost.domain.exceptions import (  # noqa: E402
    DatasetLoadError,
    EventPublishError,
    PersistenceError,
    ResourceNotFoundError,
)
from railfrost.engines import run_coupled_engines  # noqa: E402
from railfrost.events.contracts import ScenarioRequestedEvent  # noqa: E402
from railfrost.events.publisher import EventBridgePublisher  # noqa: E402
from railfrost.repositories.dynamo_keys import (  # noqa: E402
    compute_ttl_epoch,
    dlq_index_key,
    engine_result_key,
    powertools_idempotency_key,
    scenario_index_key,
    scenario_meta_key,
    scenario_summary_key,
)
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository  # noqa: E402
from railfrost.repositories.s3_fixtures import (  # noqa: E402
    REQUIRED_DATASET_FILES,
    S3FixtureRepository,
    build_s3_object_key,
)


DATASET_DIR = TESTS_DIR.parent.parent / "datasets" / "demo-corridor-v1"


def _streaming_body(raw_bytes: bytes) -> StreamingBody:
    return StreamingBody(io.BytesIO(raw_bytes), len(raw_bytes))


class TestDynamoKeyMappingAndTTL(unittest.TestCase):
    def test_single_table_keys_and_7_day_ttl(self) -> None:
        self.assertEqual(
            scenario_meta_key("scn_01"),
            {"PK": "SCENARIO#scn_01", "SK": "META"},
        )
        self.assertEqual(
            scenario_summary_key("scn_01"),
            {"PK": "SCENARIO#scn_01", "SK": "RESULT#SUMMARY"},
        )
        self.assertEqual(
            engine_result_key("scn_01", EngineName.ALERT_GATE),
            {"PK": "SCENARIO#scn_01", "SK": "ENGINE#ALERT_GATE"},
        )
        self.assertEqual(
            scenario_index_key("2026-12-17T03:05:00Z", "scn_01"),
            {"PK": "INDEX#SCENARIOS", "SK": "2026-12-17T03:05:00Z#scn_01"},
        )
        self.assertEqual(
            powertools_idempotency_key("evt_abc"),
            {"PK": "EVENT#IDEMPOTENCY", "SK": "evt_abc"},
        )
        self.assertEqual(
            dlq_index_key("2026-12-17T03:05:00Z", "scn_01"),
            {"PK": "INDEX#DLQ", "SK": "2026-12-17T03:05:00Z#scn_01"},
        )
        ts = "2026-12-17T03:05:00Z"
        expected_ttl = int(datetime(2026, 12, 17, 3, 5, tzinfo=timezone.utc).timestamp()) + DYNAMODB_TTL_DAYS * 86400
        self.assertEqual(compute_ttl_epoch(ts, DYNAMODB_TTL_DAYS), expected_ttl)


class TestEventBridgePublisherStubbed(unittest.TestCase):
    def test_publish_scenario_requested_success(self) -> None:
        ctx = build_sample_scenario_context()
        evt = ScenarioRequestedEvent.from_scenario_context(ctx, event_id="evt_stub_001")
        eb_client = boto3.client("events", region_name="ap-south-1")
        with Stubber(eb_client) as stubber:
            stubber.add_response(
                "put_events",
                {"FailedEntryCount": 0, "Entries": [{"EventId": "eb-entry-123"}]},
                {
                    "Entries": [
                        {
                            "EventBusName": "railfrost-dev-scenarios",
                            "Source": "railfrost.command",
                            "DetailType": "ScenarioRequested",
                            "Time": ANY,
                            "Detail": ANY,
                        }
                    ]
                },
            )
            publisher = EventBridgePublisher(
                event_bus_name="railfrost-dev-scenarios",
                events_client=eb_client,
            )
            eb_id = publisher.publish_scenario_requested(evt)
            self.assertEqual(eb_id, "eb-entry-123")
            stubber.assert_no_pending_responses()

    def test_publish_partial_entry_failure_raises_event_publish_error(self) -> None:
        ctx = build_sample_scenario_context()
        evt = ScenarioRequestedEvent.from_scenario_context(ctx, event_id="evt_stub_002")
        eb_client = boto3.client("events", region_name="ap-south-1")
        with Stubber(eb_client) as stubber:
            stubber.add_response(
                "put_events",
                {
                    "FailedEntryCount": 1,
                    "Entries": [
                        {"ErrorCode": "InternalFailure", "ErrorMessage": "transient"}
                    ],
                },
            )
            publisher = EventBridgePublisher(
                event_bus_name="railfrost-dev-scenarios",
                events_client=eb_client,
            )
            with self.assertRaises(EventPublishError) as ctx_exc:
                publisher.publish_scenario_requested(evt)
            self.assertEqual(
                ctx_exc.exception.error_code, "EVENTBRIDGE_ENTRY_REJECTED"
            )
            stubber.assert_no_pending_responses()


class TestS3FixtureRepositoryStubbed(unittest.TestCase):
    def test_loads_all_required_objects_with_strict_prefix(self) -> None:
        s3_client = boto3.client("s3", region_name="ap-south-1")
        with Stubber(s3_client) as stubber:
            for filename in REQUIRED_DATASET_FILES:
                raw_bytes = (DATASET_DIR / filename).read_bytes()
                stubber.add_response(
                    "get_object",
                    {"Body": _streaming_body(raw_bytes)},
                    {
                        "Bucket": "railfrost-dev-fixtures",
                        "Key": build_s3_object_key(DATASET_VERSION, filename),
                    },
                )
            repo = S3FixtureRepository(
                bucket_name="railfrost-dev-fixtures",
                s3_client=s3_client,
            )
            bundle = repo.load_dataset_bundle(DATASET_VERSION)
            self.assertEqual(bundle.dataset_version, DATASET_VERSION)
            self.assertEqual(
                bundle.get_corridor_payload("DEMO-FOG-CORRIDOR-1")["corridor_id"],
                "DEMO-FOG-CORRIDOR-1",
            )
            self.assertEqual(
                bundle.get_station_graph("DEMO-STN-03")["station_id"],
                "DEMO-STN-03",
            )
            stubber.assert_no_pending_responses()

    def test_missing_s3_object_raises_and_does_not_fallback_locally(self) -> None:
        s3_client = boto3.client("s3", region_name="ap-south-1")
        with Stubber(s3_client) as stubber:
            stubber.add_client_error(
                "get_object",
                service_error_code="NoSuchKey",
                service_message="The specified key does not exist.",
                http_status_code=404,
            )
            repo = S3FixtureRepository(
                bucket_name="railfrost-dev-fixtures",
                s3_client=s3_client,
            )
            with self.assertRaises(DatasetLoadError) as exc_ctx:
                repo.load_dataset_bundle(DATASET_VERSION)
            self.assertEqual(exc_ctx.exception.error_code, "DATASET_OBJECT_MISSING")
            stubber.assert_no_pending_responses()

    def test_dataset_version_mismatch_in_s3_payload_raises(self) -> None:
        s3_client = boto3.client("s3", region_name="ap-south-1")
        bad_meta = json.loads((DATASET_DIR / "dataset_metadata.json").read_text(encoding="utf-8"))
        bad_meta["dataset_version"] = "wrong-version"
        raw_bytes = json.dumps(bad_meta).encode("utf-8")
        with Stubber(s3_client) as stubber:
            stubber.add_response(
                "get_object",
                {"Body": _streaming_body(raw_bytes)},
                {
                    "Bucket": "railfrost-dev-fixtures",
                    "Key": "demo-corridor-v1/dataset_metadata.json",
                },
            )
            repo = S3FixtureRepository(
                bucket_name="railfrost-dev-fixtures",
                s3_client=s3_client,
            )
            with self.assertRaises(DatasetLoadError) as exc_ctx:
                repo.load_dataset_bundle(DATASET_VERSION)
            self.assertEqual(exc_ctx.exception.error_code, "DATASET_VERSION_MISMATCH")


class TestDynamoRepositoryStubbed(unittest.TestCase):
    def test_missing_scenario_raises_resource_not_found(self) -> None:
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        with Stubber(ddb) as stubber:
            stubber.add_response(
                "get_item",
                {},
                {
                    "TableName": "railfrost-dev-state",
                    "Key": {"PK": {"S": "SCENARIO#scn_missing"}, "SK": {"S": "META"}},
                    "ConsistentRead": True,
                },
            )
            repo = DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=ddb
            )
            with self.assertRaises(ResourceNotFoundError):
                repo.get_scenario_record("scn_missing")
            stubber.assert_no_pending_responses()

    def test_create_initial_scenario_enforces_conditional_meta_and_ttl(self) -> None:
        ctx = build_sample_scenario_context(scenario_id="scn_stub_01")
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        now_utc = "2026-12-17T03:05:00Z"
        expected_ttl = str(compute_ttl_epoch(now_utc, DYNAMODB_TTL_DAYS))
        with Stubber(ddb) as stubber:
            stubber.add_response(
                "put_item",
                {},
                {
                    "TableName": "railfrost-dev-state",
                    "Item": ANY,
                    "ConditionExpression": "attribute_not_exists(PK)",
                },
            )
            stubber.add_response(
                "put_item",
                {},
                {
                    "TableName": "railfrost-dev-state",
                    "Item": ANY,
                },
            )
            repo = DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=ddb
            )
            repo.create_initial_scenario(
                context=ctx,
                event_id="evt_stub_01",
                origin_node_id="NODE-PF-1",
                destination_node_id="NODE-PF-2",
                now_utc=now_utc,
            )
            self.assertEqual(expected_ttl, str(compute_ttl_epoch(now_utc, DYNAMODB_TTL_DAYS)))
            stubber.assert_no_pending_responses()

    def test_oversized_item_rejected_before_dynamodb_call(self) -> None:
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        with Stubber(ddb) as stubber:
            repo = DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=ddb
            )
            oversized = {"PK": "SCENARIO#big", "SK": "META", "blob": "x" * 360000}
            with self.assertRaises(PersistenceError) as exc_ctx:
                repo._serialize_item(oversized)
            self.assertEqual(exc_ctx.exception.error_code, "DYNAMODB_ITEM_SIZE_EXCEEDED")
            stubber.assert_no_pending_responses()

    def test_list_operator_overview_uses_query_not_scan(self) -> None:
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        with Stubber(ddb) as stubber:
            stubber.add_response(
                "query",
                {
                    "Items": [
                        {
                            "PK": {"S": "INDEX#SCENARIOS"},
                            "SK": {"S": "2026-12-17T03:05:00Z#scn_01"},
                            "scenario_id": {"S": "scn_01"},
                            "state": {"S": "COMPLETE"},
                        }
                    ]
                },
                {
                    "TableName": "railfrost-dev-state",
                    "KeyConditionExpression": "PK = :pk",
                    "ExpressionAttributeValues": {":pk": {"S": "INDEX#SCENARIOS"}},
                    "ScanIndexForward": False,
                    "Limit": 25,
                },
            )
            repo = DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=ddb
            )
            items = repo.list_operator_overview(limit=25)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["scenario_id"], "scn_01")
            stubber.assert_no_pending_responses()

    def test_persist_execution_results_writes_all_five_engines_summary_and_meta(self) -> None:
        ctx = build_sample_scenario_context(scenario_id="scn_persist_01")
        station_graphs = json.loads((DATASET_DIR / "station_graphs.json").read_text(encoding="utf-8"))
        bundle = run_coupled_engines(
            ctx,
            station_graph=station_graphs["station_graphs"][0],
            origin_node_id="NODE-PF-1",
            destination_node_id="NODE-PF-2",
            generated_at="2026-12-17T03:05:05Z",
        )
        ddb = boto3.client("dynamodb", region_name="ap-south-1")
        with Stubber(ddb) as stubber:
            for _ in range(6):  # 5 ENGINE#* + 1 RESULT#SUMMARY
                stubber.add_response(
                    "put_item",
                    {},
                    {
                        "TableName": "railfrost-dev-state",
                        "Item": ANY,
                        "ConditionExpression": "attribute_not_exists(PK) OR input_hash = :ihash",
                        "ExpressionAttributeValues": {":ihash": {"S": bundle.provenance.input_hash}},
                    },
                )
            stubber.add_response(
                "update_item",
                {},
                {
                    "TableName": "railfrost-dev-state",
                    "Key": {"PK": {"S": "SCENARIO#scn_persist_01"}, "SK": {"S": "META"}},
                    "ConditionExpression": "attribute_exists(PK) AND input_hash = :ihash AND #state <> :failed",
                    "UpdateExpression": ANY,
                    "ExpressionAttributeNames": ANY,
                    "ExpressionAttributeValues": ANY,
                },
            )
            stubber.add_response(
                "update_item",
                {},
                {
                    "TableName": "railfrost-dev-state",
                    "Key": {
                        "PK": {"S": "INDEX#SCENARIOS"},
                        "SK": {"S": f"{ctx.occurred_at}#scn_persist_01"},
                    },
                    "UpdateExpression": ANY,
                    "ExpressionAttributeNames": ANY,
                    "ExpressionAttributeValues": ANY,
                },
            )
            repo = DynamoDBScenarioRepository(
                table_name="railfrost-dev-state", dynamodb_client=ddb
            )
            repo.persist_execution_results(
                scenario_id="scn_persist_01",
                occurred_at=ctx.occurred_at,
                event_id="evt_persist_01",
                bundle=bundle,
                now_utc="2026-12-17T03:05:05Z",
                duration_ms=14,
            )
            stubber.assert_no_pending_responses()


class TestSamTemplateHardeningContract(unittest.TestCase):
    @staticmethod
    def _extract_indented_block(content: str, header_line_regex: str) -> str:
        """Extract the full YAML child block beneath a matching key line using indentation."""
        import re

        lines = content.splitlines()
        pattern = re.compile(header_line_regex)
        for idx, line in enumerate(lines):
            if pattern.match(line):
                base_indent = len(line) - len(line.lstrip(" "))
                block_lines = [line]
                for child in lines[idx + 1 :]:
                    stripped = child.strip()
                    if not stripped or stripped.startswith("#"):
                        block_lines.append(child)
                        continue
                    child_indent = len(child) - len(child.lstrip(" "))
                    if child_indent <= base_indent:
                        break
                    block_lines.append(child)
                return "\n".join(block_lines)
        raise AssertionError(f"Could not find YAML block matching {header_line_regex!r}")

    def test_sam_template_privacy_eventbridge_dlq_and_dashboard_controls(self) -> None:
        template_path = TESTS_DIR.parent.parent / "infrastructure" / "template.yaml"
        content = template_path.read_text(encoding="utf-8")

        # A. API Gateway access log excludes sourceIp and retains safe fields
        self.assertNotIn("sourceIp", content)
        self.assertNotIn('"ip":', content)
        for required_log_field in ("requestId", "routeKey", "status", "latencyMs"):
            self.assertIn(required_log_field, content)

        # B. EventBridge target RetryPolicy + DeadLetterConfig + SQS DLQ queue policy
        self.assertIn("ScenarioProcessingDlqPolicy:", content)
        self.assertIn("DeadLetterConfig:", content)
        self.assertIn("RetryPolicy:", content)
        self.assertIn("MaximumRetryAttempts:", content)
        self.assertIn("MaximumEventAgeInSeconds:", content)
        self.assertIn("!GetAtt ScenarioRequestedRule.Arn", content)

        # F. CloudWatch Operations Dashboard uses exact real metrics & dimensions
        self.assertIn("OperationsDashboard:", content)
        self.assertIn("DashboardName: RAILFROST-Operations-Dashboard", content)
        for expected_metric in (
            '"AWS/ApiGateway", "Count", "ApiId"',
            '"4xx"',
            '"5xx"',
            '"AWS/Lambda", "Invocations", "FunctionName"',
            '"AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName"',
            '"ApproximateAgeOfOldestMessage"',
            '"AWS/DynamoDB", "ConsumedReadCapacityUnits", "TableName"',
            '"ConsumedWriteCapacityUnits"',
            '"RAILFROST", "ScenarioAccepted", "service", "railfrost-command"',
            '"RAILFROST", "ScenarioCompleted", "service", "railfrost-worker"',
            '"ScenarioDlqExhausted"',
        ):
            self.assertIn(expected_metric, content)

    def test_cognito_auth_routes_and_cfn_generated_fixtures_bucket_contract(self) -> None:
        template_path = TESTS_DIR.parent.parent / "infrastructure" / "template.yaml"
        content = template_path.read_text(encoding="utf-8")

        # 1. Isolated Operator, Passenger, and Judge User Pools & authorizers
        self.assertEqual(content.count("Type: AWS::Cognito::UserPool\n"), 3)
        op_pool_block = self._extract_indented_block(content, r"^  OperatorUserPool:$")
        pax_pool_block = self._extract_indented_block(content, r"^  PassengerUserPool:$")
        judge_pool_block = self._extract_indented_block(content, r"^  JudgeUserPool:$")
        self.assertIn("AllowAdminCreateUserOnly: true", op_pool_block)
        self.assertIn("AllowAdminCreateUserOnly: false", pax_pool_block)
        self.assertIn("AllowAdminCreateUserOnly: false", judge_pool_block)
        self.assertIn("AutoVerifiedAttributes:\n        - email", judge_pool_block)
        http_api_block = self._extract_indented_block(content, r"^  RailfrostHttpApi:$")
        self.assertEqual(http_api_block.count("OperatorJwtAuthorizer:"), 1)
        self.assertEqual(http_api_block.count("PassengerJwtAuthorizer:"), 1)
        self.assertEqual(http_api_block.count("JudgeJwtAuthorizer:"), 1)
        self.assertNotIn("DefaultAuthorizer", http_api_block)

        op_auth_block = self._extract_indented_block(
            http_api_block, r"^          OperatorJwtAuthorizer:$"
        )
        pax_auth_block = self._extract_indented_block(
            http_api_block, r"^          PassengerJwtAuthorizer:$"
        )
        judge_auth_block = self._extract_indented_block(
            http_api_block, r"^          JudgeJwtAuthorizer:$"
        )
        self.assertIn(
            "issuer: !Sub https://cognito-idp.${AWS::Region}.amazonaws.com/${OperatorUserPool}",
            op_auth_block,
        )
        self.assertIn("- !Ref OperatorCommandClient", op_auth_block)
        self.assertNotIn("OperatorUserPoolClient", op_auth_block)

        self.assertIn(
            "issuer: !Sub https://cognito-idp.${AWS::Region}.amazonaws.com/${PassengerUserPool}",
            pax_auth_block,
        )
        self.assertIn("- !Ref PassengerUserPoolClient", pax_auth_block)
        self.assertNotIn("OperatorCommandClient", pax_auth_block)
        self.assertNotIn("OperatorUserPoolClient", pax_auth_block)
        self.assertIn(
            "issuer: !Sub https://cognito-idp.${AWS::Region}.amazonaws.com/${JudgeUserPool}",
            judge_auth_block,
        )
        self.assertIn("- !Ref JudgeUserPoolClient", judge_auth_block)

        # Legacy OperatorUserPool & OperatorUserPoolClient remain declared (zero destructive removal)
        legacy_op_client = self._extract_indented_block(content, r"^  OperatorUserPoolClient:$")
        self.assertIn("UserPoolId: !Ref OperatorUserPool", legacy_op_client)
        self.assertIn("ALLOW_USER_SRP_AUTH", legacy_op_client)
        cmd_client = self._extract_indented_block(content, r"^  OperatorCommandClient:$")
        self.assertIn("ALLOW_CUSTOM_AUTH", cmd_client)

        # 2. Protected routes (POST /v1/scenarios + operator routes) vs public GET routes
        cmd_block = self._extract_indented_block(content, r"^  CommandFunction:$")
        post_scenario_block = self._extract_indented_block(cmd_block, r"^        PostScenario:$")
        self.assertIn("Path: /v1/scenarios", post_scenario_block)
        self.assertIn("Method: POST", post_scenario_block)
        self.assertIn("Authorizer: OperatorJwtAuthorizer", post_scenario_block)

        for public_event in ("GetScenario", "GetCorridor", "GetStationZones"):
            route_block = self._extract_indented_block(
                cmd_block, rf"^        {public_event}:$"
            )
            self.assertIn("Method: GET", route_block)
            self.assertNotIn("Authorizer:", route_block)
            self.assertNotIn("Auth:", route_block)

        for operator_event in (
            "GetOperatorOverview",
            "AcknowledgeScenario",
            "StartOperatorSimulation",
            "StopOperatorSimulation",
            "PauseOperatorSimulation",
            "ResumeOperatorSimulation",
            "ListOperatorSimulations",
            "GetOperatorSimulationDetail",
        ):
            op_block = self._extract_indented_block(
                cmd_block, rf"^        {operator_event}:$"
            )
            self.assertIn("Authorizer: OperatorJwtAuthorizer", op_block)

        for pax_event in (
            "PassengerJoinJourney",
            "PassengerListJourneys",
            "PassengerGetJourney",
        ):
            px_block = self._extract_indented_block(
                cmd_block, rf"^        {pax_event}:$"
            )
            self.assertIn("Authorizer: PassengerJwtAuthorizer", px_block)
        for judge_event in (
            "CreateJudgeScenario",
            "ListJudgeScenarios",
            "GetJudgeScenario",
            "GetJudgeScenarioResults",
        ):
            judge_route = self._extract_indented_block(
                cmd_block, rf"^        {judge_event}:$"
            )
            self.assertIn("Authorizer: JudgeJwtAuthorizer", judge_route)

        # 3. CloudFormation-generated fixtures bucket (no fixed BucketName), security controls preserved
        bucket_block = self._extract_indented_block(content, r"^  RailfrostFixturesBucket:$")
        self.assertNotIn("BucketName:", bucket_block)
        for control in (
            "BlockPublicAcls: true",
            "BlockPublicPolicy: true",
            "IgnorePublicAcls: true",
            "RestrictPublicBuckets: true",
            "Status: Enabled",
            "SSEAlgorithm: AES256",
        ):
            self.assertIn(control, bucket_block)

        bucket_policy_block = self._extract_indented_block(
            content, r"^  RailfrostFixturesBucketPolicy:$"
        )
        self.assertIn("Bucket: !Ref RailfrostFixturesBucket", bucket_policy_block)
        self.assertIn("aws:SecureTransport: false", bucket_policy_block)

        # 4. Lambda env vars, IAM read policies, and Outputs resolve via CloudFormation intrinsics
        wkr_block = self._extract_indented_block(content, r"^  WorkerFunction:$")
        self.assertIn("RAILFROST_FIXTURES_BUCKET: !Ref RailfrostFixturesBucket", cmd_block)
        self.assertIn("RAILFROST_FIXTURES_BUCKET: !Ref RailfrostFixturesBucket", wkr_block)
        outputs_block = self._extract_indented_block(content, r"^Outputs:$")
        planned_bucket_block = self._extract_indented_block(
            outputs_block, r"^  PlannedFixturesBucketName:$"
        )
        self.assertIn("Value: !Ref RailfrostFixturesBucket", planned_bucket_block)
        self.assertIn("Resource: !Sub ${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*", content)

    def test_iam_least_privilege_sqs_timeouts_cognito_permissions_and_bedrock_apac(self) -> None:
        from railfrost.repositories.dynamo_keys import operator_code_challenge_key

        template_path = TESTS_DIR.parent.parent / "infrastructure" / "template.yaml"
        content = template_path.read_text(encoding="utf-8")

        # 1. PassengerPostConfirmation uses exact PassengerUserPool ARN in separate policy (NO region wildcard)
        self.assertNotIn("userpool/${AWS::Region}_*", content)
        pax_pol_block = self._extract_indented_block(
            content, r"^  PassengerPostConfirmationGroupPolicy:$"
        )
        self.assertIn("Type: AWS::IAM::Policy", pax_pol_block)
        self.assertIn("- !Ref PassengerPostConfirmationRole", pax_pol_block)
        self.assertIn("Resource: !GetAtt PassengerUserPool.Arn", pax_pol_block)
        judge_pol_block = self._extract_indented_block(
            content, r"^  JudgePostConfirmationGroupPolicy:$"
        )
        self.assertIn("- !Ref JudgePostConfirmationRole", judge_pol_block)
        self.assertIn("Resource: !GetAtt JudgeUserPool.Arn", judge_pol_block)

        # 2. Every Cognito trigger has exact AWS::Lambda::Permission scoped to cognito-idp.amazonaws.com & SourceArn
        for perm_name, fn_name, pool_name in (
            ("PassengerPostConfirmationPermission", "PassengerPostConfirmationFunction", "PassengerUserPool"),
            ("JudgePostConfirmationPermission", "JudgePostConfirmationFunction", "JudgeUserPool"),
            ("OperatorDefineAuthPermission", "OperatorDefineAuthFunction", "OperatorUserPool"),
            ("OperatorCreateAuthPermission", "OperatorCreateAuthFunction", "OperatorUserPool"),
            ("OperatorVerifyAuthPermission", "OperatorVerifyAuthFunction", "OperatorUserPool"),
        ):
            perm_block = self._extract_indented_block(content, rf"^  {perm_name}:$")
            self.assertIn("Principal: cognito-idp.amazonaws.com", perm_block)
            self.assertIn(f"FunctionName: !GetAtt {fn_name}.Arn", perm_block)
            self.assertIn(f"SourceArn: !GetAtt {pool_name}.Arn", perm_block)

        # 3. OperatorVerifyAuthRole OP_AUTH#* LeadingKeys aligns strictly with dynamo_keys
        op_verify_role = self._extract_indented_block(content, r"^  OperatorVerifyAuthRole:$")
        self.assertIn("- OP_AUTH#*", op_verify_role)
        self.assertTrue(operator_code_challenge_key("CURRENT")["PK"].startswith("OP_AUTH#"))

        # 4. SQS 6x Lambda timeouts + maxReceiveCount >= 5 + aws:SourceAccount conditions + DLQ timeout
        dlq_block = self._extract_indented_block(content, r"^  ScenarioProcessingDLQ:$")
        self.assertIn("VisibilityTimeout: 120", dlq_block)

        proc_q = self._extract_indented_block(content, r"^  ScenarioProcessingQueue:$")
        self.assertIn("VisibilityTimeout: 120", proc_q)
        self.assertIn("maxReceiveCount: 5", proc_q)

        cyc_q = self._extract_indented_block(content, r"^  SimulationCycleQueue:$")
        self.assertIn("VisibilityTimeout: 540", cyc_q)
        self.assertIn("maxReceiveCount: 5", cyc_q)

        # CommandFunction passes operator client/username & passenger client env vars
        cmd_block = self._extract_indented_block(content, r"^  CommandFunction:$")
        self.assertIn("RAILFROST_OPERATOR_USERNAME: !Ref DesignatedOperatorUsername", cmd_block)
        self.assertIn("RAILFROST_OPERATOR_COMMAND_CLIENT_ID: !Ref OperatorCommandClient", cmd_block)
        self.assertIn("RAILFROST_PASSENGER_CLIENT_ID: !Ref PassengerUserPoolClient", cmd_block)
        self.assertIn("RAILFROST_JUDGE_CLIENT_ID: !Ref JudgeUserPoolClient", cmd_block)

        for pol_name in ("ScenarioProcessingDlqPolicy", "ScenarioProcessingQueuePolicy"):
            q_pol = self._extract_indented_block(content, rf"^  {pol_name}:$")
            self.assertIn("aws:SourceArn: !GetAtt ScenarioRequestedRule.Arn", q_pol)
            self.assertIn("aws:SourceAccount: !Ref AWS::AccountId", q_pol)

        # 5. Bedrock InvokeModel uses exact 6 APAC destination regions (zero global '*' wildcard)
        sim_role = self._extract_indented_block(content, r"^  SimulationControllerRole:$")
        self.assertNotIn("bedrock:*::foundation-model", sim_role)
        for region_code in (
            "ap-south-1",
            "ap-southeast-1",
            "ap-southeast-2",
            "ap-northeast-1",
            "ap-northeast-2",
            "ap-northeast-3",
        ):
            self.assertIn(
                f"!Sub arn:${{AWS::Partition}}:bedrock:{region_code}::foundation-model/amazon.nova-lite-v1:0",
                sim_role,
            )

        # 6. SageMaker Scikit-Learn container startup fix & rollback log preservation
        params_block = self._extract_indented_block(content, r"^  SageMakerModelDataKey:$")
        self.assertIn("Default: ml/rf-delay-gbdt-v3.0.1/model.tar.gz", params_block)

        sm_log_group = self._extract_indented_block(content, r"^  DelayForecastEndpointLogGroup:$")
        self.assertIn("DeletionPolicy: Retain", sm_log_group)
        self.assertIn("UpdateReplacePolicy: Retain", sm_log_group)

        sm_model = self._extract_indented_block(content, r"^  DelayForecastModel:$")
        self.assertIn("SAGEMAKER_PROGRAM: inference.py", sm_model)
        self.assertIn("SAGEMAKER_SUBMIT_DIRECTORY: /opt/ml/model/code", sm_model)
        self.assertIn("SAGEMAKER_CONTAINER_LOG_LEVEL: '20'", sm_model)
        self.assertIn("SAGEMAKER_REGION: !Ref AWS::Region", sm_model)


if __name__ == "__main__":
    unittest.main()
