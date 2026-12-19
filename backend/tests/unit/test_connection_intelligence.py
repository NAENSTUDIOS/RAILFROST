from __future__ import annotations

import unittest

from railfrost.network.models import InterchangeConnection
from railfrost.network.connection_intelligence import (
    assess_interchange_connection,
    resolve_synthetic_transfer_policy,
)


class ConnectionIntelligenceTests(unittest.TestCase):
    def make_interchange(self, walking_status="VERIFIED"):
        return InterchangeConnection(
            connection_id="connection-001",
            from_station_id="station-a",
            to_station_id="station-b",
            minimum_transfer_minutes=5,
            walking_path_status=walking_status,
            walking_distance_meters=450.0,
            evidence_ref=(
                "SYNTHETIC_INTERCHANGE_EVIDENCE_001"
                if walking_status == "VERIFIED" else None
            ),
        )

    def assess(self, **overrides):
        arguments = {
            "predicted_arrival_utc": "2026-12-20T07:00:00Z",
            "connecting_departure_utc": "2026-12-20T07:35:00Z",
            "arrival_uncertainty_minutes": 3,
            "departure_uncertainty_minutes": 2,
            "timing_status": "VERIFIED",
            "freshness_status": "FRESH",
            "timing_evidence_ref": "SYNTHETIC_TIMING_EVIDENCE_001",
        }
        arguments.update(overrides)
        return assess_interchange_connection(
            self.make_interchange(), **arguments
        )

    def test_verified_connection_uses_conservative_margin(self):
        result = self.assess()
        self.assertEqual(result["status"], "VERIFIED")
        self.assertEqual(result["available_transfer_minutes"], 35.0)
        self.assertEqual(result["conservative_transfer_minutes"], 30.0)
        self.assertEqual(result["transfer_margin_minutes"], 25.0)
        self.assertEqual(result["risk_band"], "SAFE")
        self.assertEqual(result["reason_codes"], [])

    def test_tight_connection_is_not_reported_safe(self):
        result = self.assess(
            connecting_departure_utc="2026-12-20T07:20:00Z"
        )
        self.assertEqual(result["status"], "VERIFIED")
        self.assertEqual(result["transfer_margin_minutes"], 10.0)
        self.assertEqual(result["risk_band"], "TIGHT")

    def test_negative_conservative_margin_is_at_risk(self):
        result = self.assess(
            connecting_departure_utc="2026-12-20T07:08:00Z"
        )
        self.assertEqual(result["transfer_margin_minutes"], -2.0)
        self.assertEqual(result["risk_band"], "AT_RISK")

    def test_unverified_walking_path_remains_unverified(self):
        result = assess_interchange_connection(
            self.make_interchange("UNVERIFIED"),
            predicted_arrival_utc="2026-12-20T07:00:00Z",
            connecting_departure_utc="2026-12-20T07:35:00Z",
            arrival_uncertainty_minutes=0,
            departure_uncertainty_minutes=0,
            timing_status="VERIFIED",
            freshness_status="FRESH",
            timing_evidence_ref="SYNTHETIC_TIMING_EVIDENCE_001",
        )
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIsNone(result["transfer_margin_minutes"])

    def test_stale_timing_never_produces_a_verified_margin(self):
        result = self.assess(freshness_status="STALE")
        self.assertEqual(result["status"], "STALE")
        self.assertIsNone(result["transfer_margin_minutes"])

    def test_missing_timing_returns_unknown(self):
        result = self.assess(predicted_arrival_utc=None)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(
            result["reason_codes"], ["MISSING_OR_INVALID_TIME"]
        )
        self.assertIsNone(result["transfer_margin_minutes"])

    def test_missing_uncertainty_returns_unknown(self):
        result = self.assess(arrival_uncertainty_minutes=None)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(
            result["reason_codes"],
            ["TIMING_UNCERTAINTY_MISSING_OR_INVALID"],
        )

    def test_naive_timestamp_returns_unknown(self):
        result = self.assess(
            predicted_arrival_utc="2026-12-20T07:00:00"
        )
        self.assertEqual(result["status"], "UNKNOWN")

    def test_missing_timing_evidence_returns_unknown(self):
        result = self.assess(timing_evidence_ref=None)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(
            result["reason_codes"], ["TIMING_EVIDENCE_MISSING"]
        )


    def test_resolves_exact_synthetic_service_pair_and_station(self):
        document = {
            "data_mode": "DEMO_DATA",
            "source_id": "demo-corridor-v1-services",
            "source_timestamp": "2026-12-17T03:00:00Z",
            "default_transfer_policy": {
                "from_service_id": "DEMO-SVC-101",
                "to_service_id": "DEMO-SVC-201",
                "transfer_station_id": "DEMO-STN-03",
                "connecting_departure_utc": "2026-12-17T07:40:00Z",
                "minimum_transfer_minutes": 15,
                "source_id": "demo-corridor-v1-services",
                "source_timestamp": "2026-12-17T03:00:00Z",
            },
        }
        result = resolve_synthetic_transfer_policy(
            document,
            from_service_id="DEMO-SVC-101",
            to_service_id="DEMO-SVC-201",
            transfer_station_id="DEMO-STN-03",
        )
        self.assertEqual(result["status"], "SCHEDULED")
        self.assertEqual(result["minimum_transfer_minutes"], 15)
        self.assertEqual(result["data_mode"], "SYNTHETIC")
        self.assertEqual(result["feasibility_status"], "UNKNOWN")

    def test_does_not_apply_policy_to_another_service_or_station(self):
        document = {
            "data_mode": "DEMO_DATA",
            "default_transfer_policy": {
                "from_service_id": "DEMO-SVC-101",
                "to_service_id": "DEMO-SVC-201",
                "transfer_station_id": "DEMO-STN-03",
                "connecting_departure_utc": "2026-12-17T07:40:00Z",
                "minimum_transfer_minutes": 15,
                "source_id": "demo-corridor-v1-services",
                "source_timestamp": "2026-12-17T03:00:00Z",
            },
        }
        result = resolve_synthetic_transfer_policy(
            document,
            from_service_id="DEMO-SVC-101",
            to_service_id="DEMO-SVC-901",
            transfer_station_id="DEMO-STN-03",
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result.get("minimum_transfer_minutes"))

    def test_policy_for_another_service_date_is_not_applied(self):
        document = {
            "data_mode": "DEMO_DATA",
            "source_id": "demo-corridor-v1-services",
            "source_timestamp": "2026-12-17T03:00:00Z",
            "default_transfer_policy": {
                "from_service_id": "DEMO-SVC-101",
                "to_service_id": "DEMO-SVC-201",
                "transfer_station_id": "DEMO-STN-03",
                "connecting_departure_utc": "2026-12-17T07:40:00Z",
                "minimum_transfer_minutes": 15,
                "source_id": "demo-corridor-v1-services",
                "source_timestamp": "2026-12-17T03:00:00Z",
            },
        }
        result = resolve_synthetic_transfer_policy(
            document,
            from_service_id="DEMO-SVC-101",
            to_service_id="DEMO-SVC-201",
            transfer_station_id="DEMO-STN-03",
            service_date="2026-12-20",
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(
            result["reason_codes"],
            ["TRANSFER_POLICY_SERVICE_DATE_MISMATCH"],
        )

    def test_rejects_non_synthetic_policy_document(self):
        document = {
            "data_mode": "LIVE",
            "default_transfer_policy": {
                "from_service_id": "DEMO-SVC-101",
                "to_service_id": "DEMO-SVC-201",
                "transfer_station_id": "DEMO-STN-03",
                "connecting_departure_utc": "2026-12-17T07:40:00Z",
                "minimum_transfer_minutes": 15,
                "source_id": "demo-corridor-v1-services",
                "source_timestamp": "2026-12-17T03:00:00Z",
            },
        }
        result = resolve_synthetic_transfer_policy(
            document,
            from_service_id="DEMO-SVC-101",
            to_service_id="DEMO-SVC-201",
            transfer_station_id="DEMO-STN-03",
        )
        self.assertEqual(result["status"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
