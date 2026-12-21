from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fixtures.aws_fakes import InMemoryDynamoDBClient
from railfrost.judge.repository import JudgeRepository
from railfrost.judge.worker import lambda_handler as judge_worker_handler


def test_judge_repository_owner_partition_and_quota() -> None:
    ddb = InMemoryDynamoDBClient()
    repo = JudgeRepository("railfrost-prod-judge-state", dynamodb_client=ddb)
    now = datetime(2026, 12, 21, 4, 0, 0, tzinfo=timezone.utc)
    scenario_context = {
        "corridor_id": "DEMO-FOG-CORRIDOR-1",
        "occurred_at": now.isoformat(),
        "dataset_version": "demo-corridor-v1",
        "engine_bundle_version": "2.0.0",
    }

    repo.create_scenario(
        owner_sub="judge-sub-a",
        scenario_id="scn_judgeone",
        event_id="evt_judgeone",
        idem_key="idem-key-a",
        input_hash="a" * 64,
        context=scenario_context,
        route={"origin_node_id": "NODE-PF-1", "destination_node_id": "NODE-PF-2"},
        now=now,
    )

    owned = repo.get_scenario("judge-sub-a", "scn_judgeone")
    assert owned is not None
    assert owned["owner_sub"] == "judge-sub-a"
    assert repo.get_scenario("judge-sub-b", "scn_judgeone") is None
    assert repo.list_scenarios("judge-sub-a")[0]["scenario_id"] == "scn_judgeone"
    quota = repo.get_quota("judge-sub-a", now)
    assert quota["scenarios_today"] == 1
    assert quota["active_executions"] == 1
    assert quota["global_scenarios_today"] == 1


def test_judge_worker_rejects_missing_owner_before_processing() -> None:
    with patch.dict("os.environ", {"RAILFROST_JUDGE_TABLE_NAME": "judge-table"}):
        result = judge_worker_handler({
            "Records": [{
                "messageId": "missing-owner",
                "body": '{"detail":{"scenario_id":"scn_x","data":"no-owner"}}',
            }]
        })
    assert len(result["batchItemFailures"]) == 1
