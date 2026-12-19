from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from railfrost.network.synthetic_timetable import (
    SyntheticTimetableError,
    generate_synthetic_timetable,
)


def load_services_document():
    repository_root = Path(__file__).resolve().parents[3]
    path = repository_root / "datasets" / "demo-corridor-v1" / "services.json"
    return json.loads(path.read_text(encoding="utf-8"))


def generate(document=None, **overrides):
    return generate_synthetic_timetable(
        document if document is not None else load_services_document(),
        "2026-12-20",
        generated_at_utc="2026-12-19T20:00:00Z",
        **overrides,
    )


def test_generates_date_specific_instances_and_stop_level_times():
    timetable = generate()

    assert timetable.service_date == "2026-12-20"
    assert timetable.timezone == "Asia/Kolkata"
    assert timetable.freshness_status == "FRESH"
    assert len(timetable.trips) == 3
    assert len(timetable.trip_instances) == 3

    service_101 = timetable.stop_times_for_trip("DEMO-SVC-101")
    assert len(service_101) == 4

    # Fixture UTC times are shifted to the requested date while preserving
    # Asia/Kolkata local clock times.
    assert service_101[0].departure_seconds == 10 * 3600 + 30 * 60
    assert service_101[1].arrival_seconds == 11 * 3600 + 25 * 60
    assert service_101[1].departure_seconds == 11 * 3600 + 30 * 60
    assert service_101[2].arrival_seconds == 12 * 3600 + 35 * 60
    assert service_101[2].departure_seconds == 12 * 3600 + 43 * 60
    assert service_101[3].arrival_seconds == 13 * 3600 + 45 * 60
    assert service_101[0].arrival_seconds is None
    assert service_101[3].departure_seconds is None

    for instance in timetable.trip_instances:
        assert instance.service_date == "2026-12-20"
        assert instance.status == "SCHEDULED"
        assert instance.schedule_version == "synthetic-timetable-v1"


def test_generated_connection_has_35_minutes_of_scheduled_time():
    timetable = generate()

    arriving = timetable.stop_times_for_trip("DEMO-SVC-101")[2]
    connecting = timetable.stop_times_for_trip("DEMO-SVC-201")[0]

    assert arriving.stop_id == "DEMO-STN-03"
    assert connecting.stop_id == "DEMO-STN-03"
    assert arriving.arrival_seconds is not None
    assert connecting.departure_seconds is not None

    available_minutes = (
        connecting.departure_seconds - arriving.arrival_seconds
    ) // 60
    assert available_minutes == 35


def test_generation_is_deterministic_for_identical_inputs():
    first = generate()
    second = generate()

    assert first == second
    assert first.trip_instances == second.trip_instances
    assert first.stop_times == second.stop_times


def test_provenance_keeps_seed_source_and_generated_schedule_distinct():
    timetable = generate()
    provenance = timetable.provenance()

    assert provenance["data_mode"] == "DEMO_DATA"
    assert provenance["dataset_version"] == "demo-corridor-v1"
    assert provenance["source_id"] == "demo-corridor-v1-services"
    assert provenance["source_timestamp_utc"] == "2026-12-17T03:00:00Z"
    assert provenance["generated_source_id"].startswith("SYNTHETIC_")
    assert provenance["schedule_version"] == "synthetic-timetable-v1"
    assert provenance["generated_at_utc"] == "2026-12-19T20:00:00Z"


def test_old_generated_schedule_is_marked_stale():
    timetable = generate(
        evaluated_at_utc="2026-12-19T20:31:00Z",
    )

    assert timetable.freshness_status == "STALE"
    assert all(item.status == "STALE" for item in timetable.trip_instances)


def test_rejects_non_synthetic_source_mode():
    document = load_services_document()
    document["data_mode"] = "LIVE"

    with pytest.raises(SyntheticTimetableError, match="Only DEMO_DATA"):
        generate(document)


def test_rejects_disconnected_service_legs():
    document = load_services_document()
    document["services"][0]["legs"][1]["from_station_id"] = "DEMO-STN-99"

    with pytest.raises(SyntheticTimetableError, match="disconnected route"):
        generate(document)


def test_rejects_incorrect_leg_dwell():
    document = load_services_document()
    document["services"][0]["legs"][0]["scheduled_dwell_minutes"] = 20

    with pytest.raises(SyntheticTimetableError, match="dwell constraint"):
        generate(document)


def test_rejects_evaluation_before_generation():
    with pytest.raises(SyntheticTimetableError, match="cannot precede"):
        generate(evaluated_at_utc="2026-12-19T19:59:00Z")


def test_synthetic_disruption_generator_is_deterministic_and_unbounded() -> None:
    from railfrost.network.synthetic_timetable import generate_synthetic_disruption_scenario

    s1 = generate_synthetic_disruption_scenario(
        scenario_seed="fog-compound-01",
        service_date="2026-12-20",
        corridor_id="HYB-WL",
        disruption_types=["DENSE_FOG", "SIGNAL_FAULT"],
        severity="CASCADING",
    )
    s2 = generate_synthetic_disruption_scenario(
        scenario_seed="fog-compound-01",
        service_date="2026-12-20",
        corridor_id="HYB-WL",
        disruption_types=["DENSE_FOG", "SIGNAL_FAULT"],
        severity="CASCADING",
    )
    assert s1 == s2
    assert s1["is_compound"] is True
    assert s1["data_mode"] == "SYNTHETIC"
    assert s1["source_id"].startswith("SYNTHETIC_")

    # Verify extensibility beyond 20 scenarios (no artificial 20-scenario cap)
    generated_ids = {
        generate_synthetic_disruption_scenario(
            scenario_seed=f"extensible-seed-{i:03d}",
            service_date="2026-12-20",
            corridor_id="HYB-WL",
            disruption_types=["DENSE_FOG"],
        )["scenario_id"]
        for i in range(30)
    }
    assert len(generated_ids) == 30
