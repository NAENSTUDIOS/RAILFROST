from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from fixtures.aws_fakes import InMemoryDynamoDBClient
from railfrost.judge.api import lambda_handler as judge_api_handler
from railfrost.judge.repository import JudgeRepository
from railfrost.judge.worker import lambda_handler as judge_worker_handler


def test_judge_api_rejects_access_tokens() -> None:
    response = judge_api_handler({
        "requestContext": {
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": "judge-sub-a",
                        "cognito:groups": ["judge"],
                        "token_use": "access",
                        "client_id": "judge-client",
                    }
                }
            }
        }
    })

    assert response["statusCode"] == 401
    assert '"code":"JUDGE_ID_TOKEN_REQUIRED"' in response["body"]


def test_judge_api_returns_existing_scenario_for_concurrent_idempotency_replay() -> None:
    repository = Mock()
    repository.get_idempotency.side_effect = [
        None,
        {"scenario_id": "scn_prior", "input_hash": "a" * 64},
    ]
    repository.create_scenario.side_effect = ValueError("JUDGE_IDEMPOTENT_REPLAY")
    repository.get_scenario.return_value = {"state": "ACCEPTED"}
    scenario_context = Mock(input_hash="a" * 64)
    scenario_context.to_dict.return_value = {}
    event = {
        "requestContext": {
            "http": {"method": "POST"},
            "authorizer": {
                "jwt": {
                    "claims": {
                        "sub": "judge-sub-a",
                        "cognito:groups": ["judge"],
                        "token_use": "id",
                        "aud": "judge-client",
                    }
                }
            },
        },
        "rawPath": "/v1/judge/scenarios",
        "headers": {"idempotency-key": "judge-idempotency-race"},
        "body": "{}",
    }

    with (
        patch.dict("os.environ", {
            "RAILFROST_JUDGE_TABLE_NAME": "judge-table",
            "RAILFROST_JUDGE_CLIENT_ID": "judge-client",
            "RAILFROST_FIXTURES_BUCKET": "fixtures",
        }),
        patch("railfrost.judge.api.JudgeRepository", return_value=repository),
        patch("railfrost.judge.api.S3FixtureRepository"),
        patch(
            "railfrost.judge.api._build_scenario_context_and_route",
            return_value=(scenario_context, "origin", "destination"),
        ),
    ):
        response = judge_api_handler(event)

    assert response["statusCode"] == 202
    assert json.loads(response["body"]) == {
        "scenario_id": "scn_prior",
        "state": "ACCEPTED",
        "idempotent_replay": True,
    }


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
