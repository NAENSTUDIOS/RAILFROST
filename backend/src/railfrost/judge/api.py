"""Dedicated Judge API Lambda handler."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Mapping

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.api.lambda_handler import _build_scenario_context_and_route
from railfrost.domain.constants import DATASET_VERSION, ENGINE_BUNDLE_VERSION
from railfrost.events.contracts import ScenarioRequestedEvent
from railfrost.judge.repository import JudgeRepository
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.schemas.scenario import validate_opaque_id

MAX_BODY_BYTES = 65536
OPAQUE_SUB_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
logger = logging.getLogger(__name__)


def _response(status: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload, separators=(",", ":")),
    }


def _claims(event: Mapping[str, Any]) -> dict[str, Any]:
    try:
        claims = event["requestContext"]["authorizer"]["jwt"]["claims"]
    except (KeyError, TypeError):
        raise ValueError("Unauthenticated")
    groups = claims.get("cognito:groups")
    if isinstance(groups, str):
        groups = [part.strip() for part in groups.split(",") if part.strip()]
    elif not isinstance(groups, list):
        groups = []
    if "judge" not in groups:
        raise ValueError("JUDGE_GROUP_REQUIRED")
    if claims.get("token_use") != "id":
        raise ValueError("JUDGE_ID_TOKEN_REQUIRED")
    audience = claims.get("aud") or claims.get("client_id")
    expected = os.environ["RAILFROST_JUDGE_CLIENT_ID"].strip()
    if not audience or audience != expected:
        raise ValueError("JUDGE_CLIENT_REQUIRED")
    sub = str(claims.get("sub") or "").strip()
    if not OPAQUE_SUB_RE.fullmatch(sub):
        raise ValueError("JUDGE_SUBJECT_REQUIRED")
    return claims


def _parse_body(event: Mapping[str, Any]) -> dict[str, Any]:
    body = event.get("body")
    if not isinstance(body, str):
        return {}
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(body, validate=True)
    else:
        raw = body.encode("utf-8")
    if len(raw) > MAX_BODY_BYTES:
        raise ValueError("JUDGE_PAYLOAD_TOO_LARGE")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("JUDGE_PAYLOAD_INVALID")
    return payload


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    try:
        claims = _claims(event)
        sub = str(claims["sub"])
        request_context = event.get("requestContext")
        http_context = request_context.get("http") if isinstance(request_context, Mapping) else {}
        method = str(http_context.get("method") or "").upper()
        path = str(event.get("rawPath") or "").rstrip("/") or "/"
        repo = JudgeRepository(
            os.environ["RAILFROST_JUDGE_TABLE_NAME"],
            region_name=os.environ.get("AWS_REGION", "ap-south-1"),
        )
        now = datetime.now(timezone.utc)

        if path == "/v1/judge/scenarios" and method == "POST":
            body = _parse_body(event)
            allowed = {
                "corridor_id", "occurred_at", "disruption", "include_unknown_fixtures",
                "passenger_routing_preferences", "origin_node_id", "destination_node_id",
                "dataset_version", "engine_bundle_version", "data_mode",
            }
            if set(body) - allowed:
                raise ValueError("UNEXPECTED_JUDGE_SCENARIO_FIELD")
            if body.get("data_mode", "SIMULATED") != "SIMULATED":
                raise ValueError("JUDGE_SYNTHETIC_DATA_ONLY")
            if body.get("dataset_version", DATASET_VERSION) != DATASET_VERSION:
                raise ValueError("JUDGE_DATASET_VERSION_UNSUPPORTED")
            if body.get("engine_bundle_version", ENGINE_BUNDLE_VERSION) != ENGINE_BUNDLE_VERSION:
                raise ValueError("JUDGE_ENGINE_VERSION_UNSUPPORTED")
            headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
            idem = validate_opaque_id(headers.get("idempotency-key", ""), "Idempotency-Key")

            scenario_id = validate_opaque_id(f"scn_{secrets.token_hex(12)}", "scenario_id")
            event_id = validate_opaque_id(f"evt_{secrets.token_hex(12)}", "event_id")
            s3 = S3FixtureRepository(
                bucket_name=os.environ["RAILFROST_FIXTURES_BUCKET"],
                region_name=os.environ.get("AWS_REGION", "ap-south-1"),
            )
            runtime = SimpleNamespace(
                expected_dataset_version=DATASET_VERSION,
                expected_engine_bundle_version=ENGINE_BUNDLE_VERSION,
                s3_repo=s3,
            )
            scenario_context, origin_node, destination_node = _build_scenario_context_and_route(
                body=body,
                scenario_id=scenario_id,
                now_utc=now.isoformat(),
                runtime=runtime,
            )
            prior = repo.get_idempotency(sub, idem)
            if prior:
                if prior["input_hash"] != scenario_context.input_hash:
                    raise ValueError("JUDGE_IDEMPOTENCY_KEY_CONFLICT")
                accepted = repo.get_scenario(sub, prior["scenario_id"])
                if not accepted:
                    raise ValueError("JUDGE_SCENARIO_NOT_FOUND")
                if accepted.get("state") == "FAILED":
                    raise ValueError("JUDGE_IDEMPOTENCY_PRIOR_FAILED")
                return _response(202, {
                    "scenario_id": prior["scenario_id"],
                    "state": accepted["state"],
                    "idempotent_replay": True,
                })
            try:
                meta = repo.create_scenario(
                    owner_sub=sub,
                    scenario_id=scenario_id,
                    event_id=event_id,
                    idem_key=idem,
                    input_hash=scenario_context.input_hash,
                    context=scenario_context.to_dict(),
                    route={"origin_node_id": origin_node, "destination_node_id": destination_node},
                    now=now,
                )
            except ValueError as exc:
                if str(exc) != "JUDGE_IDEMPOTENT_REPLAY":
                    raise
                prior = repo.get_idempotency(sub, idem)
                accepted = repo.get_scenario(sub, prior["scenario_id"]) if prior else None
                if not accepted:
                    raise ValueError("JUDGE_SCENARIO_NOT_FOUND") from exc
                if accepted.get("state") == "FAILED":
                    raise ValueError("JUDGE_IDEMPOTENCY_PRIOR_FAILED") from exc
                return _response(202, {
                    "scenario_id": prior["scenario_id"],
                    "state": accepted["state"],
                    "idempotent_replay": True,
                })
            event_detail = ScenarioRequestedEvent.from_scenario_context(
                scenario_context, event_id=event_id
            ).to_dict()
            event_detail["owner_sub"] = sub
            try:
                publish_result = boto3.client(
                    "events", region_name=os.environ.get("AWS_REGION", "ap-south-1")
                ).put_events(Entries=[{
                    "Source": "railfrost.judge",
                    "DetailType": "ScenarioRequested",
                    "EventBusName": os.environ["RAILFROST_JUDGE_EVENT_BUS_NAME"],
                    "Detail": json.dumps(event_detail),
                }])
            except (BotoCoreError, ClientError) as exc:
                logger.error("Judge event publication failed", extra={"error_type": type(exc).__name__})
                repo.fail_scenario(sub, scenario_id, datetime.now(timezone.utc))
                return _response(503, {
                    "error": {
                        "code": "JUDGE_EVENT_PUBLISH_FAILED",
                        "message": "Judge scenario could not be queued; retry with a new idempotency key.",
                    }
                })
            if publish_result.get("FailedEntryCount", 0):
                logger.error("EventBridge rejected a Judge event.")
                repo.fail_scenario(sub, scenario_id, datetime.now(timezone.utc))
                return _response(503, {
                    "error": {
                        "code": "JUDGE_EVENT_PUBLISH_FAILED",
                        "message": "Judge scenario could not be queued; retry with a new idempotency key.",
                    }
                })
            return _response(202, {
                "scenario_id": meta["scenario_id"],
                "state": "ACCEPTED",
                "idempotent_replay": False,
            })

        if path == "/v1/judge/scenarios" and method == "GET":
            entries = repo.list_scenarios(sub)
            quota = repo.get_quota(sub, now)
            return _response(200, {
                "scenarios": [
                    {
                        "scenario_id": item["scenario_id"],
                        "state": item["state"],
                        "updated_at": item["updated_at"],
                        "occurred_at": item["occurred_at"],
                    }
                    for item in entries
                ],
                "quota": {
                    "scenarios_today": quota["scenarios_today"],
                    "scenarios_remaining_today": max(0, 5 - quota["scenarios_today"]),
                    "active_executions": quota["active_executions"],
                    "max_concurrent_executions": 2,
                },
            })

        match = re.fullmatch(r"/v1/judge/scenarios/([A-Za-z0-9_-]{2,64})(?:/results)?", path)
        if match and method == "GET":
            scenario_id = validate_opaque_id(match.group(1), "scenarioId")
            meta = repo.get_scenario(sub, scenario_id)
            if not meta:
                return _response(404, {"error": {"code": "SCENARIO_NOT_FOUND", "message": "Requested judge scenario does not exist."}})
            results = repo.get_results(sub, scenario_id)
            return _response(200, {
                "scenario_id": scenario_id,
                "state": meta["state"],
                "provenance": {
                    "data_mode": "SIMULATED",
                    "dataset_version": meta["dataset_version"],
                    "engine_bundle_version": meta["engine_bundle_version"],
                },
                "bundle": results["bundle"] if results else None,
            })

        return _response(405, {"error": {"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed."}})
    except ValueError as exc:
        code = str(exc)
        status = 401 if code in {
            "Unauthenticated", "JUDGE_CLIENT_REQUIRED", "JUDGE_GROUP_REQUIRED",
            "JUDGE_ID_TOKEN_REQUIRED",
        } else 400
        if code in {"JUDGE_SCENARIO_QUOTA_EXCEEDED"}:
            status = 429
        if code in {"JUDGE_SCENARIO_NOT_FOUND", "SCENARIO_NOT_FOUND"}:
            status = 404
        if code.startswith("JUDGE_") and code not in {
            "JUDGE_SCENARIO_QUOTA_EXCEEDED", "JUDGE_ID_TOKEN_REQUIRED",
        }:
            status = 400
        return _response(status, {"error": {"code": code, "message": code.replace("_", " ").lower()}})
    except Exception:
        return _response(500, {"error": {"code": "INTERNAL_ERROR", "message": "Judge request could not be completed."}})
