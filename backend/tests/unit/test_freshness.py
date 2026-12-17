"""Unit tests for the explicit freshness policy and UTC timestamp validation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

BACKEND_SRC = Path(__file__).resolve().parents[3] / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.domain.constants import FreshnessStatus  # noqa: E402
from railfrost.domain.exceptions import FutureSkewError, TimestampValidationError  # noqa: E402
from railfrost.provenance.freshness import (  # noqa: E402
    FreshnessPolicy,
    aggregate_freshness,
    evaluate_source_freshness,
    normalize_utc_iso8601,
)


class FreshnessPolicyTests(unittest.TestCase):
    def test_utc_timestamp_normalization_and_validation(self) -> None:
        self.assertEqual(
            normalize_utc_iso8601("2026-12-17T05:00:00+00:00"),
            "2026-12-17T05:00:00Z",
        )
        self.assertEqual(
            normalize_utc_iso8601("2026-12-17T05:00:00Z"),
            "2026-12-17T05:00:00Z",
        )

        for invalid in ("", "2026-12-17", "2026-12-17T05:00:00", "2026-12-17T10:30:00+05:30", "invalid"):
            with self.assertRaises(TimestampValidationError):
                normalize_utc_iso8601(invalid)

    def test_fresh_stale_and_unknown_source_boundaries(self) -> None:
        policy = FreshnessPolicy(max_source_age_seconds=900, max_future_skew_seconds=60)
        ref = "2026-12-17T05:15:00Z"

        # Exactly 900 seconds old -> still FRESH
        at_limit = evaluate_source_freshness("src-a", "2026-12-17T05:00:00Z", ref, policy)
        self.assertEqual(at_limit.freshness_status, FreshnessStatus.FRESH)
        self.assertEqual(at_limit.age_seconds, 900.0)

        # 901 seconds old -> STALE
        over_limit = evaluate_source_freshness("src-a", "2026-12-17T04:59:59Z", ref, policy)
        self.assertEqual(over_limit.freshness_status, FreshnessStatus.STALE)
        self.assertEqual(over_limit.reason_code, "EXCEEDED_MAX_SOURCE_AGE")

        # Missing timestamp or UNKNOWN source -> UNKNOWN
        no_ts = evaluate_source_freshness("src-a", None, ref, policy)
        self.assertEqual(no_ts.freshness_status, FreshnessStatus.UNKNOWN)
        self.assertEqual(no_ts.reason_code, "MISSING_SOURCE_TIMESTAMP")

        no_src = evaluate_source_freshness("UNKNOWN", "2026-12-17T05:10:00Z", ref, policy)
        self.assertEqual(no_src.freshness_status, FreshnessStatus.UNKNOWN)
        self.assertEqual(no_src.reason_code, "MISSING_SOURCE_ID")

    def test_future_skew_rejection(self) -> None:
        policy = FreshnessPolicy(max_source_age_seconds=900, max_future_skew_seconds=60)
        ref = "2026-12-17T05:15:00Z"

        within = evaluate_source_freshness("src-a", "2026-12-17T05:15:45Z", ref, policy)
        self.assertEqual(within.freshness_status, FreshnessStatus.FRESH)

        with self.assertRaises(FutureSkewError):
            evaluate_source_freshness("src-a", "2026-12-17T05:16:05Z", ref, policy)

    def test_rejects_naive_or_non_utc_datetime_reference(self) -> None:
        naive_ref = datetime(2026, 12, 17, 5, 15, 0)
        with self.assertRaises(TimestampValidationError):
            evaluate_source_freshness("src-a", "2026-12-17T05:10:00Z", naive_ref)

        ist_ref = datetime(2026, 12, 17, 10, 45, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        with self.assertRaises(TimestampValidationError):
            evaluate_source_freshness("src-a", "2026-12-17T05:10:00Z", ist_ref)

    def test_worst_case_freshness_aggregation(self) -> None:
        self.assertEqual(aggregate_freshness([]), FreshnessStatus.UNKNOWN)
        self.assertEqual(
            aggregate_freshness([FreshnessStatus.FRESH, FreshnessStatus.FRESH]),
            FreshnessStatus.FRESH,
        )
        self.assertEqual(
            aggregate_freshness([FreshnessStatus.FRESH, FreshnessStatus.UNKNOWN]),
            FreshnessStatus.UNKNOWN,
        )
        self.assertEqual(
            aggregate_freshness(
                [FreshnessStatus.FRESH, FreshnessStatus.UNKNOWN, FreshnessStatus.STALE]
            ),
            FreshnessStatus.STALE,
        )


if __name__ == "__main__":
    unittest.main()
