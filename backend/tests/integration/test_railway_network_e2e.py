"""End-to-end deterministic acceptance tests for RAILFROST 3.1 Indian Railway Network model."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = TESTS_DIR.parent / "src"
for p in (str(SRC_DIR), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from fixtures.aws_fakes import (
    FakeLambdaContext,
    InMemoryDynamoDBClient,
    InMemoryEventBridgeClient,
    InMemoryS3Client,
    InMemorySQSClient,
)
from railfrost.api.lambda_handler import CommandRuntime, lambda_handler as api_handler
from railfrost.network import (
    EngineeringBlock,
    TrainRunState,
    advance_operating_clock,
    initialize_service_day,
    recalculate_passenger_journeys,
)
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository
from railfrost.events.publisher import EventBridgePublisher
from railfrost.repositories.s3_fixtures import S3FixtureRepository


class RailwayNetworkE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.s3 = InMemoryS3Client()
        self.eb = InMemoryEventBridgeClient()
        self.sqs = InMemorySQSClient()
        self.repo = DynamoDBScenarioRepository(table_name="railfrost-test-table")
        self.s3_repo = S3FixtureRepository(bucket_name="railfrost-test-fixtures")
        self.pub = EventBridgePublisher(event_bus_name="railfrost-test-bus")
        self.runtime = CommandRuntime(
            table_name="railfrost-test-table",
            fixtures_bucket="railfrost-test-fixtures",
            event_bus_name="railfrost-test-bus",
            region_name="ap-south-1",
            repo=self.repo,
            s3_repo=self.s3_repo,
            publisher=self.pub,
            sqs_client=self.sqs,
            expected_passenger_client_id="passenger-client",
            now_fn=lambda: "2026-12-18T06:00:00Z",
        )
        self.op_claims = {
            "sub": "op-sub-1",
            "aud": "operator-command-client",
            "token_use": "id",
            "cognito:groups": ["operator"],
            "cognito:username": "railfrost-command-operator",
        }
        self.pax_claims = {
            "sub": "pax-sub-1",
            "aud": "passenger-client",
            "token_use": "id",
            "cognito:groups": ["passenger"],
        }

    def test_single_line_crossing_freight_and_level_crossing_safety(self) -> None:
        net = initialize_service_day("2026-12-18", "2026-12-18T06:00:00Z")
        self.assertIn("RUN-2026-12-18-SVC-12001", net["runs"])
        self.assertIn("RUN-2026-12-18-SVC-FRT-401", net["runs"])

        # Block LC-01 with UNKNOWN gate state -> train must HOLD_AT_GATE
        net["level_crossings"]["LC-01"].gate_state = "UNKNOWN"
        advance_operating_clock(net, "2026-12-18T06:10:00Z")
        pax_down = net["runs"]["RUN-2026-12-18-SVC-12001"]
        self.assertEqual(pax_down.state, TrainRunState.HELD_AT_GATE.value)

        # Restore LC-01 to CLOSED_LOCKED -> train proceeds
        net["level_crossings"]["LC-01"].gate_state = "CLOSED_LOCKED"
        advance_operating_clock(net, "2026-12-18T06:20:00Z")
        self.assertEqual(pax_down.current_station_id, "DEMO-STN-02")

        # Engineering block on BLK-02-03-SL holds opposing/downstream movement
        net["engineering_blocks"].append(
            EngineeringBlock("EB-01", "BLK-02-03-SL", "Track tamping", active=True)
        )
        advance_operating_clock(net, "2026-12-18T06:30:00Z")
        self.assertEqual(pax_down.state, TrainRunState.HELD_FOR_PRECEDENCE.value)
        self.assertIn("Engineering block EB-01", pax_down.hold_reason or "")

        # Clear engineering block and advance -> freight consignment transitions to IN_TRANSIT
        net["engineering_blocks"].clear()
        advance_operating_clock(net, "2026-12-18T07:00:00Z")
        cng = net["consignments"]["CNG-SYN-401A"]
        self.assertIn(cng.delivery_status, {"IN_TRANSIT", "DELIVERED"})

        # Passenger journey recalculation preserves UNKNOWN accessibility
        journeys = recalculate_passenger_journeys(
            [{"journey_id": "J-1", "train_run_id": pax_down.run_id}],
            net["runs"],
            freshness="FRESH",
        )
        self.assertEqual(journeys[0]["accessibility_status"], "UNKNOWN")
        self.assertEqual(journeys[0]["delay_minutes"], pax_down.delay_minutes)

    def test_public_network_state_and_code_free_passenger_journey_api(self) -> None:
        # Public GET /v1/network/state is sanitized (no conflicts_log, no PII)
        pub_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/network/state",
                "rawPath": "/v1/network/state",
                "headers": {},
                "requestContext": {"http": {"method": "GET", "path": "/v1/network/state"}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(pub_resp["statusCode"], 200)
        pub_body = json.loads(pub_resp["body"])
        self.assertEqual(pub_body["data_mode"], "DEMO_DATA")
        self.assertNotIn("conflicts_log", pub_body)
        self.assertTrue(any(r["train_class"] == "FREIGHT_CONTAINER" for r in pub_body["runs"]))

        # Operator advances network clock; passenger cannot (403)
        pax_adv = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/network/advance",
                "rawPath": "/v1/operator/network/advance",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/network/advance"},
                    "authorizer": {"jwt": {"claims": self.pax_claims}},
                },
                "body": json.dumps({"minutes": 25}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(pax_adv["statusCode"], 403)

        op_adv = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/operator/network/advance",
                "rawPath": "/v1/operator/network/advance",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/operator/network/advance"},
                    "authorizer": {"jwt": {"claims": self.op_claims}},
                },
                "body": json.dumps({"minutes": 25}),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(op_adv["statusCode"], 200)

        # Passenger selects journey WITHOUT any journey access code
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {"RAILFROST_PAX_CLIENT_ID": "passenger-client"}):
            sel_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "POST /v1/passenger/journeys/select",
                "rawPath": "/v1/passenger/journeys/select",
                "headers": {"Content-Type": "application/json"},
                "requestContext": {
                    "http": {"method": "POST", "path": "/v1/passenger/journeys/select"},
                    "authorizer": {"jwt": {"claims": self.pax_claims}},
                },
                "body": json.dumps(
                    {
                        "train_run_id": "RUN-2026-12-18-SVC-12001",
                        "origin_station_id": "DEMO-STN-01",
                        "destination_station_id": "DEMO-STN-05",
                        "travel_date": "2026-12-18",
                    }
                ),
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(sel_resp["statusCode"], 200)
        sel_body = json.loads(sel_resp["body"])
        self.assertEqual(sel_body["journey"]["passenger_sub"], "pax-sub-1")
        self.assertEqual(sel_body["journey"]["accessibility_status"], "UNKNOWN")
        self.assertEqual(sel_body["journey"]["ticket_status"], "DEMO_UNCONFIRMED")


if __name__ == "__main__":
    unittest.main()
