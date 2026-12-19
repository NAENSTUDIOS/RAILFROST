"""Tests for evidence-gated static schedule catalog."""

from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest
import zipfile

from railfrost.network.models import RailwayDataStatus
from railfrost.sources.gtfs_static import parse_gtfs_archive
from railfrost.sources.schedule_catalog import (
    GtfsScheduleCatalog,
    ScheduleAuthorization,
)


TABLES = {
    "agency.txt": (
        ["agency_id", "agency_name", "agency_timezone"],
        [["A1", "Test Rail", "Asia/Kolkata"]],
    ),
    "stops.txt": (
        ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "wheelchair_boarding"],
        [
            ["HYB", "Hyderabad", "17.385", "78.486", "0", "1"],
            ["KZJ", "Kazipet", "18.012", "79.507", "0", "0"],
            ["WL", "Warangal", "17.968", "79.594", "0", "2"],
        ],
    ),
    "routes.txt": (
        ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type"],
        [["R1", "A1", "H-W", "Hyderabad to Warangal", "2"]],
    ),
    "trips.txt": (
        ["route_id", "service_id", "trip_id", "trip_headsign", "direction_id"],
        [["R1", "WK", "T1", "Warangal", "0"]],
    ),
    "calendar.txt": (
        ["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "start_date", "end_date"],
        [["WK", "1", "1", "1", "1", "1", "0", "0", "20261201", "20261231"]],
    ),
    "calendar_dates.txt": (
        ["service_id", "date", "exception_type"],
        [["WK", "20261220", "1"]],
    ),
    "stop_times.txt": (
        ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
        [
            ["T1", "06:00:00", "06:05:00", "HYB", "1"],
            ["T1", "08:00:00", "08:03:00", "KZJ", "2"],
            ["T1", "25:00:00", "25:00:00", "WL", "3"],
        ],
    ),
}


def _write_feed(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, (headers, records) in TABLES.items():
            import io
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow(headers)
            writer.writerows(records)
            archive.writestr(filename, buffer.getvalue())


class ScheduleCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.archive_path = Path(self.tempdir.name) / "feed.zip"
        _write_feed(self.archive_path)
        self.feed = parse_gtfs_archive(
            self.archive_path,
            source_id="local-test-source",
            source_name="Synthetic local test schedule",
            license_reference="TEST ONLY",
            attribution="Synthetic test records",
        )

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_unverified_source_is_not_published_to_passengers(self) -> None:
        catalog = GtfsScheduleCatalog(self.feed)
        response = catalog.search_services(service_date="2026-12-20")
        self.assertEqual(response["services"], [])
        self.assertEqual(response["availability_status"], "UNAVAILABLE")
        self.assertEqual(response["source_status"], RailwayDataStatus.UNVERIFIED.value)
        self.assertIsNone(catalog.lookup_trip_instance(
            self.feed.create_trip_instance("T1", "2026-12-20").trip_instance_id,
            "2026-12-20",
        ))

    def test_verified_authorization_requires_a_review_evidence_reference(self) -> None:
        with self.assertRaises(ValueError):
            ScheduleAuthorization(
                status="VERIFIED",
                reviewed_at_utc="2026-12-19T10:00:00Z",
            )

    def test_verified_authorization_requires_timezone_aware_review_timestamp(self) -> None:
        with self.assertRaises(ValueError):
            ScheduleAuthorization(
                status="VERIFIED",
                evidence_reference="review-record-123",
                reviewed_at_utc="2026-12-19T10:00:00",
            )

    def test_search_returns_dated_trip_and_provenance(self) -> None:
        authorization = ScheduleAuthorization(
            status="VERIFIED",
            evidence_reference="TEST-ONLY-REVIEW-RECORD",
            reviewed_at_utc="2026-12-19T10:00:00Z",
        )
        catalog = GtfsScheduleCatalog(self.feed, authorization)
        response = catalog.search_services(
            service_date="2026-12-20",
            origin_stop_id="HYB",
            destination_stop_id="WL",
        )
        self.assertEqual(response["result_count"], 1)
        trip = response["services"][0]
        self.assertEqual(trip["schedule_status"], "SCHEDULED")
        self.assertEqual(trip["realtime_status"], "UNAVAILABLE")
        self.assertEqual(trip["data_mode"], "STATIC_SCHEDULE")
        self.assertEqual(trip["source_id"], "local-test-source")
        self.assertEqual(trip["archive_sha256"], self.feed.archive_sha256)
        self.assertEqual(trip["stops"][0]["stop_id"], "HYB")
        self.assertEqual(trip["stops"][-1]["stop_id"], "WL")
        self.assertEqual(trip["stops"][-1]["arrival_time"], "25:00:00")
        self.assertTrue(trip["stops"][-1]["arrival_at"].startswith("2026-12-21T01:00:00"))

    def test_search_rejects_reverse_stop_order(self) -> None:
        catalog = GtfsScheduleCatalog(
            self.feed,
            ScheduleAuthorization(
                status="VERIFIED",
                evidence_reference="TEST-ONLY-REVIEW-RECORD",
                reviewed_at_utc="2026-12-19T10:00:00Z",
            ),
        )
        response = catalog.search_services(
            service_date="2026-12-20",
            origin_stop_id="WL",
            destination_stop_id="HYB",
        )
        self.assertEqual(response["services"], [])

    def test_lookup_uses_the_same_canonical_trip_instance_id(self) -> None:
        catalog = GtfsScheduleCatalog(
            self.feed,
            ScheduleAuthorization(
                status="VERIFIED",
                evidence_reference="TEST-ONLY-REVIEW-RECORD",
                reviewed_at_utc="2026-12-19T10:00:00Z",
            ),
        )
        expected = self.feed.create_trip_instance("T1", "2026-12-20")
        record = catalog.lookup_trip_instance(
            expected.trip_instance_id,
            "2026-12-20",
        )
        self.assertIsNotNone(record)
        self.assertEqual(record["trip_instance_id"], expected.trip_instance_id)
        self.assertEqual(record["service_date"], "2026-12-20")

    def test_inactive_service_date_returns_no_results(self) -> None:
        catalog = GtfsScheduleCatalog(
            self.feed,
            ScheduleAuthorization(
                status="VERIFIED",
                evidence_reference="TEST-ONLY-REVIEW-RECORD",
                reviewed_at_utc="2026-12-19T10:00:00Z",
            ),
        )
        response = catalog.search_services(service_date="2026-12-26")
        self.assertEqual(response["services"], [])

    def test_result_limit_is_validated(self) -> None:
        catalog = GtfsScheduleCatalog(
            self.feed,
            ScheduleAuthorization(
                status="VERIFIED",
                evidence_reference="TEST-ONLY-REVIEW-RECORD",
                reviewed_at_utc="2026-12-19T10:00:00Z",
            ),
        )
        with self.assertRaises(ValueError):
            catalog.search_services(service_date="2026-12-20", limit=0)


if __name__ == "__main__":
    unittest.main()
