"""Cognito Lambda Triggers for Passenger auto-grouping and Command Center CUSTOM_AUTH.

- PostConfirmation_ConfirmSignUp: assigns self-registered passengers strictly to 'passenger' group.
- DefineAuthChallenge / CreateAuthChallenge / VerifyAuthChallengeResponse:
  enforces code-only 128-bit one-time hashed Command Center authentication for
  the single designated operator identity (10-minute expiry, 5 max attempts,
  single-use conditional DynamoDB consumption, zero plaintext code storage).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
import os
from typing import Any

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext
import boto3

from railfrost.domain.constants import OPERATOR_CODE_EXPIRY_SECONDS, OPERATOR_CODE_MAX_ATTEMPTS
from railfrost.provenance.freshness import format_utc_iso8601
from railfrost.repositories.simulation_repo import SimulationRepository

logger = Logger(service="railfrost-cognito-triggers", utc=True)

PASSENGER_GROUP_NAME = "passenger"
JUDGE_GROUP_NAME = "judge"


def _utc_now_iso() -> str:
    return format_utc_iso8601(datetime.now(timezone.utc))


def post_confirmation_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    cognito_client: Any | None = None,
) -> dict[str, Any]:
    """Assign newly confirmed self-registered Cognito users strictly to 'passenger' group."""
    _ = context
    trigger = str(event.get("triggerSource", ""))
    if trigger != "PostConfirmation_ConfirmSignUp":
        return event
    user_pool_id = str(event.get("userPoolId", "")).strip()
    username = str(event.get("userName", "")).strip()
    if not user_pool_id or not username:
        raise ValueError("Missing userPoolId or userName in PostConfirmation trigger.")

    client = cognito_client or boto3.client(
        "cognito-idp", region_name=os.environ.get("AWS_REGION", "ap-south-1")
    )
    # Never allow operator assignment from self-registration flow
    client.admin_add_user_to_group(
        UserPoolId=user_pool_id,
        Username=username,
        GroupName=PASSENGER_GROUP_NAME,
    )
    logger.info(
        "Assigned confirmed user to passenger group",
        extra={"trigger_source": trigger, "assigned_group": PASSENGER_GROUP_NAME},
    )
    return event


def judge_post_confirmation_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    cognito_client: Any | None = None,
) -> dict[str, Any]:
    """Assign confirmed self-registered accounts only to the isolated 'judge' group."""
    _ = context
    trigger = str(event.get("triggerSource", ""))
    if trigger != "PostConfirmation_ConfirmSignUp":
        return event
    request = event.get("request")
    attributes = request.get("userAttributes") if isinstance(request, dict) else None
    if (
        not isinstance(attributes, dict)
        or str(attributes.get("email_verified", "")).lower() != "true"
    ):
        raise ValueError("Judge email must be verified before group assignment.")

    user_pool_id = str(event.get("userPoolId", "")).strip()
    username = str(event.get("userName", "")).strip()
    if not user_pool_id or not username:
        raise ValueError("Missing userPoolId or userName in Judge PostConfirmation trigger.")

    client = cognito_client or boto3.client(
        "cognito-idp", region_name=os.environ.get("AWS_REGION", "ap-south-1")
    )
    client.admin_add_user_to_group(
        UserPoolId=user_pool_id,
        Username=username,
        GroupName=JUDGE_GROUP_NAME,
    )
    logger.info(
        "Assigned confirmed user to judge group",
        extra={"trigger_source": trigger, "assigned_group": JUDGE_GROUP_NAME},
    )
    return event


def define_auth_challenge_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
) -> dict[str, Any]:
    """Define CUSTOM_AUTH single-use Command Center Access Code state machine."""
    _ = context
    req = event.get("request", {})
    resp = event.setdefault("response", {})

    designated_operator = os.environ.get("RAILFROST_OPERATOR_USERNAME", "").strip()
    username = str(event.get("userName", "")).strip()

    if req.get("userNotFound"):
        resp["issueTokens"] = False
        resp["failAuthentication"] = True
        return event

    if not designated_operator or username != designated_operator:
        resp["issueTokens"] = False
        resp["failAuthentication"] = True
        return event

    session = list(req.get("session") or [])
    if not session:
        resp["challengeName"] = "CUSTOM_CHALLENGE"
        resp["issueTokens"] = False
        resp["failAuthentication"] = False
        return event

    last_step = session[-1]
    if last_step.get("challengeName") == "CUSTOM_CHALLENGE" and last_step.get("challengeResult") is True:
        resp["issueTokens"] = True
        resp["failAuthentication"] = False
        return event

    # Close session immediately after an incorrect attempt; per-code max attempts (5) are enforced in DynamoDB
    resp["issueTokens"] = False
    resp["failAuthentication"] = True
    return event


def create_auth_challenge_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
) -> dict[str, Any]:
    """Emit public challenge parameters without ever placing plaintext codes into Cognito metadata."""
    _ = context
    resp = event.setdefault("response", {})
    resp["publicChallengeParameters"] = {
        "challenge_type": "COMMAND_ACCESS_CODE",
        "expiry_seconds": str(OPERATOR_CODE_EXPIRY_SECONDS),
        "max_attempts": str(OPERATOR_CODE_MAX_ATTEMPTS),
        "entropy_bits": "128",
    }
    resp["privateChallengeParameters"] = {}
    resp["challengeMetadata"] = "RAILFROST_OPERATOR_ONE_TIME_CODE"
    return event


def verify_auth_challenge_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    sim_repo: SimulationRepository | None = None,
    now_fn: Callable[[], str] = _utc_now_iso,
) -> dict[str, Any]:
    """Verify submitted Command Center Access Code hash in DynamoDB & consume single-use."""
    _ = context
    req = event.get("request", {})
    resp = event.setdefault("response", {})
    username = str(event.get("userName", "")).strip()
    candidate = str(req.get("challengeAnswer", ""))

    designated_operator = os.environ.get("RAILFROST_OPERATOR_USERNAME", "").strip()
    if not designated_operator or username != designated_operator:
        resp["answerCorrect"] = False
        return event

    repo = sim_repo or SimulationRepository(
        table_name=os.environ.get("RAILFROST_TABLE_NAME", ""),
        region_name=os.environ.get("AWS_REGION", "ap-south-1"),
    )
    ok, reason = repo.verify_and_consume_operator_code(
        candidate_code=candidate,
        operator_username=username,
        now_utc=now_fn(),
    )
    logger.info(
        "Command Center CUSTOM_AUTH code verification evaluated",
        extra={"verified": ok, "reason_code": reason},
    )
    resp["answerCorrect"] = bool(ok)
    return event
