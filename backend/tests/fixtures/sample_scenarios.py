"""Deterministic fixture loaders referencing datasets/demo-corridor-v1."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.domain.constants import DataMode, DisruptionSeverity  # noqa: E402
from railfrost.schemas.scenario import (  # noqa: E402
    DisruptionSpec,
    PassengerRoutingPreferences,
    ScenarioContext,
    ServiceLegSnapshot,
    StationGraphReference,
    TransferRequirement,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
)

DATASET_DIR = REPO_ROOT / "datasets" / "demo-corridor-v1"


def load_dataset_json(filename: str) -> dict[str, Any]:
    """Read a JSON fixture from datasets/demo-corridor-v1."""
    return json.loads((DATASET_DIR / filename).read_text(encoding="utf-8"))


def build_sample_scenario_context(
    *,
    scenario_id: str = "scn_demo_fog_001",
    occurred_at: str = "2026-12-17T03:05:00Z",
    seed_delay_minutes: float = 45.0,
    step_free_required: bool = True,
    service_source_timestamp: str | None = None,
    include_unknown_fixtures: bool = True,
) -> ScenarioContext:
    """Construct a validated ScenarioContext populated from demo-corridor-v1."""
    stations_doc = load_dataset_json("stations.json")
    services_doc = load_dataset_json("services.json")
    graphs_doc = load_dataset_json("station_graphs.json")
    baselines_doc = load_dataset_json("baseline_counts.json")

    effective_svc_ts = (
        service_source_timestamp
        if service_source_timestamp is not None
        else services_doc["source_timestamp"]
    )
    legs: list[ServiceLegSnapshot] = []
    for service in services_doc["services"]:
        for leg in service["legs"]:
            legs.append(
                ServiceLegSnapshot(
                    service_id=service["service_id"],
                    leg_index=leg["leg_index"],
                    from_station_id=leg["from_station_id"],
                    to_station_id=leg["to_station_id"],
                    scheduled_departure_utc=leg["scheduled_departure_utc"],
                    scheduled_arrival_utc=leg["scheduled_arrival_utc"],
                    scheduled_dwell_minutes=leg["scheduled_dwell_minutes"],
                    minimum_turnaround_minutes=leg["minimum_turnaround_minutes"],
                    source_id=services_doc["source_id"],
                    source_timestamp=effective_svc_ts,
                )
            )

    graph_entry = graphs_doc["station_graphs"][0]
    station_graph_ref = StationGraphReference(
        station_id=graph_entry["station_id"],
        graph_version=graph_entry["graph_version"],
        dataset_version=graphs_doc["dataset_version"],
        source_id=graphs_doc["source_id"],
        source_timestamp=graphs_doc["source_timestamp"],
    )

    tp = services_doc["default_transfer_policy"]
    transfer_req = TransferRequirement(
        from_service_id=tp["from_service_id"],
        to_service_id=tp["to_service_id"],
        transfer_station_id=tp["transfer_station_id"],
        connecting_departure_utc=tp["connecting_departure_utc"],
        minimum_transfer_minutes=tp["minimum_transfer_minutes"],
        source_id=tp["source_id"],
        source_timestamp=tp["source_timestamp"],
    )

    capacities = [
        ZoneCapacityMetadata(
            station_id=station["station_id"],
            zone_id=zone["zone_id"],
            configured_capacity=zone["configured_capacity"],
            capacity_source=zone["capacity_source"],
            source_id=zone["source_id"],
            source_timestamp=zone["source_timestamp"],
        )
        for station in stations_doc["stations"]
        for zone in station["zones"]
        if include_unknown_fixtures or zone["configured_capacity"] != "UNKNOWN"
    ]
    included_capacity_zones = {(c.station_id, c.zone_id) for c in capacities}

    baselines = [
        ZoneBaselineSnapshot(
            station_id=item["station_id"],
            zone_id=item["zone_id"],
            occupancy_baseline=item["occupancy_baseline"],
            average_group_size=item["average_group_size"],
            estimated_exits_per_window=item["estimated_exits_per_window"],
            source_id=item["source_id"],
            source_timestamp=item["source_timestamp"],
        )
        for item in baselines_doc["zone_baselines"]
        if include_unknown_fixtures
        or (
            item["occupancy_baseline"] != "UNKNOWN"
            and (item["station_id"], item["zone_id"]) in included_capacity_zones
        )
    ]

    return ScenarioContext.create(
        scenario_id=scenario_id,
        corridor_id=stations_doc["corridor_id"],
        occurred_at=occurred_at,
        disruption=DisruptionSpec(
            disruption_type="DENSE_WINTER_FOG",
            severity=DisruptionSeverity.HIGH,
            seed_delay_minutes=seed_delay_minutes,
            origin_station_id="DEMO-STN-01",
            affected_service_id="DEMO-SVC-101",
        ),
        service_timeline=legs,
        station_graph_ref=station_graph_ref,
        transfer_requirements=transfer_req,
        passenger_routing_preferences=PassengerRoutingPreferences(
            step_free_required=step_free_required,
            avoid_crowded_zones=True,
        ),
        zone_baseline_data=baselines,
        capacity_metadata=capacities,
        data_mode=DataMode.SIMULATED,
    )
