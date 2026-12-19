from __future__ import annotations

import sys
import unittest
from pathlib import Path

from botocore.exceptions import ClientError

from railfrost.domain.exceptions import PersistenceError
from railfrost.repositories.simulation_repo import SimulationRepository

# Make the repository's existing fake available when pytest starts at project root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fixtures.aws_fakes import InMemoryDynamoDBClient


class PassengerItineraryRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = InMemoryDynamoDBClient()
        self.repo = SimulationRepository(
            table_name="railfrost-test",
            dynamodb_client=self.ddb,
        )

    def itinerary(self):
        legs = [
            {
                "leg_id": "leg-001",
                "trip_instance_id": "trip-instance-001",
                "service_id": "service-001",
                "service_date": "2026-12-20",
                "source_id": "approved-feed",
                "board_stop_id": "station-A",
                "board_stop_sequence": 1,
                "alight_stop_id": "station-B",
                "alight_stop_sequence": 2,
            },
            {
                "leg_id": "leg-002",
                "trip_instance_id": "trip-instance-002",
                "service_id": "service-002",
                "service_date": "2026-12-20",
                "source_id": "approved-feed",
                "board_stop_id": "station-B",
                "board_stop_sequence": 1,
                "alight_stop_id": "station-C",
                "alight_stop_sequence": 3,
            },
        ]
        connections = [
            {
                "connection_id": "connection-001",
                "from_leg_id": "leg-001",
                "to_leg_id": "leg-002",
                "minimum_transfer_minutes": 5,
                "available_transfer_minutes": None,
                "status": "UNKNOWN",
            }
        ]
        return legs, connections

    def save(self, passenger_sub="passenger-A"):
        legs, connections = self.itinerary()
        return self.repo.save_passenger_journey_itinerary(
            passenger_sub=passenger_sub,
            journey_id="journey-001",
            legs=legs,
            connections=connections,
            selected_at_utc="2026-12-19T12:00:00Z",
        )

    def test_multileg_transaction_and_reconstruction(self):
        journey = self.save()
        self.assertEqual(self.ddb.call_counts["transact_write_items"], 1)
        self.assertEqual(journey["journey_schema_version"], 2)
        self.assertEqual([x["leg_order"] for x in journey["legs"]], [1, 2])
        self.assertEqual(len(journey["connections"]), 1)

        loaded = self.repo.get_passenger_journey(
            passenger_sub="passenger-A", journey_id="journey-001"
        )
        self.assertEqual(len(loaded["legs"]), 2)
        self.assertEqual(len(loaded["connections"]), 1)

        listed = self.repo.list_passenger_journeys(passenger_sub="passenger-A")
        self.assertEqual(len(listed), 1)
        self.assertEqual(len(listed[0]["legs"]), 2)

    def test_passenger_partitions_are_isolated(self):
        self.save("passenger-A")
        self.assertEqual(
            self.repo.list_passenger_journeys(passenger_sub="passenger-B"), []
        )
        self.assertIsNone(
            self.repo.get_passenger_journey(
                passenger_sub="passenger-B", journey_id="journey-001"
            )
        )

    def test_transaction_failure_leaves_no_partial_records(self):
        self.ddb.fail_on_operation["transact_write_items"] = ClientError(
            {
                "Error": {
                    "Code": "TransactionCanceledException",
                    "Message": "Injected rollback test",
                }
            },
            "TransactWriteItems",
        )
        with self.assertRaises(PersistenceError):
            self.save()
        self.assertEqual(self.ddb.items, {})

    def test_unknown_transfer_requirement_is_persisted_explicitly(self):
        legs, connections = self.itinerary()
        connections[0]["minimum_transfer_minutes"] = "UNKNOWN"
        journey = self.repo.save_passenger_journey_itinerary(
            passenger_sub="passenger-A",
            journey_id="journey-unknown-transfer",
            legs=legs,
            connections=connections,
            selected_at_utc="2026-12-19T12:00:00Z",
        )
        self.assertEqual(
            journey["connections"][0]["minimum_transfer_minutes"], "UNKNOWN"
        )
        self.assertEqual(journey["connections"][0]["status"], "UNKNOWN")
        self.assertEqual(self.ddb.call_counts["transact_write_items"], 1)

    def test_invalid_connection_is_rejected_before_write(self):
        legs, connections = self.itinerary()
        connections[0]["to_leg_id"] = "leg-001"
        with self.assertRaises(ValueError):
            self.repo.save_passenger_journey_itinerary(
                passenger_sub="passenger-A",
                journey_id="journey-001",
                legs=legs,
                connections=connections,
                selected_at_utc="2026-12-19T12:00:00Z",
            )
        self.assertEqual(self.ddb.items, {})

    def test_single_leg_itinerary_is_supported(self):
        legs, _ = self.itinerary()
        journey = self.repo.save_passenger_journey_itinerary(
            passenger_sub="passenger-A",
            journey_id="journey-single",
            legs=legs[:1],
            connections=[],
            selected_at_utc="2026-12-19T12:00:00Z",
        )
        self.assertEqual(len(journey["legs"]), 1)
        self.assertEqual(journey["connections"], [])


if __name__ == "__main__":
    unittest.main()
