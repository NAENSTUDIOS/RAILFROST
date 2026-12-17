"""Pure deterministic orchestrator executing the five coupled modules sequentially."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from railfrost.domain.constants import DataMode, ScenarioLifecycleState
from railfrost.engines.alert_gate.engine import AlertGatePolicyEvaluator
from railfrost.engines.fogbridge.engine import FogbridgeTransferEngine
from railfrost.engines.fogcast.engine import FogcastCorridorEngine
from railfrost.engines.journeyguard.engine import JourneyguardRoutingEngine
from railfrost.engines.platformflow.engine import PlatformflowPressureEngine
from railfrost.provenance.envelope import ProvenanceEnvelope
from railfrost.provenance.freshness import aggregate_freshness, normalize_utc_iso8601
from railfrost.schemas.results import ScenarioBundleResult
from railfrost.schemas.scenario import ScenarioContext


def run_coupled_engines(
    context: ScenarioContext,
    *,
    station_graph: Mapping[str, Any],
    origin_node_id: str,
    destination_node_id: str,
    generated_at: str | None = None,
    propagation_factor: float = 0.85,
    recovery_allowance_minutes: float = 4.0,
    hard_delay_cap_minutes: float = 240.0,
    min_dwell_minutes: int = 2,
    window_minutes: int = 15,
    window_start_utc: str | None = None,
    sns_transport_enabled: bool = False,
) -> ScenarioBundleResult:
    """Execute FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE deterministically."""
    orchestration_ts = normalize_utc_iso8601(generated_at or context.occurred_at)

    fogcast_res = FogcastCorridorEngine().evaluate(
        context,
        propagation_factor=propagation_factor,
        recovery_allowance_minutes=recovery_allowance_minutes,
        hard_delay_cap_minutes=hard_delay_cap_minutes,
        min_dwell_minutes=min_dwell_minutes,
        generated_at=orchestration_ts,
    )
    fogbridge_res = FogbridgeTransferEngine().evaluate(
        context,
        fogcast_result=fogcast_res,
        generated_at=orchestration_ts,
    )
    platformflow_res = PlatformflowPressureEngine().evaluate(
        context,
        fogcast_result=fogcast_res,
        window_minutes=window_minutes,
        window_start_utc=window_start_utc,
        generated_at=orchestration_ts,
    )
    journeyguard_res = JourneyguardRoutingEngine().evaluate(
        context,
        station_graph=station_graph,
        platformflow_result=platformflow_res,
        origin_node_id=origin_node_id,
        destination_node_id=destination_node_id,
        generated_at=orchestration_ts,
    )
    alert_gate_res = AlertGatePolicyEvaluator().evaluate(
        context,
        fogcast_result=fogcast_res,
        fogbridge_result=fogbridge_res,
        platformflow_result=platformflow_res,
        journeyguard_result=journeyguard_res,
        sns_transport_enabled=sns_transport_enabled,
        generated_at=orchestration_ts,
    )

    bundle_freshness = aggregate_freshness(
        [
            fogcast_res.provenance.freshness_status,
            fogbridge_res.provenance.freshness_status,
            platformflow_res.provenance.freshness_status,
            journeyguard_res.provenance.freshness_status,
            alert_gate_res.provenance.freshness_status,
        ]
    )

    deduped_limitations: list[str] = []
    for res in (
        fogcast_res,
        fogbridge_res,
        platformflow_res,
        journeyguard_res,
        alert_gate_res,
    ):
        for item in res.limitations:
            if item not in deduped_limitations:
                deduped_limitations.append(item)

    bundle_provenance = ProvenanceEnvelope.build(
        data_mode=DataMode.ESTIMATED_SIMULATION,
        dataset_version=context.dataset_version,
        engine_bundle_version=context.engine_bundle_version,
        generated_at=orchestration_ts,
        input_hash=context.input_hash,
        freshness_status=bundle_freshness,
        limitations=deduped_limitations,
    )

    return ScenarioBundleResult(
        scenario_id=context.scenario_id,
        state=ScenarioLifecycleState.COMPLETE,
        fogcast=fogcast_res,
        fogbridge=fogbridge_res,
        platformflow=platformflow_res,
        journeyguard=journeyguard_res,
        alert_gate=alert_gate_res,
        provenance=bundle_provenance,
    )
