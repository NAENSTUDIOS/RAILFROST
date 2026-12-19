"""Local synthetic ZIP tests for the static GTFS adapter. No provider access."""
from __future__ import annotations

import csv
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.network.models import RailwayDataStatus
from railfrost.sources.gtfs_static import parse_gtfs_archive


TABLES = {
    "agency.txt": (
        ["agency_id", "agency_name", "agency_timezone"],
        [["A1", "Test Intercity Rail", "Asia/Kolkata"]],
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
        [["WK", "20261220", "1"], ["WK", "20261221", "2"]],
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


def write_feed(path: Path, *, overrides: dict | None = None) -> None:
    tables = dict(TABLES)
    if overrides:
        tables.update(overrides)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, (headers, records) in tables.items():
            import io
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer)
            writer.writerow(headers)
            writer.writerows(records)
            archive.writestr(filename, buffer.getvalue())


class StaticGtfsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.path = Path(self.tempdir.name) / "test-feed.zip"
        write_feed(self.path)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def parse(self):
        return parse_gtfs_archive(
            self.path,
            source_id="hmrl-approved-test",
            source_name="Local GTFS test fixture",
            license_reference="TEST-ONLY-NOT-A-PROVIDER-LICENSE",
            attribution="Synthetic test records only",
        )

    def test_parses_agencies_routes_stops_trips_and_calendars(self) -> None:
        feed = self.parse()
        self.assertEqual(len(feed.agencies), 1)
        self.assertEqual(len(feed.routes), 1)
        self.assertEqual(len(feed.stops), 3)
        self.assertEqual(len(feed.trips), 1)
        self.assertEqual(feed.status, RailwayDataStatus.SCHEDULED.value)
        self.assertEqual(feed.data_mode, "STATIC_SCHEDULE")

    def test_feed_provenance_includes_archive_hash_and_attribution(self) -> None:
        feed = self.parse()
        self.assertEqual(len(feed.archive_sha256), 64)
        self.assertEqual(feed.schedule_version, feed.archive_sha256)
        self.assertIn("Synthetic", feed.attribution)
        self.assertTrue(feed.license_reference)

    def test_creates_stable_service_date_trip_instance(self) -> None:
        feed = self.parse()
        first = feed.create_trip_instance("T1", "2026-12-20")
        second = feed.create_trip_instance("T1", "2026-12-20")
        self.assertEqual(first.trip_instance_id, second.trip_instance_id)
        self.assertEqual(first.status, "SCHEDULED")
        self.assertEqual(first.timezone, "Asia/Kolkata")
        self.assertEqual(len(first.stop_time_ids), 3)

    def test_calendar_exceptions_add_and_remove_services(self) -> None:
        feed = self.parse()
        self.assertTrue(feed.calendars["WK"].is_active_on("2026-12-20"))
        self.assertFalse(feed.calendars["WK"].is_active_on("2026-12-21"))
        self.assertFalse(feed.calendars["WK"].is_active_on("2026-12-26"))

    def test_rejects_service_date_when_calendar_inactive(self) -> None:
        feed = self.parse()
        with self.assertRaises(ValueError):
            feed.create_trip_instance("T1", "2026-12-26")

    def test_supports_gtfs_times_after_midnight(self) -> None:
        feed = self.parse()
        last = feed.stop_times["T1"][-1]
        self.assertEqual(last.arrival_seconds, 25 * 3600)

    def test_rejects_missing_source_provenance(self) -> None:
        with self.assertRaises(ValueError):
            parse_gtfs_archive(
                self.path,
                source_id="",
                source_name="test",
                license_reference="test",
                attribution="test",
            )

    def test_rejects_missing_required_table(self) -> None:
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("agency.txt", "agency_name,agency_timezone\nTest,Asia/Kolkata\n")
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_non_zip_input(self) -> None:
        self.path.write_text("not a zip", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_duplicate_stop_ids(self) -> None:
        duplicate = (
            ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "wheelchair_boarding"],
            [
                ["HYB", "Hyderabad", "17.385", "78.486", "0", "1"],
                ["HYB", "Duplicate Hyderabad", "17.385", "78.486", "0", "1"],
            ],
        )
        write_feed(self.path, overrides={"stops.txt": duplicate})
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_unknown_route_agency(self) -> None:
        invalid = (
            ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type"],
            [["R1", "UNKNOWN", "H-W", "Hyderabad to Warangal", "2"]],
        )
        write_feed(self.path, overrides={"routes.txt": invalid})
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_unknown_trip_route(self) -> None:
        invalid = (
            ["route_id", "service_id", "trip_id", "trip_headsign", "direction_id"],
            [["MISSING", "WK", "T1", "Warangal", "0"]],
        )
        write_feed(self.path, overrides={"trips.txt": invalid})
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_stop_time_for_unknown_stop(self) -> None:
        invalid = (
            ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
            [
                ["T1", "06:00:00", "06:05:00", "HYB", "1"],
                ["T1", "08:00:00", "08:03:00", "MISSING", "2"],
            ],
        )
        write_feed(self.path, overrides={"stop_times.txt": invalid})
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_duplicate_trip_stop_sequence(self) -> None:
        invalid = (
            ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
            [
                ["T1", "06:00:00", "06:05:00", "HYB", "1"],
                ["T1", "08:00:00", "08:03:00", "KZJ", "1"],
            ],
        )
        write_feed(self.path, overrides={"stop_times.txt": invalid})
        with self.assertRaises(ValueError):
            self.parse()

    def test_rejects_non_monotonic_stop_times(self) -> None:
        invalid = (
            ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
            [
                ["T1", "10:00:00", "10:05:00", "HYB", "1"],
                ["T1", "08:00:00", "08:03:00", "KZJ", "2"],
            ],
        )
        write_feed(self.path, overrides={"stop_times.txt": invalid})
        with self.assertRaises(ValueError):
            self.parse()


if __name__ == "__main__":
    unittest.main()
