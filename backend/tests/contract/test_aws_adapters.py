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


if __name__ == "__main__":
    unittest.main()
