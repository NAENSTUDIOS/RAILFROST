"""Unit tests for ProvenanceEnvelope, OutputAttribution, and engine boundary metadata."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

BACKEND_SRC = Path(__file__).resolve().parents[3] / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.domain.constants import DataMode, EngineName, FreshnessStatus  # noqa: E402
from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.engines import (  # noqa: E402
    EXECUTION_ORDER,
    AlertGateEvaluator,
    FogbridgeEngine,
    FogcastEngine,
    JourneyguardEngine,
    PlatformflowEngine,
    run_coupled_engines,
)
from railfrost.engines.alert_gate import ENGINE_DESCRIPTOR as ALERT_GATE_DESC  # noqa: E402
from railfrost.engines.fogbridge import ENGINE_DESCRIPTOR as FOGBRIDGE_DESC  # noqa: E402
from railfrost.engines.fogcast import ENGINE_DESCRIPTOR as FOGCAST_DESC  # noqa: E402
from railfrost.engines.journeyguard import ENGINE_DESCRIPTOR as JOURNEYGUARD_DESC  # noqa: E402
from railfrost.engines.platformflow import ENGINE_DESCRIPTOR as PLATFORMFLOW_DESC  # noqa: E402
from railfrost.provenance.envelope import OutputAttribution, ProvenanceEnvelope  # noqa: E402


class ProvenanceAndBoundaryTests(unittest.TestCase):
    def test_provenance_envelope_requires_valid_hash_and_limitations(self) -> None:
        valid_hash = "a" * 64
        env = ProvenanceEnvelope.build(
            data_mode=DataMode.ESTIMATED_SIMULATION,
            generated_at="2026-12-17T05:00:00+00:00",
            input_hash=valid_hash,
            freshness_status=FreshnessStatus.FRESH,
            limitations=["Simulated fixture only."],
        )
        self.assertEqual(env.generated_at, "2026-12-17T05:00:00Z")

        with self.assertRaises(ContractValidationError):
            ProvenanceEnvelope.build(
                data_mode=DataMode.SIMULATED,
                generated_at="2026-12-17T05:00:00Z",
                input_hash="short-hash",
                freshness_status=FreshnessStatus.FRESH,
                limitations=["limitation"],
            )

        with self.assertRaises(ContractValidationError):
            ProvenanceEnvelope.build(
                data_mode=DataMode.SIMULATED,
                generated_at="2026-12-17T05:00:00Z",
                input_hash=valid_hash,
                freshness_status=FreshnessStatus.FRESH,
                limitations=[],
            )

    def test_output_attribution_preserves_unknown_source(self) -> None:
        attr = OutputAttribution.default(
            source_id="",
            source_timestamp="UNKNOWN",
            rule_id="RULE_01",
        )
        self.assertEqual(attr.source_id, "UNKNOWN")
        self.assertIsNone(attr.source_timestamp)

    def test_locked_engine_order_and_phase1_pending_flags(self) -> None:
        self.assertEqual(
            EXECUTION_ORDER,
            (
                EngineName.FOGCAST,
                EngineName.FOGBRIDGE,
                EngineName.PLATFORMFLOW,
                EngineName.JOURNEYGUARD,
                EngineName.ALERT_GATE,
            ),
        )
        for desc in (
            FOGCAST_DESC,
            FOGBRIDGE_DESC,
            PLATFORMFLOW_DESC,
            JOURNEYGUARD_DESC,
            ALERT_GATE_DESC,
        ):
            self.assertEqual(desc.engine_version, "2.0.0")
            self.assertTrue(desc.implemented)
        self.assertTrue(callable(run_coupled_engines))
        for proto in (
            FogcastEngine,
            FogbridgeEngine,
            PlatformflowEngine,
            JourneyguardEngine,
            AlertGateEvaluator,
        ):
            self.assertTrue(hasattr(proto, "evaluate"))


if __name__ == "__main__":
    unittest.main()
