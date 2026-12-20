import json
from pathlib import Path
from types import SimpleNamespace
from railfrost.api.lambda_handler import _handle_get_station_facilities
from railfrost.repositories.s3_fixtures import S3FixtureRepository


def _load_v1_bundle():
    repo = S3FixtureRepository(bucket_name="local-test-bucket", s3_client=object())
    base = Path("datasets/demo-corridor-v1")
    repo._get_json_object = lambda *, dataset_version, filename: json.loads(
        (base / filename).read_text(encoding="utf-8")
    )
    return repo.load_dataset_bundle("demo-corridor-v1")


def test_stairs_never_marked_step_free_and_edges_properly_serialized():
    bundle = _load_v1_bundle()
    runtime = SimpleNamespace(get_dataset_bundle=lambda: bundle)

    resp = _handle_get_station_facilities("DEMO-STN-03", runtime)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])

    # 1. Stairs must never be marked step_free: True
    stairs = [f for f in body["facilities"] if f["type"].lower() == "stairs"]
    assert len(stairs) >= 2
    assert all(f["step_free"] is False for f in stairs)

    # 2. Unverified lifts (no AVAILABLE/OPERATIONAL status) must not be marked step_free: True
    lifts = [f for f in body["facilities"] if f["type"].lower() == "lift"]
    assert len(lifts) >= 1
    for lift in lifts:
        if lift["status"] not in {"AVAILABLE", "OPERATIONAL", "OPEN"}:
            assert lift["step_free"] is False

    # 3. Edges must never serialize as None->None and must include real edge IDs
    constraints = body["accessibility_constraints"]
    assert len(constraints) >= 1
    assert all("None" not in c["edge_id"] for c in constraints)
    assert any(c["edge_id"] == "EDGE-STAIRS-PF1" and c["step_free"] is False for c in constraints)
