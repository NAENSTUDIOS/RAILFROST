"""Contract validation tests for datasets/demo-corridor-v1 synthetic fixtures."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

TESTS_DIR = Path(__file__).resolve().parents[1]
BACKEND_SRC = TESTS_DIR.parent / "src"
for path in (str(TESTS_DIR), str(BACKEND_SRC)):
    if path not in sys.path:
        sys.path.insert(0, path)

from fixtures.sample_scenarios import load_dataset_json  # noqa: E402
from railfrost.domain.constants import DATASET_VERSION, UNKNOWN_VALUE  # noqa: E402
from railfrost.provenance.freshness import parse_utc_iso8601  # noqa: E402
from railfrost.schemas.scenario import assert_no_forbidden_pii  # noqa: E402


class DemoCorridorDatasetTests(unittest.TestCase):
    def test_all_fixture_files_have_demo_provenance_and_no_pii(self) -> None:
        for filename in (
            "stations.json",
            "services.json",
            "station_graphs.json",
            "baseline_counts.json",
        ):
            doc = load_dataset_json(filename)
            self.assertEqual(doc["data_mode"], "DEMO_DATA")
            self.assertEqual(doc["dataset_version"], DATASET_VERSION)
            self.assertTrue(doc["limitations"])
            parse_utc_iso8601(doc["source_timestamp"])
            assert_no_forbidden_pii(doc, filename)

    def test_stations_and_baselines_preserve_explicit_unknown_cases(self) -> None:
        stations_doc = load_dataset_json("stations.json")
        zones_by_pair = {
            (st["station_id"], z["zone_id"]): z
            for st in stations_doc["stations"]
            for z in st["zones"]
        }
        self.assertEqual(
            zones_by_pair[("DEMO-STN-03", "ZONE-WAITING-ANNEX")]["configured_capacity"],
            UNKNOWN_VALUE,
        )

        baselines_doc = load_dataset_json("baseline_counts.json")
        baselines_by_pair = {
            (b["station_id"], b["zone_id"]): b
            for b in baselines_doc["zone_baselines"]
        }
        self.assertEqual(
            baselines_by_pair[("DEMO-STN-02", "ZONE-HOLDING")]["occupancy_baseline"],
            UNKNOWN_VALUE,
        )

    def test_services_include_disconnected_branch_and_valid_utc_legs(self) -> None:
        services_doc = load_dataset_json("services.json")
        service_ids = {svc["service_id"] for svc in services_doc["services"]}
        self.assertIn("DEMO-SVC-101", service_ids)
        self.assertIn("DEMO-SVC-201", service_ids)
        self.assertIn("DEMO-SVC-901", service_ids)

        for svc in services_doc["services"]:
            for leg in svc["legs"]:
                dep = parse_utc_iso8601(leg["scheduled_departure_utc"])
                arr = parse_utc_iso8601(leg["scheduled_arrival_utc"])
                self.assertGreater(arr, dep)

    def test_station_graph_covers_required_node_types_and_unknown_lift(self) -> None:
        graphs_doc = load_dataset_json("station_graphs.json")
        graph = graphs_doc["station_graphs"][0]
        node_types = {node["node_type"] for node in graph["nodes"]}
        expected_types = {
            "entrance",
            "concourse",
            "platform",
            "lift",
            "ramp",
            "stairs",
            "toilet",
            "help_point",
            "waiting_zone",
        }
        self.assertTrue(expected_types.issubset(node_types))

        edges_by_id = {edge["edge_id"]: edge for edge in graph["edges"]}
        self.assertEqual(
            edges_by_id["EDGE-CON-LIFT-PF2"]["availability_status"],
            UNKNOWN_VALUE,
        )
        self.assertEqual(
            edges_by_id["EDGE-LIFT-PF2"]["availability_status"],
            UNKNOWN_VALUE,
        )
        self.assertFalse(edges_by_id["EDGE-STAIRS-PF1"]["step_free"])
        self.assertTrue(edges_by_id["EDGE-RAMP-PF1"]["step_free"])

    def test_cross_file_referential_integrity_and_disconnected_routes(self) -> None:
        stations_doc = load_dataset_json("stations.json")
        services_doc = load_dataset_json("services.json")
        graphs_doc = load_dataset_json("station_graphs.json")
        baselines_doc = load_dataset_json("baseline_counts.json")

        station_ids = {st["station_id"] for st in stations_doc["stations"]}
        zone_pairs = {
            (st["station_id"], z["zone_id"])
            for st in stations_doc["stations"]
            for z in st["zones"]
        }

        self.assertEqual(stations_doc["corridor_id"], services_doc["corridor_id"])

        # Every service leg references valid stations; disconnected branch DEMO-SVC-901 is isolated.
        trunk_stations: set[str] = set()
        branch_stations: set[str] = set()
        for svc in services_doc["services"]:
            for leg in svc["legs"]:
                self.assertIn(leg["from_station_id"], station_ids)
                self.assertIn(leg["to_station_id"], station_ids)
                if svc["service_id"] == "DEMO-SVC-901":
                    branch_stations.update((leg["from_station_id"], leg["to_station_id"]))
                else:
                    trunk_stations.update((leg["from_station_id"], leg["to_station_id"]))
        self.assertTrue(trunk_stations.isdisjoint(branch_stations))

        # Every baseline references a valid (station_id, zone_id) in stations.json.
        for baseline in baselines_doc["zone_baselines"]:
            self.assertIn((baseline["station_id"], baseline["zone_id"]), zone_pairs)

        # Every graph edge references valid nodes; disconnected node and PF2 step-free gap exist.
        graph = graphs_doc["station_graphs"][0]
        self.assertIn(graph["station_id"], station_ids)
        node_ids = {node["node_id"] for node in graph["nodes"]}
        for node in graph["nodes"]:
            self.assertIn((graph["station_id"], node["zone_id"]), zone_pairs)
        connected_nodes: set[str] = set()
        for edge in graph["edges"]:
            self.assertIn(edge["from_node"], node_ids)
            self.assertIn(edge["to_node"], node_ids)
            connected_nodes.update((edge["from_node"], edge["to_node"]))
        self.assertIn("NODE-DETACHED-GATE", node_ids - connected_nodes)


if __name__ == "__main__":
    unittest.main()
