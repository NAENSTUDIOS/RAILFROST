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
from railfrost.repositories.simulation_repo import SimulationRepository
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
            sim_repo=SimulationRepository(
                table_name="railfrost-test-table",
                dynamodb_client=self.ddb,
            ),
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

    def test_passenger_service_search_uses_catalogue_and_validates_query(self) -> None:
        class RecordingScheduleCatalog:
            is_publishable = True

            def __init__(self) -> None:
                self.calls = []

            def search_services(
                self,
                *,
                service_date: str,
                origin_stop_id: str | None,
                destination_stop_id: str | None,
                limit: int,
            ) -> dict:
                self.calls.append(
                    {
                        "service_date": service_date,
                        "origin_stop_id": origin_stop_id,
                        "destination_stop_id": destination_stop_id,
                        "limit": limit,
                    }
                )
                return {
                    "services": [
                        {
                            "trip_instance_id": "test-trip-instance-20261220-01",
                            "service_date": service_date,
                            "schedule_status": "SCHEDULED",
                        }
                    ],
                    "data_mode": "STATIC_SCHEDULE",
                    "availability_status": "AVAILABLE",
                }

        catalog = RecordingScheduleCatalog()
        self.runtime.schedule_catalog = catalog

        def search(query: dict[str, str]) -> dict:
            return api_handler(
                {
                    "version": "2.0",
                    "routeKey": "GET /v1/passenger/services",
                    "rawPath": "/v1/passenger/services",
                    "headers": {},
                    "queryStringParameters": query,
                    "requestContext": {
                        "http": {
                            "method": "GET",
                            "path": "/v1/passenger/services",
                        },
                        "authorizer": {"jwt": {"claims": self.pax_claims}},
                    },
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.runtime,
            )

        successful = search(
            {
                "service_date": "2026-12-20",
                "origin_stop_id": "HYB",
                "destination_stop_id": "WL",
                "limit": "7",
            }
        )
        self.assertEqual(successful["statusCode"], 200)
        successful_body = json.loads(successful["body"])
        self.assertEqual(successful_body["data_mode"], "SYNTHETIC")
        self.assertEqual(successful_body["services"], [])
        self.assertEqual(
            successful_body["availability_status"],
            "SYNTHETIC_SCHEDULES_NOT_READY",
        )
        self.assertEqual(catalog.calls, [])

        invalid_queries = (
            ({}, "MISSING_SERVICE_DATE"),
            ({"service_date": "2026-13-40"}, "INVALID_SERVICE_DATE"),
            ({"service_date": "2026-12-20", "limit": "0"}, "INVALID_QUERY_LIMIT"),
        )
        for query, expected_code in invalid_queries:
            with self.subTest(query=query):
                response = search(query)
                self.assertEqual(response["statusCode"], 400)
                body = json.loads(response["body"])
                self.assertEqual(body["error"]["code"], expected_code)

        # Invalid requests must be rejected before the catalogue is queried.
        self.assertEqual(len(catalog.calls), 0)

    def test_public_network_state_and_identity_scoped_passenger_journeys(self) -> None:
        # Passenger search must not present the synthetic network as a real timetable.
        services_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/passenger/services",
                "rawPath": "/v1/passenger/services",
                "headers": {},
                "queryStringParameters": {"service_date": "2026-12-20"},
                "requestContext": {
                    "http": {"method": "GET", "path": "/v1/passenger/services"},
                    "authorizer": {"jwt": {"claims": self.pax_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(services_resp["statusCode"], 200)
        services_body = json.loads(services_resp["body"])
        self.assertEqual(services_body["services"], [])
        self.assertEqual(services_body["data_mode"], "SYNTHETIC")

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

        test_trip = {
            "trip_instance_id": "test-trip-instance-20261220-01",
            "service_id": "test-service-01",
            "service_date": "2026-12-20",
            "source_id": "SYNTHETIC_TEST_SCHEDULE",
            "schedule_status": "SCHEDULED",
            "stops": [
                {"stop_id": "test-stop-a", "stop_sequence": 1},
                {"stop_id": "test-stop-b", "stop_sequence": 2},
                {"stop_id": "test-stop-c", "stop_sequence": 3},
            ],
        }
        self.runtime.scheduled_trip_lookup_fn = lambda trip_id, service_date: (
            test_trip
            if trip_id == test_trip["trip_instance_id"]
            and service_date == test_trip["service_date"]
            else None
        )

        def select_journey(
            claims: dict[str, object], *, include_client_sub: bool = False
        ) -> dict[str, object]:
            payload = {
                "trip_instance_id": test_trip["trip_instance_id"],
                "service_date": test_trip["service_date"],
                "board_stop_id": "test-stop-a",
                "board_stop_sequence": 1,
                "alight_stop_id": "test-stop-c",
                "alight_stop_sequence": 3,
            }
            if include_client_sub:
                payload["passenger_sub"] = "attacker-controlled-sub"
            return api_handler(
                {
                    "version": "2.0",
                    "routeKey": "POST /v1/passenger/itineraries",
                    "rawPath": "/v1/passenger/itineraries",
                    "headers": {"Content-Type": "application/json"},
                    "requestContext": {
                        "http": {
                            "method": "POST",
                            "path": "/v1/passenger/itineraries",
                        },
                        "authorizer": {"jwt": {"claims": claims}},
                    },
                    "body": json.dumps(payload),
                    "isBase64Encoded": False,
                },
                FakeLambdaContext(),
                runtime=self.runtime,
            )

        forged_identity = select_journey(self.pax_claims, include_client_sub=True)
        self.assertEqual(forged_identity["statusCode"], 400)

        selected_a = select_journey(self.pax_claims)
        self.assertEqual(selected_a["statusCode"], 201)
        journey_a = json.loads(selected_a["body"])["journey"]
        self.assertEqual(journey_a["trip_instance_id"], test_trip["trip_instance_id"])
        self.assertEqual(journey_a["board_stop_sequence"], 1)
        self.assertEqual(journey_a["alight_stop_sequence"], 3)
        self.assertNotIn("passenger_sub", journey_a)

        list_a = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/passenger/itineraries",
                "rawPath": "/v1/passenger/itineraries",
                "headers": {},
                "requestContext": {
                    "http": {"method": "GET", "path": "/v1/passenger/itineraries"},
                    "authorizer": {"jwt": {"claims": self.pax_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual([j["journey_id"] for j in json.loads(list_a["body"])["itineraries"]], [journey_a["journey_id"]])
        stored_a = self.runtime.sim_repo.get_passenger_journey(
            passenger_sub="pax-sub-1", journey_id=journey_a["journey_id"]
        )
        self.assertEqual(stored_a["passenger_sub"], "pax-sub-1")

        selected_b = select_journey(
            {**self.pax_claims, "sub": "pax-sub-2"}
        )
        self.assertEqual(selected_b["statusCode"], 201)
        journey_b = json.loads(selected_b["body"])["journey"]
        self.assertEqual(journey_b["trip_instance_id"], journey_a["trip_instance_id"])
        self.assertNotEqual(journey_b["journey_id"], journey_a["journey_id"])

        denied = api_handler(
            {
                "version": "2.0",
                "routeKey": f"GET /v1/passenger/itineraries/{journey_a['journey_id']}",
                "rawPath": f"/v1/passenger/itineraries/{journey_a['journey_id']}",
                "headers": {},
                "requestContext": {
                    "http": {
                        "method": "GET",
                        "path": f"/v1/passenger/itineraries/{journey_a['journey_id']}",
                    },
                    "authorizer": {"jwt": {"claims": {**self.pax_claims, "sub": "pax-sub-2"}}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(denied["statusCode"], 403)

        # Multi-leg journey: both trips are schedule-validated and
        # the shared transfer stop remains UNKNOWN pending verified data.
        second_trip = {
            "trip_instance_id": "test-trip-instance-20261220-02",
            "service_id": "test-service-02",
            "service_date": "2026-12-20",
            "source_id": "SYNTHETIC_TEST_SCHEDULE",
            "schedule_status": "SCHEDULED",
            "stops": [
                {"stop_id": "test-stop-c", "stop_sequence": 1},
                {"stop_id": "test-stop-d", "stop_sequence": 2},
                {"stop_id": "test-stop-e", "stop_sequence": 3},
            ],
        }

        original_lookup = self.runtime.scheduled_trip_lookup_fn
        self.runtime.scheduled_trip_lookup_fn = (
            lambda trip_id, service_date: (
                second_trip
                if trip_id == second_trip["trip_instance_id"]
                and service_date == second_trip["service_date"]
                else original_lookup(trip_id, service_date)
            )
        )

        multileg_event = {
            "version": "2.0",
            "routeKey": "POST /v1/passenger/itineraries",
            "rawPath": "/v1/passenger/itineraries",
            "headers": {"Content-Type": "application/json"},
            "requestContext": {
                "http": {
                    "method": "POST",
                    "path": "/v1/passenger/itineraries",
                },
                "authorizer": {"jwt": {"claims": self.pax_claims}},
            },
            "body": json.dumps({
                "legs": [
                    {
                        "trip_instance_id": test_trip["trip_instance_id"],
                        "service_date": test_trip["service_date"],
                        "board_stop_id": "test-stop-a",
                        "board_stop_sequence": 1,
                        "alight_stop_id": "test-stop-c",
                        "alight_stop_sequence": 3,
                    },
                    {
                        "trip_instance_id": second_trip["trip_instance_id"],
                        "service_date": second_trip["service_date"],
                        "board_stop_id": "test-stop-c",
                        "board_stop_sequence": 1,
                        "alight_stop_id": "test-stop-e",
                        "alight_stop_sequence": 3,
                    },
                ]
            }),
            "isBase64Encoded": False,
        }

        # Inject the server-owned synthetic bundle to test exact policy resolution.
        self.runtime.dataset_bundle_cache = type(
            "SyntheticDatasetBundle",
            (),
            {
                "services": {
                    "data_mode": "SYNTHETIC",
                    "source_id": "SYNTHETIC_TEST_SERVICES",
                    "source_timestamp": "2026-12-19T03:00:00Z",
                    "default_transfer_policy": {
                        "from_service_id": "test-service-01",
                        "to_service_id": "test-service-02",
                        "transfer_station_id": "test-stop-c",
                        "connecting_departure_utc": "2026-12-20T07:40:00Z",
                        "minimum_transfer_minutes": 15,
                        "source_id": "SYNTHETIC_TEST_SERVICES",
                        "source_timestamp": "2026-12-19T03:00:00Z",
                    },
                },
            },
        )()

        multileg_response = api_handler(
            multileg_event,
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(multileg_response["statusCode"], 201)

        resolved_journey = json.loads(multileg_response["body"])["journey"]
        resolved_connection = resolved_journey["connections"][0]
        self.assertEqual(resolved_connection["policy_status"], "SCHEDULED")
        self.assertEqual(resolved_connection["minimum_transfer_minutes"], 15)
        self.assertEqual(resolved_connection["status"], "UNKNOWN")
        self.assertEqual(
            resolved_connection["connecting_departure_utc"],
            "2026-12-20T07:40:00Z",
        )
        self.assertIn(
            "PREDICTED_ARRIVAL_NOT_AVAILABLE",
            resolved_connection["reason_codes"],
        )

        multileg_body = json.loads(multileg_response["body"])
        multileg_journey = multileg_body["journey"]

        self.assertEqual(len(multileg_journey["legs"]), 2)
        self.assertEqual(len(multileg_journey["connections"]), 1)
        self.assertEqual(
            multileg_journey["connections"][0]["status"], "UNKNOWN"
        )
        self.assertEqual(multileg_body["realtime_status"], "UNAVAILABLE")

        stored_multileg = self.runtime.sim_repo.get_passenger_journey(
            passenger_sub="pax-sub-1",
            journey_id=multileg_journey["journey_id"],
        )
        self.assertEqual(len(stored_multileg["legs"]), 2)
        self.assertEqual(len(stored_multileg["connections"]), 1)

    def test_stage9_synthetic_facilities_and_passenger_notifications(self) -> None:
        # 1. Station facilities & accessibility constraints from canonical synthetic graph
        self.runtime.dataset_bundle_cache = type(
            "SyntheticFacilitiesBundle",
            (),
            {
                "get_station_graph": lambda _self, sid: {
                    "station_id": sid,
                    "nodes": [
                        {"node_id": "PF1", "node_type": "PLATFORM", "step_free": True, "status": "OPERATIONAL"},
                        {"node_id": "LIFT_A", "node_type": "ELEVATOR", "step_free": True, "status": "DEGRADED"},
                    ],
                    "edges": [
                        {"from_node_id": "PF1", "to_node_id": "LIFT_A", "step_free": False, "status": "CLOSED"},
                    ],
                }
            },
        )()

        fac_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/stations/HYB/facilities",
                "rawPath": "/v1/stations/HYB/facilities",
                "headers": {},
                "requestContext": {"http": {"method": "GET", "path": "/v1/stations/HYB/facilities"}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(fac_resp["statusCode"], 200)
        fac_body = json.loads(fac_resp["body"])
        self.assertEqual(fac_body["data_mode"], "SYNTHETIC")
        self.assertEqual(len(fac_body["facilities"]), 2)
        self.assertEqual(len(fac_body["accessibility_constraints"]), 1)

        # 2. Passenger notifications require passenger JWT and return synthetic advisory-only items
        unauth_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/passenger/notifications",
                "rawPath": "/v1/passenger/notifications",
                "headers": {},
                "requestContext": {"http": {"method": "GET", "path": "/v1/passenger/notifications"}},
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(unauth_resp["statusCode"], 401)

        notif_resp = api_handler(
            {
                "version": "2.0",
                "routeKey": "GET /v1/passenger/notifications",
                "rawPath": "/v1/passenger/notifications",
                "headers": {},
                "requestContext": {
                    "http": {"method": "GET", "path": "/v1/passenger/notifications"},
                    "authorizer": {"jwt": {"claims": self.pax_claims}},
                },
                "isBase64Encoded": False,
            },
            FakeLambdaContext(),
            runtime=self.runtime,
        )
        self.assertEqual(notif_resp["statusCode"], 200)
        notif_body = json.loads(notif_resp["body"])
        self.assertEqual(notif_body["data_mode"], "SYNTHETIC")
        self.assertIsInstance(notif_body["notifications"], list)

if __name__ == "__main__":
    unittest.main()

