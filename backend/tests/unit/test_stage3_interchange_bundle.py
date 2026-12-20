import json
from pathlib import Path
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.network.connection_intelligence import assess_interchange_connection


def test_stage3_dataset_bundle_populates_interchange_connections():
    repo = S3FixtureRepository(bucket_name="local-test-bucket", s3_client=object())
    base = Path("datasets/demo-corridor-v1")

    def _fake_get_json(*, dataset_version: str, filename: str):
        return json.loads((base / filename).read_text(encoding="utf-8"))

    repo._get_json_object = _fake_get_json  # type: ignore[method-assign]
    bundle = repo.load_dataset_bundle("demo-corridor-v1")

    assert "DEMO-STN-03" in bundle.interchange_connections
    ic = bundle.interchange_connections["DEMO-STN-03"]
    assessment = assess_interchange_connection(
        ic,
        predicted_arrival_utc="2026-12-20T10:00:00Z",
        connecting_departure_utc="2026-12-20T10:20:00Z",
        arrival_uncertainty_minutes=2,
        departure_uncertainty_minutes=1,
        timing_status="SCHEDULED",
        freshness_status="FRESH",
        timing_evidence_ref="synthetic:demo-corridor-v1",
    )
    assert assessment["status"] in {"SAFE", "TIGHT", "AT_RISK", "UNKNOWN"}

