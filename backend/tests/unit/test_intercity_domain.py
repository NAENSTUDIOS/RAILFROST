"""Focused tests for RAILFROST 3.2 intercity domain entities."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.network.models import (
    JourneyLeg,
    PassengerJourney,
    RailwayAgency,
    RailwayDataStatus,
    ServiceCalendar,
    ServiceCalendarException,
    ScheduledTrip,
    StopTime,
    StationFacility,
    TripInstance,
    gtfs_service_time_to_local_datetime,
    parse_gtfs_time_seconds,
    validate_journey_legs,
    validate_trip_instance,
)


class IntercityDomainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.trip = ScheduledTrip(
            trip_id="TRIP-EXP-001",
            service_id="SERVICE-WEEKDAY",
            route_id="ROUTE-HYD-WGL",
            source_id="test-feed",
        )
        self.stops = (
            StopTime("ST-1", self.trip.trip_id, "HYB", 1, 6 * 3600, 6 * 3600 + 300),
            StopTime("ST-2", self.trip.trip_id, "KZJ", 2, 8 * 3600, 8 * 3600 + 180),
            StopTime("ST-3", self.trip.trip_id, "WL", 3, 9 * 3600, 9 * 3600),
        )
        self.instance = TripInstance.create(
            trip_id=self.trip.trip_id,
            service_id=self.trip.service_id,
            service_date="2026-12-20",
            source_id="test-feed",
            schedule_version="feed-hash-001",
            timezone="Asia/Kolkata",
            stop_time_ids=("ST-1", "ST-2", "ST-3"),
        )

    def test_canonical_trip_instance_is_stable_for_same_trip_and_service_date(self) -> None:
        revised = TripInstance.create(
            trip_id=self.trip.trip_id,
            service_id=self.trip.service_id,
            service_date="2026-12-20",
            source_id="test-feed",
            schedule_version="feed-hash-002",
            timezone="Asia/Kolkata",
            stop_time_ids=("ST-1", "ST-2", "ST-3"),
        )
        next_day = TripInstance.create(
            trip_id=self.trip.trip_id,
            service_id=self.trip.service_id,
            service_date="2026-12-21",
            source_id="test-feed",
            schedule_version="feed-hash-001",
            timezone="Asia/Kolkata",
            stop_time_ids=("ST-1", "ST-2", "ST-3"),
        )
        self.assertEqual(self.instance.trip_instance_id, revised.trip_instance_id)
        self.assertNotEqual(self.instance.trip_instance_id, next_day.trip_instance_id)

    def test_gtfs_time_supports_after_midnight(self) -> None:
        self.assertEqual(parse_gtfs_time_seconds("25:10:00"), 25 * 3600 + 600)
        self.assertEqual(parse_gtfs_time_seconds("49:59:59"), 49 * 3600 + 3599)

    def test_gtfs_time_rejects_invalid_components(self) -> None:
        for value in ("10:60:00", "10:00:60", "-1:00:00", "10:00", "100:00:00"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_gtfs_time_seconds(value)

    def test_service_day_time_is_timezone_aware_and_handles_next_day(self) -> None:
        value = gtfs_service_time_to_local_datetime(
            "2026-12-20", "25:00:00", "Asia/Kolkata"
        )
        self.assertEqual(value.isoformat(), "2026-12-21T01:00:00+05:30")

    def test_trip_instance_references_ordered_stop_times(self) -> None:
        validate_trip_instance(self.instance, self.trip, self.stops)

    def test_trip_instance_rejects_duplicate_stop_sequences(self) -> None:
        invalid = (
            self.stops[0],
            StopTime("ST-X", self.trip.trip_id, "KZJ", 1, 7 * 3600, 7 * 3600),
        )
        instance = TripInstance.create(
            trip_id=self.trip.trip_id,
            service_id=self.trip.service_id,
            service_date="2026-12-20",
            source_id="test-feed",
            schedule_version="feed-hash-001",
            timezone="UTC",
            stop_time_ids=("ST-1", "ST-X"),
        )
        with self.assertRaises(ValueError):
            validate_trip_instance(instance, self.trip, invalid)

    def test_trip_instance_rejects_stop_from_another_trip(self) -> None:
        foreign = StopTime("FOREIGN", "OTHER-TRIP", "KZJ", 2, 7 * 3600, 7 * 3600)
        invalid = (self.stops[0], foreign)
        instance = TripInstance.create(
            trip_id=self.trip.trip_id,
            service_id=self.trip.service_id,
            service_date="2026-12-20",
            source_id="test-feed",
            schedule_version="feed-hash-001",
            timezone="UTC",
            stop_time_ids=("ST-1", "FOREIGN"),
        )
        with self.assertRaises(ValueError):
            validate_trip_instance(instance, self.trip, invalid)

    def test_live_verified_trip_requires_realtime_evidence(self) -> None:
        with self.assertRaises(ValueError):
            TripInstance.create(
                trip_id=self.trip.trip_id,
                service_id=self.trip.service_id,
                service_date="2026-12-20",
                source_id="test-feed",
                schedule_version="feed-hash-001",
                timezone="UTC",
                stop_time_ids=("ST-1", "ST-2"),
                status=RailwayDataStatus.LIVE_VERIFIED.value,
            )

    def test_two_passengers_can_share_one_canonical_trip_instance(self) -> None:
        journey_a = PassengerJourney(
            "J-A", "PASSENGER-SUB-A", "SELECTED",
            "2026-12-19T10:00:00Z", "feed-hash-001",
        )
        journey_b = PassengerJourney(
            "J-B", "PASSENGER-SUB-B", "SELECTED",
            "2026-12-19T10:01:00Z", "feed-hash-001",
        )
        leg_a = JourneyLeg(
            "LEG-A", journey_a.journey_id, self.instance.trip_instance_id,
            1, "HYB", 1, "KZJ", 2,
        )
        leg_b = JourneyLeg(
            "LEG-B", journey_b.journey_id, self.instance.trip_instance_id,
            1, "KZJ", 2, "WL", 3,
        )
        self.assertEqual(leg_a.trip_instance_id, leg_b.trip_instance_id)
        self.assertNotEqual(journey_a.passenger_sub, journey_b.passenger_sub)

    def test_journey_leg_requires_boarding_before_alighting(self) -> None:
        with self.assertRaises(ValueError):
            JourneyLeg(
                "LEG-BAD", "J-1", self.instance.trip_instance_id,
                1, "WL", 3, "HYB", 1,
            )

    def test_journey_legs_must_reference_real_trip_stops(self) -> None:
        bad_leg = JourneyLeg(
            "LEG-BAD", "J-1", self.instance.trip_instance_id,
            1, "NOT-A-STOP", 1, "WL", 3,
        )
        with self.assertRaises(ValueError):
            validate_journey_legs(
                (bad_leg,),
                {self.instance.trip_instance_id: self.instance},
                {self.trip.trip_id: self.stops},
            )

    def test_journey_leg_order_must_be_consecutive(self) -> None:
        leg = JourneyLeg(
            "LEG-2", "J-1", self.instance.trip_instance_id,
            2, "HYB", 1, "KZJ", 2,
        )
        with self.assertRaises(ValueError):
            validate_journey_legs(
                (leg,),
                {self.instance.trip_instance_id: self.instance},
                {self.trip.trip_id: self.stops},
            )

    def test_service_calendar_weekdays_and_exceptions(self) -> None:
        calendar = ServiceCalendar(
            service_id="SERVICE-WEEKDAY",
            start_date="2026-12-01",
            end_date="2026-12-31",
            monday=True,
            tuesday=True,
            wednesday=True,
            thursday=True,
            friday=True,
            exceptions=(
                ServiceCalendarException("2026-12-20", "ADD"),
                ServiceCalendarException("2026-12-21", "REMOVE"),
            ),
        )
        self.assertTrue(calendar.is_active_on("2026-12-20"))
        self.assertFalse(calendar.is_active_on("2026-12-21"))

    def test_verified_facility_requires_timestamped_evidence(self) -> None:
        with self.assertRaises(ValueError):
            StationFacility(
                "LIFT-1", "HYB", "LIFT",
                status=RailwayDataStatus.VERIFIED.value,
            )

    def test_missing_facility_evidence_remains_unknown(self) -> None:
        facility = StationFacility("LIFT-2", "KZJ", "LIFT")
        self.assertEqual(facility.status, RailwayDataStatus.UNKNOWN.value)


if __name__ == "__main__":
    unittest.main()
