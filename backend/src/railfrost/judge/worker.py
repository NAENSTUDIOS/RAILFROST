"""Dedicated Judge Worker Lambda using the deterministic engine package only."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Mapping

from railfrost.engines.orchestrator import run_coupled_engines
from railfrost.judge.repository import JudgeRepository
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.schemas.scenario import ScenarioContext


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    repo = JudgeRepository(
        os.environ["RAILFROST_JUDGE_TABLE_NAME"],
        region_name=os.environ.get("AWS_REGION", "ap-south-1"),
    )
    failures: list[dict[str, str]] = []

    records = event.get("Records") or [event]
    for record in records:
        try:
            if "body" in record:
                envelope = json.loads(record["body"])
            else:
                envelope = record
            detail = envelope.get("detail") or {}
            scenario_id = str(detail["scenario_id"])
            owner_sub = str(detail.get("owner_sub") or "")

            if not owner_sub:
                raise ValueError("Judge owner is missing from event.")

            meta = repo.get_scenario(owner_sub, scenario_id)
            if not meta or meta["owner_sub"] != owner_sub:
                raise ValueError("Judge scenario ownership mismatch.")
            raw_context = meta["scenario_context"]
            scenario_context = ScenarioContext.from_dict(raw_context)
            s3 = S3FixtureRepository(
                bucket_name=os.environ["RAILFROST_FIXTURES_BUCKET"],
                region_name=os.environ.get("AWS_REGION", "ap-south-1"),
            )
            dataset = s3.load_dataset_bundle(scenario_context.dataset_version)
            station_graph = dataset.get_station_graph(scenario_context.station_graph_ref.station_id)
            route = meta["route_query"]
            bundle = run_coupled_engines(
                scenario_context,
                station_graph=station_graph,
                origin_node_id=str(route["origin_node_id"]),
                destination_node_id=str(route["destination_node_id"]),
                generated_at=datetime.now(timezone.utc).isoformat(),
                sns_transport_enabled=False,
            )
            repo.persist_results(
                owner_sub,
                scenario_id,
                bundle.to_dict(),
                datetime.now(timezone.utc),
            )
        except Exception as exc:
            owner_sub = ""
            scenario_id = ""
            try:
                if "body" in record:
                    failed_envelope = json.loads(record["body"])
                else:
                    failed_envelope = record
                failed_detail = failed_envelope.get("detail") or {}
                owner_sub = str(failed_detail.get("owner_sub") or "")
                scenario_id = str(failed_detail.get("scenario_id") or "")
                if owner_sub and scenario_id:
                    repo.fail_scenario(owner_sub, scenario_id, datetime.now(timezone.utc))
            except Exception:
                pass
            failures.append({
                "itemIdentifier": str(record.get("messageId") or record.get("eventID") or ""),
                "error": type(exc).__name__,
            })

    return {"batchItemFailures": failures}
