"""JOURNEYGUARD — Pure deterministic accessibility-aware station routing engine."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
import heapq
import math
from typing import Any

from railfrost.domain.constants import (
    ENGINE_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    DataMode,
    EngineName,
    EngineStatus,
    FacilityAvailability,
    FreshnessStatus,
    PressureBand,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.engines.base import build_engine_descriptor
from railfrost.provenance.freshness import aggregate_freshness, normalize_utc_iso8601
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import ScenarioContext

JOURNEYGUARD_RULE_ID = "JOURNEYGUARD_ACCESSIBLE_ROUTING_V2"
ENGINE_DESCRIPTOR = build_engine_descriptor(
    EngineName.JOURNEYGUARD, JOURNEYGUARD_RULE_ID, implemented=True
)

CROWD_PREFERENCE_WEIGHTS: dict[str, float] = {
    PressureBand.NORMAL.value: 0.0,
    PressureBand.BUSY.value: 1.0,
    PressureBand.HIGH.value: 3.0,
    PressureBand.CRITICAL.value: 6.0,
    PressureBand.UNKNOWN.value: 0.5,
}
PENALTY_NOTE = (
    "Crowd-pressure penalties are uncalibrated prototype preference weights, not measured walking minutes."
)


def _lookup_source_freshness(
    context: ScenarioContext, source_id: str, source_timestamp: str | None
) -> FreshnessStatus:
    for rec in context.source_freshness_metadata:
        if rec.source_id == source_id and rec.source_timestamp == source_timestamp:
            return rec.freshness_status
    return FreshnessStatus.UNKNOWN


def _validate_non_negative_number(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(
            "INVALID_STATION_GRAPH",
            f"Graph edge '{field_name}' must be a finite non-negative number.",
        )
    numeric = float(value)
    if not math.isfinite(numeric) or numeric < 0.0:
        raise ContractValidationError(
            "INVALID_STATION_GRAPH",
            f"Graph edge '{field_name}' cannot be negative, NaN, or infinite.",
        )
    return numeric


class JourneyguardRoutingEngine:
    """Step 4 pure-Python deterministic Dijkstra accessibility-aware router."""

    descriptor = ENGINE_DESCRIPTOR

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        station_graph: Mapping[str, Any],
        platformflow_result: EngineResult,
        origin_node_id: str,
        destination_node_id: str,
        generated_at: str | None = None,
    ) -> EngineResult:
        """Compute deterministic station path enforcing accessibility constraints strictly before crowd preferences."""
        output_ts = normalize_utc_iso8601(generated_at or context.occurred_at)
        if not isinstance(station_graph, Mapping):
            raise ContractValidationError(
                "INVALID_STATION_GRAPH", "station_graph must be a mapping."
            )
        if not isinstance(origin_node_id, str) or not origin_node_id.strip():
            raise ContractValidationError(
                "INVALID_ROUTE_NODE", "origin_node_id must be a non-empty string."
            )
        if not isinstance(destination_node_id, str) or not destination_node_id.strip():
            raise ContractValidationError(
                "INVALID_ROUTE_NODE", "destination_node_id must be a non-empty string."
            )
        origin = origin_node_id.strip()
        destination = destination_node_id.strip()

        graph_station_id = str(
            station_graph.get("station_id", context.station_graph_ref.station_id)
        )
        nodes_raw = station_graph.get("nodes")
        edges_raw = station_graph.get("edges")
        if not isinstance(nodes_raw, list) or not isinstance(edges_raw, list):
            raise ContractValidationError(
                "INVALID_STATION_GRAPH",
                "station_graph must include 'nodes' and 'edges' lists.",
            )

        node_by_id: dict[str, dict[str, Any]] = {}
        for node in nodes_raw:
            if not isinstance(node, Mapping) or not isinstance(node.get("node_id"), str):
                raise ContractValidationError(
                    "INVALID_STATION_GRAPH", "Each graph node must carry a string node_id."
                )
            node_by_id[node["node_id"]] = dict(node)

        zone_pressure_by_zone: dict[str, str] = {}
        for zone_est in platformflow_result.result.get("zone_estimates", []):
            if (
                isinstance(zone_est, Mapping)
                and zone_est.get("station_id") == graph_station_id
                and isinstance(zone_est.get("zone_id"), str)
            ):
                zone_pressure_by_zone[zone_est["zone_id"]] = str(
                    zone_est.get("pressure_band", PressureBand.UNKNOWN.value)
                )

        graph_freshness = _lookup_source_freshness(
            context,
            context.station_graph_ref.source_id,
            context.station_graph_ref.source_timestamp,
        )
        combined_freshness = aggregate_freshness(
            [graph_freshness, platformflow_result.provenance.freshness_status]
        )

        step_free_required = context.passenger_routing_preferences.step_free_required
        avoid_crowded = context.passenger_routing_preferences.avoid_crowded_zones

        warnings: list[str] = []
        if combined_freshness != FreshnessStatus.FRESH:
            warnings.append(f"GRAPH_OR_PRESSURE_FRESHNESS_{combined_freshness.value}")

        limitations = [
            PENALTY_NOTE,
            "Facilities with UNKNOWN availability or staffing status must never be assumed operational or staffed.",
        ]

        excluded_unknown_edges: list[str] = []
        excluded_inaccessible_edges: list[str] = []
        excluded_unavailable_edges: list[str] = []

        adjacency: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for edge in edges_raw:
            if not isinstance(edge, Mapping):
                raise ContractValidationError(
                    "INVALID_STATION_GRAPH", "Each graph edge must be an object."
                )
            edge_id = str(edge.get("edge_id", "")).strip()
            from_node = str(edge.get("from_node", "")).strip()
            to_node = str(edge.get("to_node", "")).strip()
            if not edge_id or from_node not in node_by_id or to_node not in node_by_id:
                raise ContractValidationError(
                    "INVALID_STATION_GRAPH",
                    f"Graph edge '{edge_id}' references missing node(s).",
                )
            walk_minutes = _validate_non_negative_number(
                edge.get("walk_minutes"), "walk_minutes"
            )
            step_free = edge.get("step_free")
            if not isinstance(step_free, bool):
                raise ContractValidationError(
                    "INVALID_STATION_GRAPH",
                    f"Edge '{edge_id}' step_free must be a boolean.",
                )
            availability = str(
                edge.get("availability_status", FacilityAvailability.UNKNOWN.value)
            ).upper()
            if availability not in {
                FacilityAvailability.AVAILABLE.value,
                FacilityAvailability.UNAVAILABLE.value,
                FacilityAvailability.UNKNOWN.value,
            }:
                raise ContractValidationError(
                    "INVALID_STATION_GRAPH",
                    f"Edge '{edge_id}' has invalid availability_status '{availability}'.",
                )

            if availability == FacilityAvailability.UNAVAILABLE.value:
                excluded_unavailable_edges.append(edge_id)
                continue

            if availability == FacilityAvailability.UNKNOWN.value:
                excluded_unknown_edges.append(edge_id)
                continue

            from_node_avail = str(
                node_by_id[from_node].get("availability_status", FacilityAvailability.AVAILABLE.value)
            ).upper()
            to_node_avail = str(
                node_by_id[to_node].get("availability_status", FacilityAvailability.AVAILABLE.value)
            ).upper()
            if FacilityAvailability.UNAVAILABLE.value in {from_node_avail, to_node_avail}:
                excluded_unavailable_edges.append(edge_id)
                continue
            if FacilityAvailability.UNKNOWN.value in {from_node_avail, to_node_avail}:
                excluded_unknown_edges.append(edge_id)
                continue

            from_type = str(node_by_id[from_node].get("node_type", "")).lower()
            to_type = str(node_by_id[to_node].get("node_type", "")).lower()
            if step_free_required and (
                not step_free or from_type == "stairs" or to_type == "stairs"
            ):
                excluded_inaccessible_edges.append(edge_id)
                continue

            if step_free_required and (
                (from_type in {"lift", "ramp"} or to_type in {"lift", "ramp"})
                and availability != FacilityAvailability.AVAILABLE.value
            ):
                excluded_unknown_edges.append(edge_id)
                continue

            bidirectional = bool(edge.get("bidirectional", False))
            directions = [(from_node, to_node)]
            if bidirectional:
                directions.append((to_node, from_node))

            for src_n, dst_n in directions:
                dst_zone = str(node_by_id[dst_n].get("zone_id", ""))
                pressure_band = zone_pressure_by_zone.get(
                    dst_zone, PressureBand.UNKNOWN.value
                )
                penalty = (
                    CROWD_PREFERENCE_WEIGHTS.get(pressure_band, 0.5)
                    if avoid_crowded
                    else 0.0
                )
                adjacency[src_n].append(
                    {
                        "edge_id": edge_id,
                        "from_node": src_n,
                        "to_node": dst_n,
                        "walk_minutes": walk_minutes,
                        "crowd_preference_penalty": penalty,
                        "preference_cost": walk_minutes + penalty,
                        "step_free": step_free,
                        "availability_status": availability,
                        "target_zone_id": dst_zone or UNKNOWN_VALUE,
                        "target_pressure_band": pressure_band,
                        "target_staffing_status": str(
                            node_by_id[dst_n].get("staffing_status", UNKNOWN_VALUE)
                        ),
                    }
                )

        for src_n in adjacency:
            adjacency[src_n].sort(key=lambda item: (item["edge_id"], item["to_node"]))

        excluded_unknown_sorted = sorted(set(excluded_unknown_edges))
        excluded_inaccessible_sorted = sorted(set(excluded_inaccessible_edges))
        excluded_unavailable_sorted = sorted(set(excluded_unavailable_edges))
        if excluded_unknown_sorted:
            warnings.append("EXCLUDED_UNKNOWN_FACILITY_EDGES")

        def _no_route_result(reason_code: str, explanation: str) -> EngineResult:
            route_status = (
                "NO_KNOWN_STEP_FREE_ROUTE" if step_free_required else "NO_KNOWN_ROUTE"
            )
            return EngineResult.build(
                engine_name=EngineName.JOURNEYGUARD,
                status=EngineStatus.UNKNOWN,
                result={
                    "station_id": graph_station_id,
                    "origin_node_id": origin,
                    "destination_node_id": destination,
                    "step_free_required": step_free_required,
                    "avoid_crowded_zones": avoid_crowded,
                    "route_status": route_status,
                    "reason_code": reason_code,
                    "total_walk_minutes": None,
                    "total_preference_cost": None,
                    "steps": [],
                    "excluded_unknown_edges": excluded_unknown_sorted,
                    "excluded_inaccessible_edges": excluded_inaccessible_sorted,
                    "excluded_unavailable_edges": excluded_unavailable_sorted,
                    "penalty_note": PENALTY_NOTE,
                },
                explanation=explanation,
                warnings=sorted(set([*warnings, route_status])),
                limitations=limitations,
                generated_at=output_ts,
                input_hash=context.input_hash,
                freshness_status=combined_freshness,
                source_id=context.station_graph_ref.source_id,
                source_timestamp=context.station_graph_ref.source_timestamp,
                rule_id=JOURNEYGUARD_RULE_ID,
                data_mode=DataMode.ESTIMATED_SIMULATION,
                dataset_version=context.dataset_version,
                engine_bundle_version=context.engine_bundle_version,
                engine_version=ENGINE_BUNDLE_VERSION,
            )

        if origin not in node_by_id or destination not in node_by_id:
            return _no_route_result(
                "MISSING_ENDPOINT_NODE",
                (
                    f"JOURNEYGUARD could not locate endpoint(s) ({origin} -> {destination}) "
                    f"in station graph {graph_station_id}; returning UNKNOWN."
                ),
            )

        if origin == destination:
            return EngineResult.build(
                engine_name=EngineName.JOURNEYGUARD,
                status=EngineStatus.OK,
                result={
                    "station_id": graph_station_id,
                    "origin_node_id": origin,
                    "destination_node_id": destination,
                    "step_free_required": step_free_required,
                    "avoid_crowded_zones": avoid_crowded,
                    "route_status": "ROUTE_FOUND",
                    "reason_code": "ORIGIN_EQUALS_DESTINATION",
                    "total_walk_minutes": 0.0,
                    "total_preference_cost": 0.0,
                    "steps": [],
                    "excluded_unknown_edges": excluded_unknown_sorted,
                    "excluded_inaccessible_edges": excluded_inaccessible_sorted,
                    "excluded_unavailable_edges": excluded_unavailable_sorted,
                    "penalty_note": PENALTY_NOTE,
                },
                explanation=f"JOURNEYGUARD origin and destination are identical ({origin}); 0.0 walk minutes.",
                warnings=sorted(set(warnings)),
                limitations=limitations,
                generated_at=output_ts,
                input_hash=context.input_hash,
                freshness_status=combined_freshness,
                source_id=context.station_graph_ref.source_id,
                source_timestamp=context.station_graph_ref.source_timestamp,
                rule_id=JOURNEYGUARD_RULE_ID,
                data_mode=DataMode.ESTIMATED_SIMULATION,
                dataset_version=context.dataset_version,
                engine_bundle_version=context.engine_bundle_version,
                engine_version=ENGINE_BUNDLE_VERSION,
            )

        # Deterministic Dijkstra with lexicographic tie-breaking:
        # (preference_cost, walk_minutes, step_count, edge_id_tuple, node_id)
        pq: list[
            tuple[float, float, int, tuple[str, ...], str, tuple[dict[str, Any], ...]]
        ] = [(0.0, 0.0, 0, (), origin, ())]
        best_rank: dict[str, tuple[float, float, int, tuple[str, ...]]] = {
            origin: (0.0, 0.0, 0, ())
        }

        winning_state: (
            tuple[float, float, int, tuple[str, ...], str, tuple[dict[str, Any], ...]]
            | None
        ) = None

        while pq:
            cost, walk_m, step_count, edge_tuple, curr_node, steps_tuple = heapq.heappop(
                pq
            )
            current_rank = (cost, walk_m, step_count, edge_tuple)
            if current_rank > best_rank.get(curr_node, (math.inf, math.inf, 0, ())):
                continue
            if curr_node == destination:
                winning_state = (
                    cost,
                    walk_m,
                    step_count,
                    edge_tuple,
                    curr_node,
                    steps_tuple,
                )
                break

            for edge_info in adjacency.get(curr_node, []):
                nxt = edge_info["to_node"]
                nxt_cost = round(cost + edge_info["preference_cost"], 6)
                nxt_walk = round(walk_m + edge_info["walk_minutes"], 6)
                nxt_steps_count = step_count + 1
                nxt_edge_tuple = (*edge_tuple, edge_info["edge_id"])
                nxt_rank = (nxt_cost, nxt_walk, nxt_steps_count, nxt_edge_tuple)

                if nxt not in best_rank or nxt_rank < best_rank[nxt]:
                    best_rank[nxt] = nxt_rank
                    heapq.heappush(
                        pq,
                        (
                            nxt_cost,
                            nxt_walk,
                            nxt_steps_count,
                            nxt_edge_tuple,
                            nxt,
                            (*steps_tuple, edge_info),
                        ),
                    )

        if winning_state is None:
            return _no_route_result(
                "DISCONNECTED_OR_FILTERED_GRAPH",
                (
                    f"JOURNEYGUARD found no verified path from {origin} to {destination} at "
                    f"{graph_station_id} (step_free_required={step_free_required}); "
                    f"excluded {len(excluded_unknown_sorted)} UNKNOWN and {len(excluded_inaccessible_sorted)} inaccessible edge(s)."
                ),
            )

        total_cost, total_walk, _, _, _, winning_steps = winning_state
        total_walk_rounded = round(total_walk, 2)
        total_cost_rounded = round(total_cost, 2)
        step_ids = [s["edge_id"] for s in winning_steps]

        explanation = (
            f"JOURNEYGUARD found verified path {origin} -> {destination} at {graph_station_id} "
            f"via {len(winning_steps)} segment(s) ({', '.join(step_ids)}), "
            f"walk_minutes={total_walk_rounded}m, preference_cost={total_cost_rounded} "
            f"(step_free_required={step_free_required}, avoid_crowded_zones={avoid_crowded})."
        )

        return EngineResult.build(
            engine_name=EngineName.JOURNEYGUARD,
            status=EngineStatus.OK,
            result={
                "station_id": graph_station_id,
                "origin_node_id": origin,
                "destination_node_id": destination,
                "step_free_required": step_free_required,
                "avoid_crowded_zones": avoid_crowded,
                "route_status": "ROUTE_FOUND",
                "reason_code": "VERIFIED_PATH_FOUND",
                "total_walk_minutes": total_walk_rounded,
                "total_preference_cost": total_cost_rounded,
                "steps": list(winning_steps),
                "excluded_unknown_edges": excluded_unknown_sorted,
                "excluded_inaccessible_edges": excluded_inaccessible_sorted,
                "excluded_unavailable_edges": excluded_unavailable_sorted,
                "penalty_note": PENALTY_NOTE,
            },
            explanation=explanation,
            warnings=sorted(set(warnings)),
            limitations=limitations,
            generated_at=output_ts,
            input_hash=context.input_hash,
            freshness_status=combined_freshness,
            source_id=context.station_graph_ref.source_id,
            source_timestamp=context.station_graph_ref.source_timestamp,
            rule_id=JOURNEYGUARD_RULE_ID,
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            engine_version=ENGINE_BUNDLE_VERSION,
        )


def evaluate(
    context: ScenarioContext,
    *,
    station_graph: Mapping[str, Any],
    platformflow_result: EngineResult,
    origin_node_id: str,
    destination_node_id: str,
    generated_at: str | None = None,
) -> EngineResult:
    """Module-level functional entry point for JOURNEYGUARD."""
    return JourneyguardRoutingEngine().evaluate(
        context,
        station_graph=station_graph,
        platformflow_result=platformflow_result,
        origin_node_id=origin_node_id,
        destination_node_id=destination_node_id,
        generated_at=generated_at,
    )
