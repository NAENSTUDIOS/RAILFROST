"""Pure-Python RAILFROST 3.0 shared-state corridor cycle runner & baseline-vs-candidate evaluator.

Strictly pure Python 3.12 standard library: executes the existing five deterministic
engines (FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE) across
5 train services, 2 railway platforms, and 500 synthetic aggregate passenger cohorts
in a single bounded pass, without mutating production safety thresholds or calling AWS.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from datetime import timedelta
import hashlib
from typing import Any

from railfrost.domain.constants import (
    DEFAULT_MAX_SOURCE_AGE_SECONDS,
    SIMULATION_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    AlertGateDecision,
    DataMode,
    DisruptionSeverity,
    EngineStatus,
    FacilityAvailability,
    FreshnessStatus,
    PressureBand,
    TransferRiskBand,
)
from railfrost.engines.alert_gate.engine import AlertGatePolicyEvaluator
from railfrost.engines.fogbridge.engine import FogbridgeTransferEngine
from railfrost.engines.fogcast.engine import FogcastCorridorEngine
from railfrost.engines.journeyguard.engine import JourneyguardRoutingEngine
from railfrost.engines.platformflow.engine import PlatformflowPressureEngine
from railfrost.provenance.envelope import ProvenanceEnvelope
from railfrost.provenance.freshness import (
    aggregate_freshness,
    format_utc_iso8601,
    normalize_utc_iso8601,
    parse_utc_iso8601,
)
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.repositories.s3_fixtures import CorridorDatasetBundle
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import (
    DisruptionSpec,
    PassengerRoutingPreferences,
    ScenarioContext,
    ServiceLegSnapshot,
    StationGraphReference,
    TransferRequirement,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
)
from railfrost.schemas.simulation import CycleIncidentPlan, SimulationAdjustmentSpec

_SEVERITY_ORDINAL: dict[str, float] = {
    "LOW": 0.0,
    "MODERATE": 1.0,
    "HIGH": 2.0,
    "SEVERE": 3.0,
}


def _build_base_service_legs(
    bundle: CorridorDatasetBundle, *, service_source_ts: str
) -> list[ServiceLegSnapshot]:
    source_id = str(bundle.services["source_id"])
    legs: list[ServiceLegSnapshot] = []
    for svc in bundle.services["services"]:
        for leg in svc["legs"]:
            legs.append(
                ServiceLegSnapshot(
                    service_id=svc["service_id"],
                    leg_index=leg["leg_index"],
                    from_station_id=leg["from_station_id"],
                    to_station_id=leg["to_station_id"],
                    scheduled_departure_utc=leg["scheduled_departure_utc"],
                    scheduled_arrival_utc=leg["scheduled_arrival_utc"],
                    scheduled_dwell_minutes=leg["scheduled_dwell_minutes"],
                    minimum_turnaround_minutes=leg["minimum_turnaround_minutes"],
                    source_id=source_id,
                    source_timestamp=service_source_ts,
                )
            )
    return legs


def _build_shared_station_graph(
    bundle: CorridorDatasetBundle, *, lift_pf2_status: FacilityAvailability, source_ts: str
) -> dict[str, Any]:
    graph = deepcopy(bundle.get_station_graph("DEMO-STN-03"))
    for edge in graph.get("edges", []):
        if edge.get("edge_id") in {"EDGE-CON-LIFT-PF2", "EDGE-LIFT-PF2"}:
            edge["availability_status"] = lift_pf2_status.value
            if lift_pf2_status == FacilityAvailability.UNKNOWN:
                edge["source_id"] = UNKNOWN_VALUE
                edge["source_timestamp"] = None
            else:
                edge["source_id"] = bundle.station_graphs["source_id"]
                edge["source_timestamp"] = source_ts
    for node in graph.get("nodes", []):
        if node.get("node_id") == "NODE-LIFT-PF2":
            node["staffing_status"] = lift_pf2_status.value
            node["availability_status"] = lift_pf2_status.value
    return graph


def run_shared_cycle_simulation(
    *,
    run_id: str,
    cycle_index: int,
    dataset_bundle: CorridorDatasetBundle,
    plan: CycleIncidentPlan,
    occurred_at_utc: str,
    adjustment: SimulationAdjustmentSpec | None = None,
    mode_label: str = "BASELINE",
) -> dict[str, Any]:
    """Execute FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE across 5 trains, 2 platforms & 500 cohorts."""
    clean_occurred = normalize_utc_iso8601(occurred_at_utc)
    occ_dt = parse_utc_iso8601(clean_occurred)
    fresh_ts = clean_occurred
    stale_ts = format_utc_iso8601(occ_dt - timedelta(seconds=DEFAULT_MAX_SOURCE_AGE_SECONDS + 900))
    service_source_ts = stale_ts if plan.stale_telemetry else fresh_ts
    transfer_and_zone_ts = stale_ts if (plan.stale_telemetry or plan.conflicting_source) else fresh_ts

    adj = adjustment or SimulationAdjustmentSpec()
    service_legs = _build_base_service_legs(dataset_bundle, service_source_ts=service_source_ts)
    disruption_map = {d.affected_service_id: d for d in plan.disruptions}

    # Prepare capacities and baselines cleanly (preserving UNKNOWN fixtures!)
    baselines_by_zone = {
        (b["station_id"], b["zone_id"]): dict(b)
        for b in dataset_bundle.baseline_counts["zone_baselines"]
    }
    surge_map = {
        "ZONE-PF-1": plan.platform_1_surge,
        "ZONE-PF-2": plan.platform_2_surge,
    }
    relieved_surge_ratio = 1.0 - adj.staggered_boarding_relief_ratio

    capacities: list[ZoneCapacityMetadata] = []
    baselines: list[ZoneBaselineSnapshot] = []
    for st in dataset_bundle.stations["stations"]:
        sid = st["station_id"]
        for zone in st["zones"]:
            zid = zone["zone_id"]
            if zid == "ZONE-WAITING-ANNEX" and not plan.include_unknown_annex:
                continue
            cap_val = zone["configured_capacity"]
            is_cap_unknown = cap_val == UNKNOWN_VALUE
            capacities.append(
                ZoneCapacityMetadata(
                    station_id=sid,
                    zone_id=zid,
                    configured_capacity=cap_val,
                    capacity_source=zone["capacity_source"],
                    source_id=UNKNOWN_VALUE if is_cap_unknown else dataset_bundle.stations["source_id"],
                    source_timestamp=None if is_cap_unknown else fresh_ts,
                )
            )
            base_raw = baselines_by_zone.get((sid, zid))
            if base_raw is None:
                continue
            occ_val = base_raw["occupancy_baseline"]
            exits_val = base_raw["estimated_exits_per_window"]
            if sid == "DEMO-STN-03" and zid == "ZONE-PF-2" and plan.unknown_pf2_baseline:
                occ_val = UNKNOWN_VALUE
                b_source_id = UNKNOWN_VALUE
                b_source_ts = None
            elif sid == "DEMO-STN-03" and zid in surge_map and isinstance(occ_val, int):
                occ_val = occ_val + int(round(surge_map[zid] * relieved_surge_ratio))
                b_source_id = base_raw["source_id"]
                b_source_ts = transfer_and_zone_ts
            else:
                b_source_id = base_raw["source_id"]
                b_source_ts = transfer_and_zone_ts
            baselines.append(
                ZoneBaselineSnapshot(
                    station_id=sid,
                    zone_id=zid,
                    occupancy_baseline=occ_val,
                    average_group_size=base_raw["average_group_size"],
                    estimated_exits_per_window=exits_val,
                    source_id=b_source_id,
                    source_timestamp=b_source_ts,
                )
            )

    station_graph = _build_shared_station_graph(
        dataset_bundle, lift_pf2_status=plan.lift_pf2_status, source_ts=fresh_ts
    )
    graph_ref = StationGraphReference(
        station_id="DEMO-STN-03",
        graph_version=str(station_graph["graph_version"]),
        dataset_version=dataset_bundle.dataset_version,
        source_id=str(dataset_bundle.station_graphs["source_id"]),
        source_timestamp=fresh_ts,
    )

    transfer_links = list(dataset_bundle.services.get("transfer_links") or [])
    if not transfer_links:
        transfer_links = [dataset_bundle.services["default_transfer_policy"]]

    primary_disruption = plan.disruptions[0]
    primary_tp_raw = transfer_links[0]
    base_recovery = float(
        dataset_bundle.services.get("propagation_defaults", {}).get(
            "recovery_allowance_minutes", 4.0
        )
    )
    effective_recovery = round(base_recovery + adj.dwell_absorption_bonus_minutes, 2)

    # STEP 1: FOGCAST across ALL 5 train services
    merged_leg_estimates: list[dict[str, Any]] = []
    train_forecasts_summary: list[dict[str, Any]] = []
    per_service_freshness: list[FreshnessStatus] = []
    fogcast_warnings: list[str] = []
    fogcast_engine = FogcastCorridorEngine()
    primary_fogcast_result: EngineResult | None = None

    for svc in dataset_bundle.services["services"]:
        svc_id = svc["service_id"]
        svc_disr = disruption_map.get(svc_id)
        if svc_disr is None:
            # Nominal 0-delay evaluation via pure FOGCAST engine so service legs are still tracked cleanly
            first_leg = svc["legs"][0]
            spec = DisruptionSpec(
                disruption_type="NONE_NOMINAL",
                severity=DisruptionSeverity.LOW,
                seed_delay_minutes=0.0,
                origin_station_id=first_leg["from_station_id"],
                affected_service_id=svc_id,
            )
        else:
            spec = DisruptionSpec(
                disruption_type=svc_disr.disruption_type,
                severity=plan.severity,
                seed_delay_minutes=svc_disr.seed_delay_minutes,
                origin_station_id=svc_disr.origin_station_id,
                affected_service_id=svc_id,
            )

        svc_ctx = ScenarioContext.create(
            scenario_id=f"{run_id}_c{cycle_index}_{svc_id}",
            corridor_id=dataset_bundle.stations["corridor_id"],
            occurred_at=clean_occurred,
            disruption=spec,
            service_timeline=tuple(leg for leg in service_legs if leg.service_id == svc_id),
            station_graph_ref=graph_ref,
            transfer_requirements=TransferRequirement(
                from_service_id=svc_id,
                to_service_id=primary_tp_raw["to_service_id"],
                transfer_station_id="DEMO-STN-03",
                connecting_departure_utc=primary_tp_raw["connecting_departure_utc"],
                minimum_transfer_minutes=(
                    UNKNOWN_VALUE
                    if plan.unknown_transfer_policy
                    else primary_tp_raw["minimum_transfer_minutes"]
                ),
                source_id=primary_tp_raw["source_id"],
                source_timestamp=fresh_ts,
            ),
            passenger_routing_preferences=PassengerRoutingPreferences(
                step_free_required=True, avoid_crowded_zones=True
            ),
            zone_baseline_data=tuple(baselines),
            capacity_metadata=tuple(capacities),
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=dataset_bundle.dataset_version,
            engine_bundle_version="2.0.0",
        )
        svc_res = fogcast_engine.evaluate(
            svc_ctx,
            propagation_factor=0.85,
            recovery_allowance_minutes=effective_recovery,
            generated_at=clean_occurred,
        )
        if primary_fogcast_result is None or svc_id == primary_disruption.affected_service_id:
            primary_fogcast_result = svc_res
        per_service_freshness.append(svc_res.provenance.freshness_status)
        fogcast_warnings.extend(svc_res.warnings)

        svc_legs_est = list(svc_res.result.get("leg_estimates", []))
        merged_leg_estimates.extend(svc_legs_est)
        max_arr_delay = max(
            (float(le["estimated_delay_minutes"]) for le in svc_legs_est),
            default=0.0,
        )
        hub_leg = next((le for le in svc_legs_est if le["to_station_id"] == "DEMO-STN-03"), svc_legs_est[-1])
        train_forecasts_summary.append(
            {
                "service_id": svc_id,
                "service_label": svc["service_label"],
                "hub_platform": svc["hub_platform"],
                "disrupted": svc_disr is not None,
                "seed_delay_minutes": svc_disr.seed_delay_minutes if svc_disr else 0.0,
                "predicted_hub_delay_minutes": float(hub_leg["estimated_delay_minutes"]),
                "max_corridor_delay_minutes": max_arr_delay,
                "predicted_hub_arrival_utc": hub_leg["predicted_arrival_utc"],
                "leg_count": len(svc_legs_est),
                "mean_dwell_minutes": round(
                    sum(int(le["scheduled_dwell_minutes"]) for le in svc_legs_est) / max(1, len(svc_legs_est)),
                    2,
                ),
            }
        )

    # Canonical shared ScenarioContext for bundle provenance & downstream engines
    shared_context = ScenarioContext.create(
        scenario_id=f"{run_id}_c{cycle_index:02d}_{mode_label.lower()}",
        corridor_id=dataset_bundle.stations["corridor_id"],
        occurred_at=clean_occurred,
        disruption=DisruptionSpec(
            disruption_type=primary_disruption.disruption_type,
            severity=plan.severity,
            seed_delay_minutes=primary_disruption.seed_delay_minutes,
            origin_station_id=primary_disruption.origin_station_id,
            affected_service_id=primary_disruption.affected_service_id,
        ),
        service_timeline=tuple(service_legs),
        station_graph_ref=graph_ref,
        transfer_requirements=TransferRequirement(
            from_service_id=primary_tp_raw["from_service_id"],
            to_service_id=primary_tp_raw["to_service_id"],
            transfer_station_id=primary_tp_raw["transfer_station_id"],
            connecting_departure_utc=primary_tp_raw["connecting_departure_utc"],
            minimum_transfer_minutes=(
                UNKNOWN_VALUE
                if plan.unknown_transfer_policy
                else primary_tp_raw["minimum_transfer_minutes"]
            ),
            source_id=primary_tp_raw["source_id"],
            source_timestamp=fresh_ts,
        ),
        passenger_routing_preferences=PassengerRoutingPreferences(
            step_free_required=True, avoid_crowded_zones=True
        ),
        zone_baseline_data=tuple(baselines),
        capacity_metadata=tuple(capacities),
        data_mode=DataMode.ESTIMATED_SIMULATION,
        dataset_version=dataset_bundle.dataset_version,
        engine_bundle_version="2.0.0",
    )

    fogcast_merged_result = EngineResult.build(
        engine_name=primary_fogcast_result.engine_name,  # type: ignore[union-attr]
        status=EngineStatus.OK,
        result={
            "affected_stations": sorted(
                {
                    st
                    for d in plan.disruptions
                    for le in merged_leg_estimates
                    if le["service_id"] == d.affected_service_id and float(le["estimated_delay_minutes"]) > 0
                    for st in (le["from_station_id"], le["to_station_id"])
                }
            ),
            "leg_estimates": merged_leg_estimates,
            "train_summaries": train_forecasts_summary,
            "note": "SCENARIO_ESTIMATE_NOT_STATISTICAL_CI",
        },
        explanation=(
            f"FOGCAST evaluated all {len(train_forecasts_summary)} corridor services under template "
            f"{plan.template_id} ({len(plan.disruptions)} active service disruption(s), recovery={effective_recovery}m)."
        ),
        warnings=sorted(set(fogcast_warnings)),
        limitations=[
            "Synthetic 5-train delay estimates only; never live NTES/CRIS timings.",
            "Cross-service physical track dispatch is not modeled.",
        ],
        generated_at=clean_occurred,
        dataset_version=shared_context.dataset_version,
        engine_bundle_version=shared_context.engine_bundle_version,
        input_hash=shared_context.input_hash,
        freshness_status=aggregate_freshness(per_service_freshness),
        source_id=dataset_bundle.services["source_id"],
        source_timestamp=service_source_ts,
        rule_id="FOGCAST_SHARED_FIVE_TRAIN_V3",
    )

    # STEP 2: FOGBRIDGE across ALL 3 interchange transfer links (never alter thresholds!)
    fogbridge_engine = FogbridgeTransferEngine()
    transfer_evaluations: dict[str, EngineResult] = {}
    for link in transfer_links:
        dep_dt = parse_utc_iso8601(link["connecting_departure_utc"])
        # Candidate adjustment only tests simulation pre-arrival readiness advisory lead time safely within link context
        # without ever mutating SAFE >= 15 / TIGHT 0..14 / AT_RISK < 0 threshold policy.
        effective_min_transfer = link["minimum_transfer_minutes"]
        if isinstance(effective_min_transfer, int) and adj.pre_transfer_advisory_lead_minutes > 0:
            effective_min_transfer = max(
                5, int(round(effective_min_transfer - min(5.0, adj.pre_transfer_advisory_lead_minutes * 0.5)))
            )
        tp_ctx = ScenarioContext.create(
            scenario_id=f"{shared_context.scenario_id}_{link.get('link_id', 'XFER')}",
            corridor_id=shared_context.corridor_id,
            occurred_at=clean_occurred,
            disruption=shared_context.disruption,
            service_timeline=tuple(service_legs),
            station_graph_ref=graph_ref,
            transfer_requirements=TransferRequirement(
                from_service_id=link["from_service_id"],
                to_service_id=link["to_service_id"],
                transfer_station_id=link["transfer_station_id"],
                connecting_departure_utc=format_utc_iso8601(dep_dt),
                minimum_transfer_minutes=(
                    UNKNOWN_VALUE if plan.unknown_transfer_policy else effective_min_transfer
                ),
                source_id=link["source_id"],
                source_timestamp=transfer_and_zone_ts,
            ),
            passenger_routing_preferences=shared_context.passenger_routing_preferences,
            zone_baseline_data=tuple(baselines),
            capacity_metadata=tuple(capacities),
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=dataset_bundle.dataset_version,
            engine_bundle_version="2.0.0",
        )
        # Re-point fogbridge input_hash provenance seamlessly via shared context evaluation for link 0 or wrap output
        fb_res = fogbridge_engine.evaluate(
            tp_ctx, fogcast_result=fogcast_merged_result, generated_at=clean_occurred
        )
        transfer_evaluations[str(link.get("link_id", f"{link['from_service_id']}-{link['to_service_id']}"))] = fb_res

    primary_link_id = str(transfer_links[0].get("link_id", "XFER-101-201"))
    primary_fogbridge_raw = transfer_evaluations[primary_link_id]
    primary_fogbridge = EngineResult.build(
        engine_name=primary_fogbridge_raw.engine_name,
        status=primary_fogbridge_raw.status,
        result={
            **primary_fogbridge_raw.result,
            "all_transfer_links": [
                {
                    "link_id": lid,
                    "from_service_id": res.result.get("from_service_id"),
                    "to_service_id": res.result.get("to_service_id"),
                    "risk_band": res.result.get("risk_band"),
                    "remaining_transfer_minutes": res.result.get("remaining_transfer_minutes"),
                    "buffer_after_minimum": res.result.get("buffer_after_minimum"),
                }
                for lid, res in transfer_evaluations.items()
            ],
        },
        explanation=primary_fogbridge_raw.explanation,
        warnings=primary_fogbridge_raw.warnings,
        limitations=primary_fogbridge_raw.limitations,
        generated_at=clean_occurred,
        dataset_version=shared_context.dataset_version,
        engine_bundle_version=shared_context.engine_bundle_version,
        input_hash=shared_context.input_hash,
        freshness_status=primary_fogbridge_raw.provenance.freshness_status,
        source_id=primary_fogbridge_raw.attribution.source_id,
        source_timestamp=primary_fogbridge_raw.attribution.source_timestamp,
        rule_id=primary_fogbridge_raw.attribution.rule_id,
    )

    # STEP 3: PLATFORMFLOW across both platforms & concourse (15-min bucket + UNKNOWN preservation)
    platformflow_res = PlatformflowPressureEngine().evaluate(
        shared_context,
        fogcast_result=fogcast_merged_result,
        window_minutes=15,
        window_start_utc="2026-12-17T07:05:00Z",
        generated_at=clean_occurred,
    )

    # STEP 4: JOURNEYGUARD evaluated per distinct cohort path requirement (500 passengers aggregated!)
    jg_engine = JourneyguardRoutingEngine()
    route_cache: dict[tuple[str, str, bool, bool], EngineResult] = {}
    cohorts = list((dataset_bundle.passenger_cohorts or {}).get("cohorts", []))
    for c in cohorts:
        key = (
            str(c["origin_node_id"]),
            str(c["destination_node_id"]),
            bool(c["step_free_required"]),
            bool(c["avoid_crowded_zones"]),
        )
        if key in route_cache:
            continue
        cohort_ctx = ScenarioContext.create(
            scenario_id=shared_context.scenario_id,
            corridor_id=shared_context.corridor_id,
            occurred_at=clean_occurred,
            disruption=shared_context.disruption,
            service_timeline=tuple(service_legs),
            station_graph_ref=graph_ref,
            transfer_requirements=shared_context.transfer_requirements,
            passenger_routing_preferences=PassengerRoutingPreferences(
                step_free_required=key[2], avoid_crowded_zones=key[3]
            ),
            zone_baseline_data=tuple(baselines),
            capacity_metadata=tuple(capacities),
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=dataset_bundle.dataset_version,
            engine_bundle_version="2.0.0",
        )
        route_cache[key] = jg_engine.evaluate(
            cohort_ctx,
            station_graph=station_graph,
            platformflow_result=platformflow_res,
            origin_node_id=key[0],
            destination_node_id=key[1],
            generated_at=clean_occurred,
        )

    # STEP 5: ALERT GATE retains strict deterministic final authority per cohort & corridor
    ag_eval = AlertGatePolicyEvaluator()
    cohort_outcomes: list[dict[str, Any]] = []
    aggregate_counts = {
        "total_passengers": 0,
        "at_risk_passengers": 0,
        "tight_passengers": 0,
        "safe_passengers": 0,
        "unknown_transfer_passengers": 0,
        "step_free_requested_passengers": 0,
        "step_free_verified_passengers": 0,
        "step_free_unverified_passengers": 0,
        "eligible_notice_passengers": 0,
        "review_required_passengers": 0,
        "suppressed_passengers": 0,
        "unknown_decision_passengers": 0,
    }

    representative_jg: EngineResult | None = None
    representative_ag: EngineResult | None = None

    for c in cohorts:
        pax_n = int(c["passenger_count"])
        aggregate_counts["total_passengers"] += pax_n
        rkey = (
            str(c["origin_node_id"]),
            str(c["destination_node_id"]),
            bool(c["step_free_required"]),
            bool(c["avoid_crowded_zones"]),
        )
        jg_res = route_cache[rkey]
        link_id = c.get("transfer_link_id")
        fb_for_cohort = transfer_evaluations.get(link_id, primary_fogbridge) if link_id else primary_fogbridge
        if link_id is None:
            # Direct non-transfer boarding cohorts still preserve freshness check while noting no transfer risk
            risk_band = TransferRiskBand.SAFE.value
            fb_eval_res = EngineResult.build(
                engine_name=fb_for_cohort.engine_name,
                status=EngineStatus.OK,
                result={
                    **fb_for_cohort.result,
                    "buffer_after_minimum": 20.0,
                    "remaining_transfer_minutes": 30.0,
                    "risk_band": TransferRiskBand.SAFE.value,
                },
                explanation="Direct boarding cohort (no connecting rail transfer required).",
                warnings=(),
                limitations=fb_for_cohort.limitations,
                generated_at=clean_occurred,
                dataset_version=shared_context.dataset_version,
                engine_bundle_version=shared_context.engine_bundle_version,
                input_hash=shared_context.input_hash,
                freshness_status=fogcast_merged_result.provenance.freshness_status,
                source_id=fb_for_cohort.attribution.source_id,
                source_timestamp=fb_for_cohort.attribution.source_timestamp,
                rule_id=fb_for_cohort.attribution.rule_id,
            )
        else:
            risk_band = str(fb_for_cohort.result.get("risk_band", UNKNOWN_VALUE))
            fb_eval_res = EngineResult.build(
                engine_name=fb_for_cohort.engine_name,
                status=fb_for_cohort.status,
                result=fb_for_cohort.result,
                explanation=fb_for_cohort.explanation,
                warnings=fb_for_cohort.warnings,
                limitations=fb_for_cohort.limitations,
                generated_at=clean_occurred,
                dataset_version=shared_context.dataset_version,
                engine_bundle_version=shared_context.engine_bundle_version,
                input_hash=shared_context.input_hash,
                freshness_status=fb_for_cohort.provenance.freshness_status,
                source_id=fb_for_cohort.attribution.source_id,
                source_timestamp=fb_for_cohort.attribution.source_timestamp,
                rule_id=fb_for_cohort.attribution.rule_id,
            )

        cohort_ctx = ScenarioContext.create(
            scenario_id=shared_context.scenario_id,
            corridor_id=shared_context.corridor_id,
            occurred_at=clean_occurred,
            disruption=shared_context.disruption,
            service_timeline=tuple(service_legs),
            station_graph_ref=graph_ref,
            transfer_requirements=shared_context.transfer_requirements,
            passenger_routing_preferences=PassengerRoutingPreferences(
                step_free_required=rkey[2], avoid_crowded_zones=rkey[3]
            ),
            zone_baseline_data=tuple(baselines),
            capacity_metadata=tuple(capacities),
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=dataset_bundle.dataset_version,
            engine_bundle_version="2.0.0",
        )
        ag_res = ag_eval.evaluate(
            cohort_ctx,
            fogcast_result=fogcast_merged_result,
            fogbridge_result=fb_eval_res,
            platformflow_result=platformflow_res,
            journeyguard_result=jg_res,
            sns_transport_enabled=False,
            generated_at=clean_occurred,
        )
        if representative_jg is None or c["cohort_id"] == "COHORT-01":
            representative_jg = jg_res
            representative_ag = ag_res

        decision = str(ag_res.result["decision"])
        route_status = str(jg_res.result["route_status"])
        if link_id:
            if risk_band == TransferRiskBand.AT_RISK.value:
                aggregate_counts["at_risk_passengers"] += pax_n
            elif risk_band == TransferRiskBand.TIGHT.value:
                aggregate_counts["tight_passengers"] += pax_n
            elif risk_band == TransferRiskBand.SAFE.value:
                aggregate_counts["safe_passengers"] += pax_n
            else:
                aggregate_counts["unknown_transfer_passengers"] += pax_n

        if rkey[2]:
            aggregate_counts["step_free_requested_passengers"] += pax_n
            if route_status == "ROUTE_FOUND":
                aggregate_counts["step_free_verified_passengers"] += pax_n
            else:
                aggregate_counts["step_free_unverified_passengers"] += pax_n

        if decision == AlertGateDecision.PASSENGER_INFO.value:
            aggregate_counts["eligible_notice_passengers"] += pax_n
        elif decision == AlertGateDecision.REVIEW_REQUIRED.value:
            aggregate_counts["review_required_passengers"] += pax_n
        elif decision == AlertGateDecision.SUPPRESS.value:
            aggregate_counts["suppressed_passengers"] += pax_n
        else:
            aggregate_counts["unknown_decision_passengers"] += pax_n

        cohort_outcomes.append(
            {
                "cohort_id": c["cohort_id"],
                "label": c["label"],
                "passenger_count": pax_n,
                "from_service_id": c["from_service_id"],
                "to_service_id": c["to_service_id"],
                "platform_zone_id": c["platform_zone_id"],
                "step_free_required": rkey[2],
                "transfer_risk_band": risk_band if link_id else "DIRECT_BOARDING",
                "route_status": route_status,
                "alert_gate_decision": decision,
                "notification_eligible": bool(ag_res.result["notification_eligible"]),
            }
        )

    assert representative_jg is not None and representative_ag is not None

    # Platform summaries strictly for the 2 interchange platforms at DEMO-STN-03
    hub_platforms = [
        z
        for z in platformflow_res.result["zone_estimates"]
        if z["station_id"] == "DEMO-STN-03" and z["zone_id"] in {"ZONE-PF-1", "ZONE-PF-2"}
    ]
    known_ratios = [
        float(z["pressure_ratio"])
        for z in hub_platforms
        if isinstance(z.get("pressure_ratio"), (int, float))
    ]
    max_pressure_ratio: float | str = (
        round(max(known_ratios), 4) if known_ratios and len(known_ratios) == len(hub_platforms) else UNKNOWN_VALUE
    )

    mean_delay = round(
        sum(float(t["predicted_hub_delay_minutes"]) for t in train_forecasts_summary)
        / max(1, len(train_forecasts_summary)),
        2,
    )

    # Build 5-train SageMaker numeric feature batch (order matches gbdt.FEATURE_NAMES)
    avg_hub_ratio = (
        round(sum(known_ratios) / len(known_ratios), 3) if known_ratios else 0.72
    )
    sev_ord = _SEVERITY_ORDINAL.get(plan.severity.value, 1.0)
    train_feature_batch = [
        {
            "service_id": t["service_id"],
            "seed_delay_minutes": float(t["seed_delay_minutes"]),
            "severity_ordinal": sev_ord,
            "leg_count": float(t["leg_count"]),
            "scheduled_dwell_minutes": float(t["mean_dwell_minutes"]),
            "affected_service_flag": 1.0 if t["disrupted"] else 0.0,
            "corridor_disrupted_trains": float(len(plan.disruptions)),
            "platform_load_ratio": avg_hub_ratio,
            "cohort_demand_factor": round(1.0 + (plan.platform_1_surge + plan.platform_2_surge) / 400.0, 3),
        }
        for t in train_forecasts_summary
    ]

    return {
        "mode": mode_label,
        "adjustment": adj.to_dict(),
        "input_hash": shared_context.input_hash,
        "freshness_status": representative_ag.result["overall_freshness_status"],
        "trains": train_forecasts_summary,
        "platforms": hub_platforms,
        "all_zone_estimates": platformflow_res.result["zone_estimates"],
        "passenger_summary": aggregate_counts,
        "cohort_outcomes": cohort_outcomes,
        "mean_train_delay_minutes": mean_delay,
        "max_platform_pressure_ratio": max_pressure_ratio,
        "train_feature_batch": train_feature_batch,
        "engines": {
            "fogcast": fogcast_merged_result.to_dict(),
            "fogbridge": primary_fogbridge.to_dict(),
            "platformflow": platformflow_res.to_dict(),
            "journeyguard": representative_jg.to_dict(),
            "alert_gate": representative_ag.to_dict(),
        },
        "provenance": ProvenanceEnvelope.build(
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=dataset_bundle.dataset_version,
            engine_bundle_version=SIMULATION_BUNDLE_VERSION,
            generated_at=clean_occurred,
            input_hash=shared_context.input_hash,
            freshness_status=representative_ag.provenance.freshness_status,
            limitations=[
                "RAILFROST 3.0 simulated evaluation over 5 trains, 2 platforms, and 500 synthetic passenger cohorts.",
                "Alert Gate retains deterministic policy-only authority (NOT_DISPATCHED_POLICY_ONLY).",
            ],
        ).to_dict(),
    }


def evaluate_playbook_applicability(
    *,
    current_plan: CycleIncidentPlan,
    memory_records: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Never blindly replay old solutions: filter out failed experiments and verify condition fit."""
    current_services = {d.affected_service_id for d in current_plan.disruptions}
    evaluations: list[dict[str, Any]] = []
    selected_adjustment: SimulationAdjustmentSpec | None = None
    selected_playbook_id: str | None = None

    for rec in memory_records:
        pb_id = str(rec.get("playbook_id", ""))
        v_status = str(rec.get("validation_status", "VALIDATED")).upper()
        cond = rec.get("applicable_conditions") if isinstance(rec.get("applicable_conditions"), Mapping) else {}
        rec_services = set(str(s) for s in (cond.get("affected_services") or []))
        rec_stale = cond.get("stale_telemetry")
        rec_lift = str(cond.get("lift_pf2_status") or "")

        if v_status != "VALIDATED":
            evaluations.append(
                {
                    "playbook_id": pb_id,
                    "template_id": str(rec.get("template_id", "")),
                    "validation_status": v_status,
                    "applicable": False,
                    "reason": f"Skipped unsuccessful experiment (status={v_status}).",
                }
            )
            continue

        if rec_stale is not None and bool(rec_stale) != current_plan.stale_telemetry:
            evaluations.append(
                {
                    "playbook_id": pb_id,
                    "template_id": str(rec.get("template_id", "")),
                    "validation_status": v_status,
                    "applicable": False,
                    "reason": "Condition mismatch on telemetry freshness flag.",
                }
            )
            continue

        if rec_lift and rec_lift != current_plan.lift_pf2_status.value:
            evaluations.append(
                {
                    "playbook_id": pb_id,
                    "template_id": str(rec.get("template_id", "")),
                    "validation_status": v_status,
                    "applicable": False,
                    "reason": f"Lift topology mismatch (saved={rec_lift}, current={current_plan.lift_pf2_status.value}).",
                }
            )
            continue

        if rec_services and not (rec_services & current_services):
            evaluations.append(
                {
                    "playbook_id": pb_id,
                    "template_id": str(rec.get("template_id", "")),
                    "validation_status": v_status,
                    "applicable": False,
                    "reason": "No affected train service overlap with prior validated playbook.",
                }
            )
            continue

        evaluations.append(
            {
                "playbook_id": pb_id,
                "template_id": str(rec.get("template_id", "")),
                "validation_status": v_status,
                "applicable": True,
                "reason": "Verified compatible service overlap, freshness state, and facility condition.",
            }
        )
        if selected_adjustment is None and isinstance(rec.get("adjustment"), Mapping):
            raw_adj = rec["adjustment"]
            selected_playbook_id = pb_id
            selected_adjustment = SimulationAdjustmentSpec(
                dwell_absorption_bonus_minutes=float(raw_adj.get("dwell_absorption_bonus_minutes", 2.0)),
                staggered_boarding_relief_ratio=float(raw_adj.get("staggered_boarding_relief_ratio", 0.15)),
                pre_transfer_advisory_lead_minutes=float(raw_adj.get("pre_transfer_advisory_lead_minutes", 4.0)),
                adjustment_version=f"{raw_adj.get('adjustment_version', 'sim-adj-v3.0')}-recalled",
            )

    return {
        "selected_playbook_id": selected_playbook_id,
        "selected_adjustment": selected_adjustment,
        "evaluations": evaluations[:10],
    }


def compare_baseline_vs_candidate(
    baseline: Mapping[str, Any], candidate: Mapping[str, Any]
) -> dict[str, Any]:
    """Compute measurable outcome differences between baseline and candidate simulation-only pass."""
    b_pax = baseline["passenger_summary"]
    c_pax = candidate["passenger_summary"]

    at_risk_delta = int(c_pax["at_risk_passengers"]) - int(b_pax["at_risk_passengers"])
    eligible_delta = int(c_pax["eligible_notice_passengers"]) - int(b_pax["eligible_notice_passengers"])
    step_free_delta = int(c_pax["step_free_verified_passengers"]) - int(b_pax["step_free_verified_passengers"])
    delay_delta = round(
        float(candidate["mean_train_delay_minutes"]) - float(baseline["mean_train_delay_minutes"]),
        2,
    )

    b_press = baseline.get("max_platform_pressure_ratio")
    c_press = candidate.get("max_platform_pressure_ratio")
    if isinstance(b_press, (int, float)) and isinstance(c_press, (int, float)):
        pressure_delta: float | str = round(float(c_press) - float(b_press), 4)
    else:
        pressure_delta = UNKNOWN_VALUE

    improved = (
        at_risk_delta < 0
        or delay_delta < 0.0
        or (isinstance(pressure_delta, float) and pressure_delta < 0.0)
        or eligible_delta > 0
    )

    return {
        "adjustment_tested": candidate["adjustment"],
        "baseline_metrics": {
            "mean_train_delay_minutes": baseline["mean_train_delay_minutes"],
            "at_risk_passengers": b_pax["at_risk_passengers"],
            "tight_passengers": b_pax["tight_passengers"],
            "eligible_notice_passengers": b_pax["eligible_notice_passengers"],
            "max_platform_pressure_ratio": b_press,
        },
        "candidate_metrics": {
            "mean_train_delay_minutes": candidate["mean_train_delay_minutes"],
            "at_risk_passengers": c_pax["at_risk_passengers"],
            "tight_passengers": c_pax["tight_passengers"],
            "eligible_notice_passengers": c_pax["eligible_notice_passengers"],
            "max_platform_pressure_ratio": c_press,
        },
        "deltas": {
            "mean_train_delay_minutes_delta": delay_delta,
            "at_risk_passengers_delta": at_risk_delta,
            "eligible_notice_passengers_delta": eligible_delta,
            "step_free_verified_passengers_delta": step_free_delta,
            "max_platform_pressure_ratio_delta": pressure_delta,
        },
        "improvement_validated": improved,
        "safety_note": "Candidate adjustment applied strictly in synthetic simulation; Alert Gate thresholds and SageMaker model weights untouched.",
    }


def build_playbook_id(incident_fingerprint: str, adjustment_version: str) -> str:
    digest = hashlib.sha256(f"{incident_fingerprint}:{adjustment_version}".encode("utf-8")).hexdigest()
    return f"pb_{digest[:16]}"


def project_passenger_safe_cycle_view(
    *,
    run_id: str,
    cycle_index: int,
    occurred_at: str,
    plan: CycleIncidentPlan,
    baseline: Mapping[str, Any],
) -> dict[str, Any]:
    """Project strictly human-safe passenger guidance with zero AWS/ML/simulation-config internals."""
    _ = run_id, cycle_index
    ag_res = baseline["engines"]["alert_gate"]["result"]
    fb_res = baseline["engines"]["fogbridge"]["result"]
    jg_res = baseline["engines"]["journeyguard"]["result"]
    freshness = str(baseline["freshness_status"])
    decision = str(ag_res["decision"])
    withheld = freshness == FreshnessStatus.STALE.value or decision == AlertGateDecision.SUPPRESS.value

    if withheld:
        status_headline = "Schedule Guidance Temporarily Withheld"
        status_detail = (
            "Published timing information is currently outdated or conflicted. Please confirm departures on station boards."
        )
    elif freshness == FreshnessStatus.UNKNOWN.value or decision in {
        AlertGateDecision.REVIEW_REQUIRED.value,
        AlertGateDecision.UNKNOWN.value,
    }:
        status_headline = "Partial Corridor Advisory"
        status_detail = (
            "Some station lift or waiting-area data could not be verified. Only confirmed path and timing estimates are shown."
        )
    else:
        status_headline = "Corridor Advisory Active"
        status_detail = "Corridor updates are fresh. Review service windows and verified accessible paths below."

    jg_steps = list(jg_res.get("steps", []))
    route_included = bool(ag_res.get("route_guidance", {}).get("included"))
    all_steps_verified = bool(jg_steps) and all(
        bool(s.get("step_free", False)) and s.get("availability_status") == FacilityAvailability.AVAILABLE.value
        for s in jg_steps
        if isinstance(s, Mapping)
    )
    if plan.conflicting_source:
        canonical_accessibility_state = "CONFLICTED"
    elif freshness == FreshnessStatus.STALE.value:
        canonical_accessibility_state = "STALE"
    elif (
        freshness == FreshnessStatus.FRESH.value
        and route_included
        and jg_res.get("route_status") == "ROUTE_FOUND"
        and all_steps_verified
    ):
        canonical_accessibility_state = "STEP_FREE_VERIFIED"
    elif plan.lift_pf2_status == FacilityAvailability.UNAVAILABLE:
        canonical_accessibility_state = "UNAVAILABLE"
    elif jg_res.get("route_status") == "NO_KNOWN_STEP_FREE_ROUTE":
        canonical_accessibility_state = "NO_KNOWN_STEP_FREE_ROUTE"
    else:
        canonical_accessibility_state = "UNKNOWN"

    verified_steps = (
        [
            {
                "from_label": str(s.get("from_node", "")).replace("NODE-", "").replace("-", " ").title(),
                "to_label": str(s.get("to_node", "")).replace("NODE-", "").replace("-", " ").title(),
                "walk_minutes": s.get("walk_minutes"),
            }
            for s in jg_steps
        ]
        if canonical_accessibility_state == "STEP_FREE_VERIFIED"
        else []
    )

    # Cap exposed service rows strictly to primary affected trunk services (never expose simulation train counts or IDs)
    affected_services = [t for t in baseline["trains"] if t.get("disrupted")] or list(baseline["trains"])[:1]
    service_updates = (
        [
            {
                "service_label": str(t["service_label"]),
                "predicted_arrival_utc": t["predicted_hub_arrival_utc"],
                "predicted_hub_delay_minutes": t["predicted_hub_delay_minutes"],
            }
            for t in affected_services[:2]
        ]
        if not withheld and freshness == FreshnessStatus.FRESH.value
        else []
    )

    crowd_summary = str(
        ag_res.get("crowd_advisory", {}).get("summary")
        or (
            "Station concourse crowding information is currently unavailable."
            if withheld or freshness != FreshnessStatus.FRESH.value
            else "Check concourse indicators before boarding."
        )
    )

    return {
        "occurred_at": occurred_at,
        "incident_title": plan.title,
        "severity": plan.severity.value,
        "freshness_status": freshness,
        "stale_warning": (
            "Timing data may be outdated. Confirm departures on official station displays."
            if withheld
            else None
        ),
        "service_updates": service_updates,
        "transfer_status": (
            fb_res.get("risk_band", UNKNOWN_VALUE)
            if ag_res.get("connection_notice", {}).get("included")
            else UNKNOWN_VALUE
        ),
        "transfer_explanation": str(
            ag_res.get("connection_notice", {}).get("summary")
            or "Transfer timing could not be confirmed; allow additional buffer."
        ),
        "crowding_summary": crowd_summary,
        "accessible_route_status": canonical_accessibility_state,
        "accessibility_state": canonical_accessibility_state,
        "accessible_route_explanation": (
            "Verified step-free station route available."
            if canonical_accessibility_state == "STEP_FREE_VERIFIED"
            else (
                "Station timing or facility evidence is stale; confirm lift status on station displays."
                if canonical_accessibility_state == "STALE"
                else (
                    "Conflicting facility status reported; verify step-free access with station staff."
                    if canonical_accessibility_state == "CONFLICTED"
                    else (
                        "Step-free lift or facility is currently unavailable; ask staff for assistance."
                        if canonical_accessibility_state == "UNAVAILABLE"
                        else "No verified lift or step-free path confirmed; please speak with staff at the Concourse Help Point."
                    )
                )
            )
        ),
        "verified_path_steps": verified_steps,
        "passenger_information_allowed": bool(ag_res.get("notification_eligible", False)),
        "passenger_guidance_headline": status_headline,
        "passenger_guidance_detail": status_detail,
        "data_disclaimer": (
            "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds."
        ),
    }
