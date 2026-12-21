"""AWS Lambda HTTP API Gateway v2 handler for RAILFROST Command & Read endpoints.

Implements the RAILFROST v3.0 HTTP routes behind Amazon API Gateway HTTP API,
persisting accepted scenario state in DynamoDB, loading fixtures strictly from
private S3, publishing ``ScenarioRequested`` events to EventBridge with explicit
entry verification, enforcing fail-closed Cognito JWT designated operator
identity + ``OperatorCommandClient`` audience + ``operator`` group on scenario
submission and operator endpoints, isolating passenger accounts via
``PassengerJwtAuthorizer`` + ``passenger`` group, and keeping read-only GET
routes public.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import zipfile
from typing import Any
from uuid import uuid4

from aws_lambda_powertools import Logger, Metrics
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.typing import LambdaContext
import boto3
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.api.contracts import (
    CreateScenarioResponse,
    OperatorAcknowledgeResponse,
    PublicErrorResponse,
    ScenarioStatusResponse,
)
from railfrost.domain.constants import (
    DATASET_VERSION,
    DataMode,
    DisruptionSeverity,
    ENGINE_BUNDLE_VERSION,
    MAX_DAILY_AI_CALLS,
    MAX_DAILY_AI_CALLS_CEILING,
    MAX_DAILY_SIMULATION_CYCLES,
    MAX_DAILY_SIMULATION_CYCLES_CEILING,
    MAX_DAILY_SIMULATION_RUNS,
    MAX_DAILY_SIMULATION_RUNS_CEILING,
    MAX_HTTP_PAYLOAD_BYTES,
    MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY,
    MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY_CEILING,
    MAX_JUDGE_CONCURRENT_EXECUTIONS,
    MAX_JUDGE_CONCURRENT_EXECUTIONS_CEILING,
    MAX_JUDGE_SCENARIOS_PER_DAY,
    MAX_JUDGE_SCENARIOS_PER_DAY_CEILING,
    MAX_MONTHLY_AI_CALLS,
    MAX_MONTHLY_AI_CALLS_CEILING,
    MAX_MONTHLY_SIMULATION_CYCLES,
    MAX_MONTHLY_SIMULATION_CYCLES_CEILING,
    PipelineStage,
    SCHEMA_VERSION,
    SIMULATION_BUNDLE_VERSION,
    SIMULATION_DATASET_VERSION,
    ScenarioLifecycleState,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    DatasetLoadError,
    EventPublishError,
    ForbiddenError,
    IdempotencyConflictError,
    PayloadTooLargeError,
    PersistenceError,
    PrivacyViolationError,
    QuotaExceededError,
    RailfrostError,
    ResourceNotFoundError,
    UnauthorizedError,
    UnsupportedMediaTypeError,
)
from railfrost.events.contracts import ScenarioRequestedEvent
from railfrost.events.publisher import EventBridgePublisher
from railfrost.provenance.envelope import ProvenanceEnvelope
from railfrost.provenance.freshness import (
    FreshnessStatus,
    evaluate_source_freshness,
    format_utc_iso8601,
    normalize_utc_iso8601,
)
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository
from railfrost.repositories.s3_fixtures import CorridorDatasetBundle, S3FixtureRepository
from railfrost.repositories.simulation_repo import (
    SimulationRepository,
)
from railfrost.schemas.simulation import CycleIncidentPlan, parse_simulation_run_config
from railfrost.sources.gtfs_static import parse_gtfs_archive
from railfrost.sources.schedule_catalog import (
    GtfsScheduleCatalog,
    ScheduleAuthorization,
)
from railfrost.schemas.scenario import (
    DisruptionSpec,
    PassengerRoutingPreferences,
    ScenarioContext,
    ServiceLegSnapshot,
    StationGraphReference,
    TransferRequirement,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
    assert_no_forbidden_pii,
    validate_opaque_id,
)

import hashlib

logger = Logger(service="railfrost-command", utc=True)
metrics = Metrics(namespace="RAILFROST", service="railfrost-command")

_RE_SCENARIO = re.compile(r"^/v1/scenarios/(?P<scenario_id>[^/]+)$")
_RE_CORRIDOR = re.compile(r"^/v1/corridors/(?P<corridor_id>[^/]+)$")
_RE_STATION_ZONES = re.compile(r"^/v1/stations/(?P<station_id>[^/]+)/zones$")
_RE_STATION_FACILITIES = re.compile(r"^/v1/stations/(?P<station_id>[^/]+)/facilities$")
_RE_OPERATOR_ACK = re.compile(
    r"^/v1/operator/scenarios/(?P<scenario_id>[^/]+)/acknowledge$"
)
_RE_OPERATOR_SIM_STOP = re.compile(
    r"^/v1(?:/operator)?/simulations/(?P<run_id>[^/]+)/stop$"
)
_RE_OPERATOR_SIM_PAUSE = re.compile(
    r"^/v1(?:/operator)?/simulations/(?P<run_id>[^/]+)/pause$"
)
_RE_OPERATOR_SIM_RESUME = re.compile(
    r"^/v1(?:/operator)?/simulations/(?P<run_id>[^/]+)/resume$"
)
_RE_OPERATOR_SIM_RUN = re.compile(r"^/v1/operator/simulations/(?P<run_id>[^/]+)$")
_RE_PASSENGER_JOURNEY = re.compile(r"^/v1/passenger/journeys/(?P<journey_id>[^/]+)$")
_RE_PASSENGER_ITINERARY = re.compile(r"^/v1/passenger/itineraries/(?P<journey_id>[^/]+)$")
_RE_JUDGE_SCENARIO = re.compile(r"^/v1/judge/scenarios/(?P<scenario_id>[^/]+)$")
_RE_JUDGE_RESULTS = re.compile(
    r"^/v1/judge/scenarios/(?P<scenario_id>[^/]+)/results$"
)

_STATUS_MAP: tuple[tuple[type[RailfrostError], int], ...] = (
    (UnauthorizedError, 401),
    (ForbiddenError, 403),
    (ResourceNotFoundError, 404),
    (IdempotencyConflictError, 409),
    (PayloadTooLargeError, 413),
    (UnsupportedMediaTypeError, 415),
    (QuotaExceededError, 429),
    (EventPublishError, 502),
    (DatasetLoadError, 502),
    (PersistenceError, 503),
    (ContractValidationError, 400),
)

_DEFAULT_PROVENANCE_LIMITATIONS = [
    "All schedules, disruptions, zone counts, and accessibility topologies are synthetic or demo fixtures.",
    "Outputs provide advisory passenger risk and guidance policy checks only; never signalling or dispatch.",
]


def _utc_now_iso() -> str:
    return format_utc_iso8601(datetime.now(timezone.utc))


def _default_id_factory(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


def _bounded_int_env(name: str, default: int, *, ceiling: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
    except ValueError:
        return default
    return max(1, min(ceiling, parsed))


@dataclass(slots=True)
class CommandRuntime:
    """Dependency container for Command & Read Lambda HTTP API routes."""

    table_name: str
    fixtures_bucket: str
    event_bus_name: str
    region_name: str
    repo: DynamoDBScenarioRepository
    s3_repo: S3FixtureRepository
    publisher: EventBridgePublisher
    sqs_client: Any | None = None
    dlq_url: str | None = None
    expected_dataset_version: str = DATASET_VERSION
    expected_engine_bundle_version: str = ENGINE_BUNDLE_VERSION
    now_fn: Callable[[], str] = _utc_now_iso
    id_factory: Callable[[str], str] = _default_id_factory
    expected_operator_username: str = "railfrost-command-operator"
    expected_operator_client_id: str = "operator-command-client"
    expected_passenger_client_id: str = "passenger-user-client"
    expected_judge_client_id: str = "judge-workspace-client"
    sim_repo: SimulationRepository | None = None
    dataset_bundle_cache: Any | None = None
    schedule_catalog: GtfsScheduleCatalog | None = None
    scheduled_trip_lookup_fn: Callable[[str, str], Mapping[str, Any] | None] | None = None
    sim_cycle_queue_url: str | None = None
    max_daily_sim_runs: int = MAX_DAILY_SIMULATION_RUNS
    max_daily_sim_cycles: int = MAX_DAILY_SIMULATION_CYCLES
    max_daily_ai_calls: int = MAX_DAILY_AI_CALLS
    max_monthly_sim_cycles: int = MAX_MONTHLY_SIMULATION_CYCLES
    max_monthly_ai_calls: int = MAX_MONTHLY_AI_CALLS
    max_judge_scenarios_per_day: int = MAX_JUDGE_SCENARIOS_PER_DAY
    max_global_judge_scenarios_per_day: int = MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY
    max_judge_concurrent_executions: int = MAX_JUDGE_CONCURRENT_EXECUTIONS

    def get_sim_repo(self) -> SimulationRepository:
        if self.sim_repo is not None:
            return self.sim_repo
        return SimulationRepository(
            table_name=self.table_name,
            dynamodb_client=self.repo.client,
            region_name=self.region_name,
        )

    def get_dataset_bundle(self) -> Any:
        """Load the validated synthetic dataset once per warm Lambda runtime."""
        if self.dataset_bundle_cache is None:
            self.dataset_bundle_cache = self.s3_repo.load_dataset_bundle(
                self.expected_dataset_version
            )
        return self.dataset_bundle_cache

    @classmethod
    def from_env(
        cls,
        *,
        dynamodb_client: Any | None = None,
        s3_client: Any | None = None,
        events_client: Any | None = None,
        sqs_client: Any | None = None,
        now_fn: Callable[[], str] = _utc_now_iso,
        id_factory: Callable[[str], str] = _default_id_factory,
    ) -> "CommandRuntime":
        region_name = os.environ.get("AWS_REGION", "ap-south-1").strip() or "ap-south-1"
        table_name = os.environ.get("RAILFROST_TABLE_NAME", "").strip()
        fixtures_bucket = os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip()
        event_bus_name = os.environ.get("RAILFROST_EVENT_BUS_NAME", "").strip()
        dlq_url = os.environ.get("RAILFROST_DLQ_URL", "").strip() or None
        sim_cycle_queue_url = os.environ.get("RAILFROST_SIM_CYCLE_QUEUE_URL", "").strip() or None
        # RAILFROST product data mode is synthetic-only.
        # The HMRL archive is retained as an unused technical reference;
        # it must never be loaded into the passenger product runtime.
        schedule_catalog = None

        expected_dataset = (
            os.environ.get("RAILFROST_DATASET_VERSION", DATASET_VERSION).strip()
            or DATASET_VERSION
        )
        expected_bundle = (
            os.environ.get("RAILFROST_ENGINE_BUNDLE_VERSION", ENGINE_BUNDLE_VERSION).strip()
            or ENGINE_BUNDLE_VERSION
        )
        in_lambda = bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip())
        expected_op_username = (
            os.environ["RAILFROST_OPERATOR_USERNAME"].strip()
            if "RAILFROST_OPERATOR_USERNAME" in os.environ
            else ("" if in_lambda else "railfrost-command-operator")
        )
        expected_op_client_id = (
            os.environ["RAILFROST_OPERATOR_COMMAND_CLIENT_ID"].strip()
            if "RAILFROST_OPERATOR_COMMAND_CLIENT_ID" in os.environ
            else ("" if in_lambda else "operator-command-client")
        )
        expected_pax_client_id = (
            os.environ["RAILFROST_PASSENGER_CLIENT_ID"].strip()
            if "RAILFROST_PASSENGER_CLIENT_ID" in os.environ
            else ("" if in_lambda else "passenger-user-client")
        )
        expected_judge_client_id = (
            os.environ["RAILFROST_JUDGE_CLIENT_ID"].strip()
            if "RAILFROST_JUDGE_CLIENT_ID" in os.environ
            else ("" if in_lambda else "judge-workspace-client")
        )

        ddb = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        s3 = s3_client or boto3.client("s3", region_name=region_name)
        eb = events_client or boto3.client("events", region_name=region_name)
        sqs = sqs_client or (
            boto3.client("sqs", region_name=region_name)
            if (dlq_url or sim_cycle_queue_url)
            else None
        )

        return cls(
            table_name=table_name,
            fixtures_bucket=fixtures_bucket,
            event_bus_name=event_bus_name,
            region_name=region_name,
            repo=DynamoDBScenarioRepository(
                table_name=table_name,
                dynamodb_client=ddb,
                region_name=region_name,
            ),
            s3_repo=S3FixtureRepository(
                bucket_name=fixtures_bucket,
                s3_client=s3,
                region_name=region_name,
            ),
            publisher=EventBridgePublisher(
                event_bus_name=event_bus_name,
                events_client=eb,
                region_name=region_name,
            ),
            sqs_client=sqs,
            dlq_url=dlq_url,
            expected_dataset_version=expected_dataset,
            expected_engine_bundle_version=expected_bundle,
            now_fn=now_fn,
            id_factory=id_factory,
            expected_operator_username=expected_op_username,
            expected_operator_client_id=expected_op_client_id,
            expected_passenger_client_id=expected_pax_client_id,
            expected_judge_client_id=expected_judge_client_id,
            sim_repo=SimulationRepository(
                table_name=table_name,
                dynamodb_client=ddb,
                region_name=region_name,
            )
            if table_name
            else None,
            schedule_catalog=schedule_catalog,
            sim_cycle_queue_url=sim_cycle_queue_url,
            max_daily_sim_runs=_bounded_int_env(
                "RAILFROST_MAX_DAILY_SIM_RUNS",
                MAX_DAILY_SIMULATION_RUNS,
                ceiling=MAX_DAILY_SIMULATION_RUNS_CEILING,
            ),
            max_daily_sim_cycles=_bounded_int_env(
                "RAILFROST_MAX_DAILY_SIM_CYCLES",
                MAX_DAILY_SIMULATION_CYCLES,
                ceiling=MAX_DAILY_SIMULATION_CYCLES_CEILING,
            ),
            max_daily_ai_calls=_bounded_int_env(
                "RAILFROST_MAX_DAILY_AI_CALLS",
                MAX_DAILY_AI_CALLS,
                ceiling=MAX_DAILY_AI_CALLS_CEILING,
            ),
            max_monthly_sim_cycles=_bounded_int_env(
                "RAILFROST_MAX_MONTHLY_SIM_CYCLES",
                MAX_MONTHLY_SIMULATION_CYCLES,
                ceiling=MAX_MONTHLY_SIMULATION_CYCLES_CEILING,
            ),
            max_monthly_ai_calls=_bounded_int_env(
                "RAILFROST_MAX_MONTHLY_AI_CALLS",
                MAX_MONTHLY_AI_CALLS,
                ceiling=MAX_MONTHLY_AI_CALLS_CEILING,
            ),
            max_judge_scenarios_per_day=_bounded_int_env(
                "RAILFROST_MAX_JUDGE_SCENARIOS_PER_DAY",
                MAX_JUDGE_SCENARIOS_PER_DAY,
                ceiling=MAX_JUDGE_SCENARIOS_PER_DAY_CEILING,
            ),
            max_global_judge_scenarios_per_day=_bounded_int_env(
                "RAILFROST_MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY",
                MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY,
                ceiling=MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY_CEILING,
            ),
            max_judge_concurrent_executions=_bounded_int_env(
                "RAILFROST_MAX_JUDGE_CONCURRENT_EXECUTIONS",
                MAX_JUDGE_CONCURRENT_EXECUTIONS,
                ceiling=MAX_JUDGE_CONCURRENT_EXECUTIONS_CEILING,
            ),
        )


def _json_response(status_code: int, body: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(dict(body), ensure_ascii=False, allow_nan=False),
    }


def _error_response(
    status_code: int,
    *,
    error_code: str,
    message: str,
    provenance: ProvenanceEnvelope | None = None,
) -> dict[str, Any]:
    payload = PublicErrorResponse(
        error_code=error_code,
        message=message,
        provenance=provenance,
    ).to_dict()
    return _json_response(status_code, payload)


def _lowercase_headers(raw_headers: Any) -> dict[str, str]:
    if not isinstance(raw_headers, Mapping):
        return {}
    return {str(k).lower(): str(v) for k, v in raw_headers.items()}


def _parse_json_body(
    event: Mapping[str, Any], headers: Mapping[str, str]
) -> dict[str, Any]:
    content_type = headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/json":
        raise UnsupportedMediaTypeError(
            "UNSUPPORTED_MEDIA_TYPE",
            "Content-Type must be application/json.",
        )

    raw_body = event.get("body")
    if raw_body is None:
        raise ContractValidationError("EMPTY_REQUEST_BODY", "Request body is required.")
    if not isinstance(raw_body, str):
        raise ContractValidationError(
            "INVALID_REQUEST_BODY", "Request body must be a UTF-8 JSON string."
        )

    if len(raw_body.encode("utf-8")) > MAX_HTTP_PAYLOAD_BYTES * 2:
        raise PayloadTooLargeError(
            "PAYLOAD_TOO_LARGE",
            f"Request payload exceeds {MAX_HTTP_PAYLOAD_BYTES} bytes.",
        )

    if event.get("isBase64Encoded"):
        try:
            decoded_bytes = base64.b64decode(raw_body, validate=True)
        except Exception as exc:
            raise ContractValidationError(
                "INVALID_BASE64_BODY", "Base64 request body is invalid."
            ) from exc
    else:
        decoded_bytes = raw_body.encode("utf-8")

    if len(decoded_bytes) > MAX_HTTP_PAYLOAD_BYTES:
        raise PayloadTooLargeError(
            "PAYLOAD_TOO_LARGE",
            f"Request payload exceeds {MAX_HTTP_PAYLOAD_BYTES} bytes.",
        )

    try:
        parsed = json.loads(decoded_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractValidationError(
            "INVALID_JSON", "Request body does not contain valid UTF-8 JSON."
        ) from exc

    if not isinstance(parsed, dict):
        raise ContractValidationError(
            "INVALID_JSON_OBJECT", "JSON request body must be an object."
        )
    assert_no_forbidden_pii(parsed, "request_body")
    return parsed


def _parse_cognito_groups(raw_groups: Any) -> set[str]:
    if raw_groups is None:
        return set()
    if isinstance(raw_groups, (list, tuple, set)):
        out: set[str] = set()
        for item in raw_groups:
            if isinstance(item, str) and item.strip():
                out.add(item.strip())
        return out
    if not isinstance(raw_groups, str):
        return set()
    text = raw_groups.strip()
    if not text:
        return set()
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return set()
        tokens = [tok.strip().strip("'\"") for tok in re.split(r"[\s,]+", inner)]
        return {t for t in tokens if t}
    return {t for t in re.split(r"[\s,]+", text) if t}


def _require_authenticated_jwt(event: Mapping[str, Any]) -> Mapping[str, Any]:
    """Validate Cognito JWT claims presence without logging subjects or tokens."""
    req_ctx = event.get("requestContext")
    if not isinstance(req_ctx, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Cognito user authentication is required.")
    authorizer = req_ctx.get("authorizer")
    if not isinstance(authorizer, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Cognito user authentication is required.")
    jwt_block = authorizer.get("jwt")
    if not isinstance(jwt_block, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Cognito JWT claims are missing.")
    claims = jwt_block.get("claims")
    if not isinstance(claims, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Cognito JWT claims are malformed.")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise UnauthorizedError("UNAUTHORIZED", "Cognito JWT subject claim is missing.")
    return claims


def _extract_cognito_username_claim(claims: Mapping[str, Any]) -> str | None:
    """Extract designated username from Cognito ID/Access claims safely."""
    has_cog_user = "cognito:username" in claims and claims.get("cognito:username") is not None
    has_user = "username" in claims and claims.get("username") is not None
    cog_user: str | None = None
    plain_user: str | None = None

    if has_cog_user:
        raw = claims.get("cognito:username")
        if not isinstance(raw, str) or not raw.strip():
            raise ForbiddenError(
                "DESIGNATED_OPERATOR_REQUIRED",
                "Token username claim is missing or malformed.",
            )
        cog_user = raw.strip()
    if has_user:
        raw = claims.get("username")
        if not isinstance(raw, str) or not raw.strip():
            raise ForbiddenError(
                "DESIGNATED_OPERATOR_REQUIRED",
                "Token username claim is missing or malformed.",
            )
        plain_user = raw.strip()
    if cog_user is not None and plain_user is not None and cog_user != plain_user:
        raise ForbiddenError(
            "DESIGNATED_OPERATOR_REQUIRED",
            "Token username claims are inconsistent.",
        )
    return cog_user if cog_user is not None else plain_user


def _verify_token_client_audience(
    claims: Mapping[str, Any],
    expected_client_id: str,
    *,
    error_code: str,
    error_message: str,
    allow_omitted: bool = False,
) -> None:
    """Fail-closed validation of Cognito aud / client_id claims."""
    raw_token_use = claims.get("token_use")
    token_use: str | None = None
    if raw_token_use is not None:
        if not isinstance(raw_token_use, str) or raw_token_use.strip() not in {"id", "access"}:
            raise ForbiddenError(error_code, error_message)
        token_use = raw_token_use.strip()

    has_aud = "aud" in claims and claims.get("aud") is not None
    has_cid = "client_id" in claims and claims.get("client_id") is not None
    aud_values: list[str] = []
    client_id_val: str | None = None

    if has_aud:
        raw_aud = claims.get("aud")
        if isinstance(raw_aud, str):
            if not raw_aud.strip():
                raise ForbiddenError(error_code, error_message)
            aud_values = [raw_aud.strip()]
        elif isinstance(raw_aud, (list, tuple)) and len(raw_aud) > 0:
            for entry in raw_aud:
                if not isinstance(entry, str) or not entry.strip():
                    raise ForbiddenError(error_code, error_message)
                aud_values.append(entry.strip())
        else:
            raise ForbiddenError(error_code, error_message)

    if has_cid:
        raw_cid = claims.get("client_id")
        if not isinstance(raw_cid, str) or not raw_cid.strip():
            raise ForbiddenError(error_code, error_message)
        client_id_val = raw_cid.strip()

    if not aud_values and client_id_val is None:
        if allow_omitted:
            return
        raise ForbiddenError(error_code, error_message)

    if aud_values and client_id_val is not None and client_id_val not in aud_values:
        raise ForbiddenError(error_code, error_message)

    if token_use == "id":
        if not aud_values or expected_client_id not in aud_values:
            raise ForbiddenError(error_code, error_message)
        return
    if token_use == "access":
        if client_id_val != expected_client_id:
            raise ForbiddenError(error_code, error_message)
        return

    if aud_values and expected_client_id not in aud_values:
        raise ForbiddenError(error_code, error_message)
    if client_id_val is not None and client_id_val != expected_client_id:
        raise ForbiddenError(error_code, error_message)


def _require_operator_jwt(
    event: Mapping[str, Any], runtime: CommandRuntime | None = None
) -> str:
    """Validate Cognito JWT claims, designated identity, Command client, and 'operator' group."""
    claims = _require_authenticated_jwt(event)
    groups = _parse_cognito_groups(claims.get("cognito:groups"))
    if "operator" not in groups:
        raise ForbiddenError(
            "OPERATOR_GROUP_REQUIRED",
            "Authenticated account does not belong to the 'operator' group.",
        )

    if runtime is None:
        raise ForbiddenError(
            "OPERATOR_AUTH_MISCONFIGURED",
            "Operator command authorization runtime configuration is unavailable.",
        )
    expected_username = runtime.expected_operator_username.strip()
    expected_client_id = runtime.expected_operator_client_id.strip()
    if not expected_username or not expected_client_id:
        raise ForbiddenError(
            "OPERATOR_AUTH_MISCONFIGURED",
            "Designated operator username or Command Center client ID is not configured.",
        )

    _verify_token_client_audience(
        claims,
        expected_client_id,
        error_code="OPERATOR_CLIENT_REQUIRED",
        error_message="Token was not issued for the designated Command Center client.",
        allow_omitted=False,
    )

    username = _extract_cognito_username_claim(claims)
    if username != expected_username:
        raise ForbiddenError(
            "DESIGNATED_OPERATOR_REQUIRED",
            "Authenticated identity does not match the designated Command Center operator.",
        )
    return "operator"


def _require_passenger_jwt(
    event: Mapping[str, Any], runtime: CommandRuntime | None = None
) -> str:
    """Validate Cognito JWT claims and strict 'passenger' group isolation without logging sub."""
    claims = _require_authenticated_jwt(event)
    groups = _parse_cognito_groups(claims.get("cognito:groups"))
    if "passenger" not in groups:
        raise ForbiddenError(
            "PASSENGER_GROUP_REQUIRED",
            "Authenticated account does not belong to the 'passenger' group.",
        )
    if runtime is not None:
        expected_pax_client_id = runtime.expected_passenger_client_id.strip()
        in_lambda = bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "").strip())
        if expected_pax_client_id:
            _verify_token_client_audience(
                claims,
                expected_pax_client_id,
                error_code="PASSENGER_CLIENT_REQUIRED",
                error_message="Token was not issued for the designated Passenger application client.",
                allow_omitted=not in_lambda,
            )
        elif in_lambda:
            raise ForbiddenError(
                "PASSENGER_CLIENT_REQUIRED",
                "Passenger application client ID is not configured.",
            )
    passenger_sub = str(claims.get("sub", "")).strip()
    if not passenger_sub:
        raise UnauthorizedError("UNAUTHORIZED", "Cognito passenger subject is missing.")
    return passenger_sub


def _require_judge_jwt(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> str:
    """Validate the dedicated Judge authorizer claims and return the owner subject."""
    claims = _require_authenticated_jwt(event)
    if "judge" not in _parse_cognito_groups(claims.get("cognito:groups")):
        raise ForbiddenError(
            "JUDGE_GROUP_REQUIRED",
            "Authenticated account does not belong to the 'judge' group.",
        )
    expected_client_id = runtime.expected_judge_client_id.strip()
    if not expected_client_id:
        raise ForbiddenError(
            "JUDGE_CLIENT_REQUIRED",
            "Judge application client ID is not configured.",
        )
    _verify_token_client_audience(
        claims,
        expected_client_id,
        error_code="JUDGE_CLIENT_REQUIRED",
        error_message="Token was not issued for the designated Judge application client.",
        allow_omitted=False,
    )
    return validate_opaque_id(str(claims["sub"]), field_name="judge_sub")


def _build_read_provenance(
    *,
    payload: Mapping[str, Any],
    dataset_bundle: CorridorDatasetBundle,
    generated_at: str,
    freshness_status: FreshnessStatus,
    extra_limitations: list[str] | None = None,
) -> dict[str, Any]:
    digest = hashlib.sha256(canonical_json_dumps(payload).encode("utf-8")).hexdigest()
    limitations = list(dataset_bundle.metadata.get("limitations") or [])
    for item in extra_limitations or []:
        if item not in limitations:
            limitations.append(item)
    return ProvenanceEnvelope(
        data_mode=DataMode.DEMO_DATA,
        dataset_version=dataset_bundle.dataset_version,
        engine_bundle_version=ENGINE_BUNDLE_VERSION,
        generated_at=normalize_utc_iso8601(generated_at),
        input_hash=digest,
        freshness_status=freshness_status,
        limitations=limitations or list(_DEFAULT_PROVENANCE_LIMITATIONS),
    ).to_dict()


def _build_scenario_context_and_route(
    *,
    body: Mapping[str, Any],
    scenario_id: str,
    now_utc: str,
    runtime: CommandRuntime,
) -> tuple[ScenarioContext, str, str]:
    dataset_version = str(body.get("dataset_version") or runtime.expected_dataset_version).strip()
    if dataset_version != runtime.expected_dataset_version:
        raise ContractValidationError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{dataset_version}'. Expected '{runtime.expected_dataset_version}'.",
        )
    bundle_version = str(
        body.get("engine_bundle_version") or runtime.expected_engine_bundle_version
    ).strip()
    if bundle_version != runtime.expected_engine_bundle_version:
        raise ContractValidationError(
            "UNSUPPORTED_ENGINE_BUNDLE_VERSION",
            f"Unsupported engine_bundle_version '{bundle_version}'.",
        )

    raw_mode = str(body.get("data_mode") or DataMode.SIMULATED.value).strip()
    try:
        data_mode = DataMode(raw_mode)
    except ValueError as exc:
        raise ContractValidationError(
            "INVALID_DATA_MODE",
            f"Unsupported data_mode '{raw_mode}'.",
        ) from exc

    corridor_id = validate_opaque_id(
        str(body.get("corridor_id", "")), field_name="corridor_id"
    )
    occurred_at = normalize_utc_iso8601(str(body.get("occurred_at") or now_utc))

    raw_disruption = body.get("disruption")
    if not isinstance(raw_disruption, Mapping):
        raise ContractValidationError(
            "MISSING_DISRUPTION", "'disruption' object is required."
        )
    try:
        severity = DisruptionSeverity(str(raw_disruption.get("severity", "")).strip())
    except ValueError as exc:
        raise ContractValidationError(
            "INVALID_DISRUPTION_SEVERITY",
            "disruption.severity must be LOW, MEDIUM, HIGH, or SEVERE.",
        ) from exc

    allowed_disruption_keys = {
        "disruption_type",
        "severity",
        "seed_delay_minutes",
        "origin_station_id",
        "affected_service_id",
    }
    unknown_disruption_keys = set(raw_disruption.keys()) - allowed_disruption_keys
    if unknown_disruption_keys:
        raise ContractValidationError(
            "UNEXPECTED_DISRUPTION_FIELD",
            f"Unsupported fields in disruption: {sorted(unknown_disruption_keys)}.",
        )

    disruption = DisruptionSpec(
        disruption_type=str(raw_disruption.get("disruption_type", "")).strip(),
        severity=severity,
        seed_delay_minutes=raw_disruption.get("seed_delay_minutes"),  # validated in ScenarioContext
        origin_station_id=str(raw_disruption.get("origin_station_id", "")).strip(),
        affected_service_id=str(raw_disruption.get("affected_service_id", "")).strip(),
    )

    dataset_bundle = runtime.s3_repo.load_dataset_bundle(dataset_version)
    corridor_payload = dataset_bundle.get_corridor_payload(corridor_id)

    raw_unknown = body.get("include_unknown_fixtures", True)
    if not isinstance(raw_unknown, bool):
        raise ContractValidationError(
            "INVALID_BOOLEAN_FLAG",
            "'include_unknown_fixtures' must be a boolean.",
        )
    include_unknown_fixtures = raw_unknown
    service_ts_override = body.get("service_source_timestamp")
    effective_svc_ts = (
        normalize_utc_iso8601(str(service_ts_override))
        if service_ts_override is not None
        else str(dataset_bundle.services.get("source_timestamp"))
    )

    if "service_timeline" in body:
        raw_timeline = body["service_timeline"]
        if not isinstance(raw_timeline, list) or not raw_timeline:
            raise ContractValidationError(
                "INVALID_SERVICE_TIMELINE",
                "service_timeline must be a non-empty list of leg snapshots.",
            )
        service_timeline = []
        for item in raw_timeline:
            if not isinstance(item, Mapping):
                raise ContractValidationError(
                    "INVALID_SERVICE_LEG",
                    "Each service_timeline entry must be an object.",
                )
            service_timeline.append(ServiceLegSnapshot(**dict(item)))
    else:
        service_timeline = [
            ServiceLegSnapshot(
                service_id=svc["service_id"],
                leg_index=leg["leg_index"],
                from_station_id=leg["from_station_id"],
                to_station_id=leg["to_station_id"],
                scheduled_departure_utc=leg["scheduled_departure_utc"],
                scheduled_arrival_utc=leg["scheduled_arrival_utc"],
                scheduled_dwell_minutes=leg["scheduled_dwell_minutes"],
                minimum_turnaround_minutes=leg["minimum_turnaround_minutes"],
                source_id=dataset_bundle.services["source_id"],
                source_timestamp=effective_svc_ts,
            )
            for svc in corridor_payload["services"]
            for leg in svc["legs"]
        ]

    if "station_graph_ref" in body:
        raw_gref = body["station_graph_ref"]
        if not isinstance(raw_gref, Mapping):
            raise ContractValidationError(
                "INVALID_STATION_GRAPH_REF",
                "station_graph_ref must be an object.",
            )
        station_graph_ref = StationGraphReference(**dict(raw_gref))
        target_graph = dataset_bundle.get_station_graph(station_graph_ref.station_id)
    else:
        requested_graph_station = str(
            body.get("station_graph_id")
            or dataset_bundle.station_graphs["station_graphs"][0]["station_id"]
        ).strip()
        target_graph = dataset_bundle.get_station_graph(requested_graph_station)
        station_graph_ref = StationGraphReference(
            station_id=target_graph["station_id"],
            graph_version=target_graph["graph_version"],
            dataset_version=dataset_version,
            source_id=dataset_bundle.station_graphs["source_id"],
            source_timestamp=dataset_bundle.station_graphs["source_timestamp"],
        )

    valid_node_ids = {
        node.get("node_id")
        for node in target_graph.get("nodes", [])
        if isinstance(node, Mapping)
    }
    origin_node_id = validate_opaque_id(
        str(body.get("origin_node_id") or "NODE-PF-1"), field_name="origin_node_id"
    )
    destination_node_id = validate_opaque_id(
        str(body.get("destination_node_id") or "NODE-PF-2"),
        field_name="destination_node_id",
    )
    if origin_node_id not in valid_node_ids:
        raise ContractValidationError(
            "UNKNOWN_ORIGIN_NODE",
            f"origin_node_id '{origin_node_id}' does not exist in station graph '{target_graph['station_id']}'.",
        )
    if destination_node_id not in valid_node_ids:
        raise ContractValidationError(
            "UNKNOWN_DESTINATION_NODE",
            f"destination_node_id '{destination_node_id}' does not exist in station graph '{target_graph['station_id']}'.",
        )

    if "transfer_requirements" in body:
        raw_tp = body["transfer_requirements"]
        if not isinstance(raw_tp, Mapping):
            raise ContractValidationError(
                "INVALID_TRANSFER_REQUIREMENTS",
                "transfer_requirements must be an object.",
            )
        transfer_req = TransferRequirement(**dict(raw_tp))
    else:
        tp = corridor_payload["default_transfer_policy"]
        transfer_req = TransferRequirement(
            from_service_id=tp["from_service_id"],
            to_service_id=tp["to_service_id"],
            transfer_station_id=tp["transfer_station_id"],
            connecting_departure_utc=tp["connecting_departure_utc"],
            minimum_transfer_minutes=tp["minimum_transfer_minutes"],
            source_id=tp["source_id"],
            source_timestamp=tp["source_timestamp"],
        )

    raw_prefs = body.get("passenger_routing_preferences")
    if raw_prefs is None:
        prefs = PassengerRoutingPreferences(
            step_free_required=True,
            avoid_crowded_zones=True,
        )
    elif isinstance(raw_prefs, Mapping):
        allowed_pref_keys = {"step_free_required", "avoid_crowded_zones"}
        unknown_pref_keys = set(raw_prefs.keys()) - allowed_pref_keys
        if unknown_pref_keys:
            raise ContractValidationError(
                "UNEXPECTED_PREFERENCE_FIELD",
                f"Unsupported fields in passenger_routing_preferences: {sorted(unknown_pref_keys)}.",
            )
        prefs = PassengerRoutingPreferences(
            step_free_required=raw_prefs.get("step_free_required", True),
            avoid_crowded_zones=raw_prefs.get("avoid_crowded_zones", True),
        )
    else:
        raise ContractValidationError(
            "INVALID_ROUTING_PREFERENCES",
            "passenger_routing_preferences must be an object.",
        )

    if "capacity_metadata" in body:
        raw_caps = body["capacity_metadata"]
        if not isinstance(raw_caps, list) or not raw_caps:
            raise ContractValidationError(
                "INVALID_CAPACITY_METADATA",
                "capacity_metadata must be a non-empty list.",
            )
        capacities = [ZoneCapacityMetadata(**dict(c)) for c in raw_caps]
    else:
        capacities = [
            ZoneCapacityMetadata(
                station_id=st["station_id"],
                zone_id=zone["zone_id"],
                configured_capacity=zone["configured_capacity"],
                capacity_source=zone["capacity_source"],
                source_id=zone["source_id"],
                source_timestamp=zone["source_timestamp"],
            )
            for st in corridor_payload["stations"]
            for zone in st["zones"]
            if include_unknown_fixtures or zone["configured_capacity"] != "UNKNOWN"
        ]
    included_capacity_zones = {(c.station_id, c.zone_id) for c in capacities}

    if "zone_baseline_data" in body:
        raw_bases = body["zone_baseline_data"]
        if not isinstance(raw_bases, list) or not raw_bases:
            raise ContractValidationError(
                "INVALID_ZONE_BASELINE_DATA",
                "zone_baseline_data must be a non-empty list.",
            )
        baselines = [ZoneBaselineSnapshot(**dict(b)) for b in raw_bases]
    else:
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
            for item in dataset_bundle.baseline_counts["zone_baselines"]
            if include_unknown_fixtures
            or (
                item["occupancy_baseline"] != "UNKNOWN"
                and (item["station_id"], item["zone_id"]) in included_capacity_zones
            )
        ]

    try:
        context = ScenarioContext.create(
            scenario_id=scenario_id,
            corridor_id=corridor_id,
            occurred_at=occurred_at,
            disruption=disruption,
            service_timeline=service_timeline,
            station_graph_ref=station_graph_ref,
            transfer_requirements=transfer_req,
            passenger_routing_preferences=prefs,
            zone_baseline_data=baselines,
            capacity_metadata=capacities,
            data_mode=data_mode,
            dataset_version=dataset_version,
            engine_bundle_version=bundle_version,
        )
    except TypeError as exc:
        raise ContractValidationError(
            "INVALID_SCENARIO_PAYLOAD",
            "One or more scenario payload objects contain invalid fields.",
        ) from exc

    return context, origin_node_id, destination_node_id



def _resolve_synthetic_disruption_body(
    body: dict[str, Any],
    now_utc: str,
    runtime: CommandRuntime,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    raw_gen = body.get("synthetic_disruption_request")
    if raw_gen is None:
        return body, None
    if not isinstance(raw_gen, Mapping):
        raise ContractValidationError(
            "INVALID_SYNTHETIC_DISRUPTION_REQUEST",
            "synthetic_disruption_request must be an object.",
        )
    if "disruption" in body:
        raise ContractValidationError(
            "AMBIGUOUS_DISRUPTION_INPUT",
            "Provide either 'disruption' or 'synthetic_disruption_request', not both.",
        )

    from railfrost.network.synthetic_timetable import (
        SyntheticTimetableError,
        generate_synthetic_disruption_scenario,
    )

    corridor_id = str(body.get("corridor_id") or "CORRIDOR-DEMO-01").strip()
    dataset_version = str(body.get("dataset_version") or "demo-corridor-v1").strip()
    service_date = str(raw_gen.get("service_date") or now_utc[:10]).strip()
    scenario_seed = str(raw_gen.get("scenario_seed") or "").strip()
    disruption_types = raw_gen.get("disruption_types")
    if not isinstance(disruption_types, list) or not disruption_types:
        raise ContractValidationError(
            "INVALID_SYNTHETIC_DISRUPTION_TYPES",
            "synthetic_disruption_request.disruption_types must be a non-empty list.",
        )
    severity = str(raw_gen.get("severity") or "MODERATE").strip()

    try:
        generated = generate_synthetic_disruption_scenario(
            scenario_seed=scenario_seed,
            service_date=service_date,
            corridor_id=corridor_id,
            disruption_types=disruption_types,
            severity=severity,
            dataset_version=dataset_version,
        )
    except SyntheticTimetableError as exc:
        raise ContractValidationError("INVALID_SYNTHETIC_DISRUPTION", str(exc)) from exc

    severity_map = {
        "LOW": "LOW",
        "MODERATE": "MODERATE",
        "MEDIUM": "MODERATE",
        "HIGH": "HIGH",
        "SEVERE": "SEVERE",
        "CASCADING": "SEVERE",
    }
    mapped_severity = severity_map.get(generated["severity"], "MODERATE")

    bundle = runtime.s3_repo.load_dataset_bundle(dataset_version)
    corridor_payload = bundle.get_corridor_payload(corridor_id)
    default_station = str(raw_gen.get("origin_station_id") or corridor_payload["stations"][0]["station_id"])
    default_service = str(raw_gen.get("affected_service_id") or corridor_payload["services"][0]["service_id"])

    merged = dict(body)
    merged.pop("synthetic_disruption_request", None)
    merged["corridor_id"] = corridor_id
    merged["dataset_version"] = dataset_version
    merged["disruption"] = {
        "disruption_type": "+".join(generated["disruption_types"]),
        "severity": mapped_severity,
        "seed_delay_minutes": int(generated["estimated_delay_minutes"]),
        "origin_station_id": default_station,
        "affected_service_id": default_service,
    }
    return merged, generated


def _handle_post_scenarios(
    event: Mapping[str, Any],
    headers: Mapping[str, str],
    runtime: CommandRuntime,
    *,
    judge_sub: str | None = None,
) -> dict[str, Any]:
    if judge_sub is None:
        _require_operator_jwt(event, runtime)
    else:
        authenticated_sub = _require_judge_jwt(event, runtime)
        if authenticated_sub != judge_sub:
            raise ForbiddenError("JUDGE_OWNER_MISMATCH", "Judge identity is invalid.")
    body = _parse_json_body(event, headers)
    clean_idem: str | None = None
    if judge_sub is not None:
        allowed_judge_fields = {
            "corridor_id",
            "occurred_at",
            "disruption",
            "include_unknown_fixtures",
            "passenger_routing_preferences",
            "origin_node_id",
            "destination_node_id",
            "dataset_version",
            "engine_bundle_version",
            "data_mode",
        }
        unknown_fields = set(body) - allowed_judge_fields
        if unknown_fields:
            raise ContractValidationError(
                "UNEXPECTED_JUDGE_SCENARIO_FIELD",
                f"Unsupported judge scenario fields: {sorted(unknown_fields)}.",
            )
        if body.get("data_mode", DataMode.SIMULATED.value) != DataMode.SIMULATED.value:
            raise ContractValidationError(
                "JUDGE_SYNTHETIC_DATA_ONLY",
                "Judge scenarios must use SIMULATED synthetic data.",
            )
        if (
            body.get("dataset_version", runtime.expected_dataset_version)
            != runtime.expected_dataset_version
            or body.get("engine_bundle_version", runtime.expected_engine_bundle_version)
            != runtime.expected_engine_bundle_version
        ):
            raise ContractValidationError(
                "JUDGE_DATASET_VERSION_UNSUPPORTED",
                "Judge scenarios must use the configured validated synthetic dataset and engine bundle.",
            )
        idem_header = headers.get("idempotency-key")
        if not idem_header or not idem_header.strip():
            raise ContractValidationError(
                "IDEMPOTENCY_KEY_REQUIRED",
                "Judge scenario submissions require an Idempotency-Key header.",
            )
        clean_idem = validate_opaque_id(
            idem_header.strip(), field_name="Idempotency-Key"
        )
        body = {
            **body,
            "data_mode": DataMode.SIMULATED.value,
            "dataset_version": runtime.expected_dataset_version,
            "engine_bundle_version": runtime.expected_engine_bundle_version,
        }
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    scenario_id = validate_opaque_id(
        runtime.id_factory("scn"), field_name="scenario_id"
    )
    event_id = validate_opaque_id(runtime.id_factory("evt"), field_name="event_id")

    body, generated_disruption = _resolve_synthetic_disruption_body(
        body=body,
        now_utc=now_utc,
        runtime=runtime,
    )
    context, origin_node_id, destination_node_id = _build_scenario_context_and_route(
        body=body,
        scenario_id=scenario_id,
        now_utc=now_utc,
        runtime=runtime,
    )

    idempotency_key_header = headers.get("idempotency-key")
    if judge_sub is not None and clean_idem is not None:
        prior = runtime.repo.get_judge_api_idempotency(
            judge_sub, clean_idem, now_utc=now_utc
        )
        if prior is not None:
            if prior.get("input_hash") != context.input_hash:
                raise IdempotencyConflictError(
                    "JUDGE_IDEMPOTENCY_KEY_CONFLICT",
                    "Idempotency-Key was already used for different judge scenario inputs.",
                )
            prior_meta = runtime.repo.get_scenario_record(str(prior["scenario_id"]))
            if prior_meta.get("owner_sub") != judge_sub or prior_meta.get("owner_role") != "JUDGE":
                raise ResourceNotFoundError(
                    "SCENARIO_NOT_FOUND", "Requested judge scenario does not exist."
                )
            prior_state = str(prior_meta.get("state", ScenarioLifecycleState.ACCEPTED.value))
            if prior_state == ScenarioLifecycleState.FAILED.value:
                raise IdempotencyConflictError(
                    "JUDGE_IDEMPOTENCY_PRIOR_FAILED",
                    "This judge submission failed; use a new Idempotency-Key.",
                )
            provenance = ProvenanceEnvelope(
                data_mode=DataMode(str(prior_meta["data_mode"])),
                dataset_version=str(prior_meta["dataset_version"]),
                engine_bundle_version=str(prior_meta["engine_bundle_version"]),
                generated_at=normalize_utc_iso8601(str(prior_meta["updated_at"])),
                input_hash=str(prior_meta["input_hash"]),
                freshness_status=FreshnessStatus(str(prior_meta["freshness_status"])),
                limitations=list(prior_meta.get("limitations") or _DEFAULT_PROVENANCE_LIMITATIONS),
            )
            replay = CreateScenarioResponse(
                scenario_id=str(prior["scenario_id"]),
                state=ScenarioLifecycleState(prior_state),
                provenance=provenance,
            ).to_dict()
            replay.update(
                {
                    "event_id": str(prior["event_id"]),
                    "idempotent_replay": True,
                }
            )
            return _json_response(202, replay)
    elif idempotency_key_header is not None and idempotency_key_header.strip():
        clean_idem = validate_opaque_id(
            idempotency_key_header.strip(), field_name="Idempotency-Key"
        )
        prior = runtime.repo.reserve_api_idempotency(
            clean_idem,
            scenario_id=scenario_id,
            event_id=event_id,
            input_hash=context.input_hash,
            now_utc=now_utc,
        )
        if prior is not None:
            prior_meta = runtime.repo.get_scenario_record(prior["scenario_id"])
            prior_state = str(prior_meta.get("state", ScenarioLifecycleState.ACCEPTED.value))
            if prior_state == ScenarioLifecycleState.FAILED.value:
                raise IdempotencyConflictError(
                    "IDEMPOTENCY_PRIOR_FAILED",
                    "Idempotency-Key matches a failed scenario submission; use a new Idempotency-Key.",
                )
            provenance = ProvenanceEnvelope(
                data_mode=DataMode(str(prior_meta["data_mode"])),
                dataset_version=str(prior_meta["dataset_version"]),
                engine_bundle_version=str(prior_meta["engine_bundle_version"]),
                generated_at=normalize_utc_iso8601(str(prior_meta["updated_at"])),
                input_hash=str(prior_meta["input_hash"]),
                freshness_status=FreshnessStatus(str(prior_meta["freshness_status"])),
                limitations=list(prior_meta.get("limitations") or _DEFAULT_PROVENANCE_LIMITATIONS),
            )
            return _json_response(
                202,
                {
                    **CreateScenarioResponse(
                        scenario_id=str(prior["scenario_id"]),
                        state=ScenarioLifecycleState(prior_state),
                        provenance=provenance,
                    ).to_dict(),
                    "event_id": str(prior["event_id"]),
                    "idempotent_replay": True,
                },
            )

    runtime.repo.create_initial_scenario(
        context=context,
        event_id=event_id,
        origin_node_id=origin_node_id,
        destination_node_id=destination_node_id,
        now_utc=now_utc,
        judge_sub=judge_sub,
        judge_idempotency_key=clean_idem if judge_sub is not None else None,
        max_judge_scenarios_per_day=(
            runtime.max_judge_scenarios_per_day if judge_sub is not None else None
        ),
        max_global_judge_scenarios_per_day=(
            runtime.max_global_judge_scenarios_per_day if judge_sub is not None else None
        ),
        max_judge_concurrent_executions=(
            runtime.max_judge_concurrent_executions if judge_sub is not None else None
        ),
    )
    logger.info(
        "Scenario accepted in DynamoDB",
        extra={
            "stage": PipelineStage.COMMAND_ACCEPTED.value,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "dataset_version": context.dataset_version,
            "engine_bundle_version": context.engine_bundle_version,
        },
    )

    scenario_event = ScenarioRequestedEvent.from_scenario_context(
        context,
        event_id=event_id,
        schema_version=SCHEMA_VERSION,
    )

    try:
        eb_event_id = runtime.publisher.publish_scenario_requested(scenario_event)
    except EventPublishError as exc:
        fail_ts = normalize_utc_iso8601(runtime.now_fn())
        try:
            runtime.repo.update_command_publish_status(
                scenario_id=scenario_id,
                occurred_at=context.occurred_at,
                published=False,
                event_id=event_id,
                now_utc=fail_ts,
                failure_reason_code=exc.error_code,
            )
        except PersistenceError:
            logger.error(
                "Failed to persist EventBridge publish failure status",
                extra={
                    "stage": PipelineStage.EVENTBRIDGE_PUBLISH_FAILED.value,
                    "scenario_id": scenario_id,
                    "event_id": event_id,
                    "failure_reason_code": exc.error_code,
                },
            )
        if judge_sub is not None:
            runtime.repo.release_judge_execution(scenario_id, now_utc=fail_ts)
        logger.error(
            "EventBridge PutEvents rejected scenario event",
            extra={
                "stage": PipelineStage.EVENTBRIDGE_PUBLISH_FAILED.value,
                "scenario_id": scenario_id,
                "event_id": event_id,
                "failure_reason_code": exc.error_code,
            },
        )
        metrics.add_metric(
            name="EventBridgePublishFailure", unit=MetricUnit.Count, value=1
        )
        raise

    publish_ts = normalize_utc_iso8601(runtime.now_fn())
    runtime.repo.update_command_publish_status(
        scenario_id=scenario_id,
        occurred_at=context.occurred_at,
        published=True,
        event_id=event_id,
        now_utc=publish_ts,
        eventbridge_event_id=eb_event_id,
    )
    logger.info(
        "EventBridge ScenarioRequested accepted",
        extra={
            "stage": PipelineStage.EVENTBRIDGE_PUBLISH_ACCEPTED.value,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "eventbridge_event_id": eb_event_id,
        },
    )
    metrics.add_metric(name="ScenarioAccepted", unit=MetricUnit.Count, value=1)

    provenance = ProvenanceEnvelope(
        data_mode=context.data_mode,
        dataset_version=context.dataset_version,
        engine_bundle_version=context.engine_bundle_version,
        generated_at=publish_ts,
        input_hash=context.input_hash,
        freshness_status=context.overall_freshness_status,
        limitations=list(_DEFAULT_PROVENANCE_LIMITATIONS),
    )
    resp = CreateScenarioResponse(
        scenario_id=scenario_id,
        state=ScenarioLifecycleState.ACCEPTED,
        provenance=provenance,
    ).to_dict()
    resp["event_id"] = event_id
    resp["eventbridge_event_id"] = eb_event_id
    resp["pipeline_telemetry"] = [
        {
            "stage": PipelineStage.COMMAND_ACCEPTED.value,
            "timestamp": now_utc,
            "status": "SUCCEEDED",
        },
        {
            "stage": PipelineStage.EVENTBRIDGE_PUBLISH_ACCEPTED.value,
            "timestamp": publish_ts,
            "status": "SUCCEEDED",
            "event_id": event_id,
            "eventbridge_event_id": eb_event_id,
        },
    ]
    return _json_response(202, resp)


def _handle_get_judge_scenarios(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    judge_sub = _require_judge_jwt(event, runtime)
    entries = runtime.repo.list_judge_scenarios(judge_sub)
    quota = runtime.repo.get_judge_quota(judge_sub, normalize_utc_iso8601(runtime.now_fn())[:10])
    return _json_response(
        200,
        {
            "scenarios": [
                {
                    "scenario_id": str(item["scenario_id"]),
                    "occurred_at": str(item.get("occurred_at") or ""),
                    "state": str(item.get("state") or ScenarioLifecycleState.ACCEPTED.value),
                    "freshness_status": str(item.get("freshness_status") or "UNKNOWN"),
                    "updated_at": str(item.get("updated_at") or ""),
                }
                for item in entries
            ],
            "quota": {
                "scenarios_today": quota["scenarios_today"],
                "scenarios_remaining_today": max(
                    0, runtime.max_judge_scenarios_per_day - quota["scenarios_today"]
                ),
                "active_executions": quota["active_executions"],
                "max_concurrent_executions": runtime.max_judge_concurrent_executions,
            },
        },
    )


def _handle_get_judge_scenario(
    scenario_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    judge_sub = _require_judge_jwt(event, runtime)
    clean_id = validate_opaque_id(scenario_id, field_name="scenarioId")
    meta = runtime.repo.get_scenario_record(clean_id)
    if meta.get("owner_role") != "JUDGE" or meta.get("owner_sub") != judge_sub:
        raise ResourceNotFoundError(
            "SCENARIO_NOT_FOUND", "Requested judge scenario does not exist."
        )
    return _handle_get_scenario(clean_id, runtime, allow_judge=True)


def _handle_get_scenario(
    scenario_id: str, runtime: CommandRuntime, *, allow_judge: bool = False
) -> dict[str, Any]:
    clean_id = validate_opaque_id(scenario_id, field_name="scenarioId")
    record_bundle = runtime.repo.get_scenario_bundle(clean_id)
    meta = record_bundle["meta"]
    if meta.get("owner_role") == "JUDGE" and not allow_judge:
        raise ResourceNotFoundError(
            "SCENARIO_NOT_FOUND", "Requested scenario does not exist."
        )
    summary = record_bundle["summary"]
    engines = record_bundle["engines"]

    provenance = ProvenanceEnvelope(
        data_mode=DataMode(str(meta["data_mode"])),
        dataset_version=str(meta["dataset_version"]),
        engine_bundle_version=str(meta["engine_bundle_version"]),
        generated_at=normalize_utc_iso8601(
            str((summary or meta).get("generated_at") or meta["updated_at"])
        ),
        input_hash=str(meta["input_hash"]),
        freshness_status=FreshnessStatus(
            str((summary or meta).get("freshness_status") or meta["freshness_status"])
        ),
        limitations=list(
            (summary or meta).get("limitations") or _DEFAULT_PROVENANCE_LIMITATIONS
        ),
    )
    state = ScenarioLifecycleState(str(meta["state"]))
    base_dict = ScenarioStatusResponse(
        scenario_id=clean_id,
        state=state,
        provenance=provenance,
        bundle=None,
    ).to_dict()

    base_dict["event_id"] = meta.get("event_id")
    base_dict["corridor_id"] = meta.get("corridor_id")
    base_dict["occurred_at"] = meta.get("occurred_at")
    base_dict["created_at"] = meta.get("created_at")
    base_dict["updated_at"] = meta.get("updated_at")
    base_dict["route_query"] = meta.get("route_query")
    base_dict["pipeline_telemetry"] = meta.get("pipeline_telemetry", [])
    base_dict["operator_acknowledgements"] = meta.get("operator_acknowledgements", [])
    if meta.get("failure_reason_code"):
        base_dict["failure_reason_code"] = meta["failure_reason_code"]
    if meta.get("last_error_code"):
        base_dict["last_error_code"] = meta["last_error_code"]
    if meta.get("retry_count") is not None:
        base_dict["retry_count"] = meta["retry_count"]
    if meta.get("max_receive_count") is not None:
        base_dict["max_receive_count"] = meta["max_receive_count"]
    if meta.get("dlq_archived") is not None:
        base_dict["dlq_archived"] = meta["dlq_archived"]
    if meta.get("dlq_archived_at"):
        base_dict["dlq_archived_at"] = meta["dlq_archived_at"]

    if summary is not None and all(engines.values()):
        base_dict["bundle"] = {
            "summary": summary,
            "engines": engines,
        }
    return _json_response(200, base_dict)


def _handle_get_corridor(
    corridor_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    clean_corridor = validate_opaque_id(corridor_id, field_name="corridorId")
    query_params = event.get("queryStringParameters") or {}
    requested_version = str(
        (query_params.get("dataset_version") if isinstance(query_params, Mapping) else None)
        or runtime.expected_dataset_version
    ).strip()
    if requested_version not in {runtime.expected_dataset_version, SIMULATION_DATASET_VERSION}:
        raise ContractValidationError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{requested_version}'.",
        )
    if requested_version == SIMULATION_DATASET_VERSION:
        _require_operator_jwt(event, runtime)
    bundle = runtime.s3_repo.load_dataset_bundle(requested_version)
    corridor_payload = bundle.get_corridor_payload(clean_corridor)
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    src_id = bundle.services.get("source_id")
    src_ts = bundle.services.get("source_timestamp")
    freshness = evaluate_source_freshness(src_id, src_ts, now_utc).freshness_status
    provenance = _build_read_provenance(
        payload=corridor_payload,
        dataset_bundle=bundle,
        generated_at=now_utc,
        freshness_status=freshness,
    )
    return _json_response(200, {**corridor_payload, **provenance})


def _handle_get_station_zones(
    station_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    clean_station = validate_opaque_id(station_id, field_name="stationId")
    query_params = event.get("queryStringParameters") or {}
    requested_version = str(
        (query_params.get("dataset_version") if isinstance(query_params, Mapping) else None)
        or runtime.expected_dataset_version
    ).strip()
    if requested_version not in {runtime.expected_dataset_version, SIMULATION_DATASET_VERSION}:
        raise ContractValidationError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{requested_version}'.",
        )
    if requested_version == SIMULATION_DATASET_VERSION:
        _require_operator_jwt(event, runtime)
    bundle = runtime.s3_repo.load_dataset_bundle(requested_version)
    zones_payload = bundle.get_station_zones_payload(clean_station)
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    src_id = bundle.baseline_counts.get("source_id")
    src_ts = bundle.baseline_counts.get("source_timestamp")
    freshness = evaluate_source_freshness(src_id, src_ts, now_utc).freshness_status
    provenance = _build_read_provenance(
        payload=zones_payload,
        dataset_bundle=bundle,
        generated_at=now_utc,
        freshness_status=freshness,
    )
    return _json_response(200, {**zones_payload, **provenance})


def _handle_operator_overview(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    _require_operator_jwt(event, runtime)
    query_params = event.get("queryStringParameters") or {}
    raw_limit = (
        query_params.get("limit", 25) if isinstance(query_params, Mapping) else 25
    )
    try:
        limit = int(raw_limit)
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(
            "INVALID_QUERY_LIMIT", "'limit' must be an integer between 1 and 100."
        ) from exc

    items = runtime.repo.list_operator_overview(limit=limit)
    dlq_archived = runtime.repo.list_dlq_archived_events(limit=limit)
    dlq_sim_cycles = [
        item for item in dlq_archived if item.get("entity_type") == "SIMULATION_CYCLE_DLQ"
    ]
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    dlq_status: dict[str, Any] = {
        "configured": bool(runtime.dlq_url),
        "archived_dlq_count": len(dlq_archived),
        "archived_simulation_dlq_count": len(dlq_sim_cycles),
        "dlq_exhausted_scenarios": dlq_archived,
        "dlq_exhausted_simulation_cycles": dlq_sim_cycles,
    }
    if runtime.sqs_client is not None and runtime.dlq_url:
        try:
            attrs = runtime.sqs_client.get_queue_attributes(
                QueueUrl=runtime.dlq_url,
                AttributeNames=[
                    "ApproximateNumberOfMessages",
                    "ApproximateNumberOfMessagesNotVisible",
                ],
            ).get("Attributes", {})
            dlq_status.update(
                {
                    "status": "AVAILABLE",
                    "approximate_messages": int(
                        attrs.get("ApproximateNumberOfMessages", 0)
                    ),
                    "approximate_in_flight": int(
                        attrs.get("ApproximateNumberOfMessagesNotVisible", 0)
                    ),
                }
            )
        except (ClientError, BotoCoreError):
            dlq_status.update({"status": "UNAVAILABLE"})
    else:
        dlq_status["status"] = "NOT_CONFIGURED"

    dlq_status["exhausted_detected"] = bool(
        len(dlq_archived) > 0 or dlq_status.get("approximate_messages", 0) > 0
    )

    payload = {
        "scenarios": items,
        "count": len(items),
        "failed_count": sum(
            1 for item in items if item.get("state") == ScenarioLifecycleState.FAILED.value
        ),
        "retry_pending_count": sum(
            1
            for item in items
            if item.get("state") == ScenarioLifecycleState.RETRY_PENDING.value
        ),
        "dlq_status": dlq_status,
    }
    digest = hashlib.sha256(canonical_json_dumps(payload).encode("utf-8")).hexdigest()
    provenance = ProvenanceEnvelope(
        data_mode=DataMode.DEMO_DATA,
        dataset_version=runtime.expected_dataset_version,
        engine_bundle_version=runtime.expected_engine_bundle_version,
        generated_at=now_utc,
        input_hash=digest,
        freshness_status=FreshnessStatus.FRESH,
        limitations=list(_DEFAULT_PROVENANCE_LIMITATIONS),
    ).to_dict()
    return _json_response(200, {**payload, **provenance})


def _handle_operator_acknowledge(
    scenario_id: str,
    event: Mapping[str, Any],
    headers: Mapping[str, str],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    role = _require_operator_jwt(event, runtime)
    clean_id = validate_opaque_id(scenario_id, field_name="scenarioId")
    body = _parse_json_body(event, headers)

    action = str(body.get("action") or "ACKNOWLEDGE").strip().upper()
    note = str(body.get("note", "")).strip()
    if not note:
        raise ContractValidationError(
            "MISSING_ACKNOWLEDGEMENT_NOTE",
            "Operator acknowledgement requires a non-empty 'note'.",
        )
    if len(note) > 500:
        raise ContractValidationError(
            "ACKNOWLEDGEMENT_NOTE_TOO_LONG",
            "Operator 'note' must not exceed 500 characters.",
        )

    meta = runtime.repo.get_scenario_record(clean_id)
    if meta.get("owner_role") == "JUDGE":
        raise ResourceNotFoundError(
            "SCENARIO_NOT_FOUND", "Requested scenario does not exist."
        )
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    extra: dict[str, Any] = {}

    if action == "REPROCESS_FAILED_SCENARIO":
        if meta.get("state") != ScenarioLifecycleState.FAILED.value:
            raise IdempotencyConflictError(
                "SCENARIO_NOT_IN_FAILED_STATE",
                "Explicit recovery REPROCESS_FAILED_SCENARIO requires a terminal FAILED scenario.",
            )
        raw_context = meta.get("scenario_context")
        if not isinstance(raw_context, Mapping):
            raise PersistenceError(
                "MISSING_SCENARIO_CONTEXT",
                "Stored scenario lacks context required for operator recovery.",
            )
        recovery_event_id = validate_opaque_id(
            runtime.id_factory("evt"), field_name="event_id"
        )
        context = ScenarioContext.from_dict(
            raw_context, evaluation_reference_time=str(meta["occurred_at"])
        )
        recovery_event = ScenarioRequestedEvent.from_scenario_context(
            context,
            event_id=recovery_event_id,
            schema_version=SCHEMA_VERSION,
        )
        runtime.repo.reopen_failed_scenario_for_recovery(
            scenario_id=clean_id,
            occurred_at=context.occurred_at,
            new_event_id=recovery_event_id,
            note=note,
            acknowledged_by_role=role,
            now_utc=now_utc,
        )
        try:
            eb_event_id = runtime.publisher.publish_scenario_requested(recovery_event)
        except EventPublishError as exc:
            try:
                runtime.repo.update_command_publish_status(
                    scenario_id=clean_id,
                    occurred_at=context.occurred_at,
                    published=False,
                    event_id=recovery_event_id,
                    now_utc=normalize_utc_iso8601(runtime.now_fn()),
                    failure_reason_code=exc.error_code,
                )
            except PersistenceError:
                pass
            raise

        runtime.repo.update_command_publish_status(
            scenario_id=clean_id,
            occurred_at=context.occurred_at,
            published=True,
            event_id=recovery_event_id,
            now_utc=normalize_utc_iso8601(runtime.now_fn()),
            eventbridge_event_id=eb_event_id,
        )
        metrics.add_metric(
            name="OperatorRecoveryTriggered", unit=MetricUnit.Count, value=1
        )
        provenance = ProvenanceEnvelope(
            data_mode=DataMode(str(meta["data_mode"])),
            dataset_version=str(meta["dataset_version"]),
            engine_bundle_version=str(meta["engine_bundle_version"]),
            generated_at=now_utc,
            input_hash=str(meta["input_hash"]),
            freshness_status=FreshnessStatus(str(meta["freshness_status"])),
            limitations=list(meta.get("limitations") or _DEFAULT_PROVENANCE_LIMITATIONS),
        )
        resp_payload = OperatorAcknowledgeResponse(
            scenario_id=clean_id,
            acknowledged=True,
            acknowledged_at=now_utc,
            acknowledged_by_role=role,
            note=note,
            provenance=provenance,
        ).to_dict()
        resp_payload.update(
            {
                "action": "REPROCESS_FAILED_SCENARIO",
                "state": ScenarioLifecycleState.ACCEPTED.value,
                "recovery_event_id": recovery_event_id,
                "eventbridge_event_id": eb_event_id,
            }
        )
        return _json_response(200, resp_payload)

    if action == "REPLAY_DUPLICATE_EVENT":
        original_event_id = validate_opaque_id(
            str(meta.get("event_id", "")), field_name="event_id"
        )
        raw_context = meta.get("scenario_context")
        if not isinstance(raw_context, Mapping):
            raise PersistenceError(
                "MISSING_SCENARIO_CONTEXT",
                "Stored scenario lacks context required for controlled event replay.",
            )
        context = ScenarioContext.from_dict(
            raw_context, evaluation_reference_time=str(meta["occurred_at"])
        )
        replay_event = ScenarioRequestedEvent.from_scenario_context(
            context,
            event_id=original_event_id,
            schema_version=SCHEMA_VERSION,
        )
        eb_event_id = runtime.publisher.publish_scenario_requested(replay_event)
        extra = {
            "replayed_event_id": original_event_id,
            "eventbridge_event_id": eb_event_id,
        }
        metrics.add_metric(
            name="OperatorDuplicateEventReplay", unit=MetricUnit.Count, value=1
        )
    elif action != "ACKNOWLEDGE":
        raise ContractValidationError(
            "UNSUPPORTED_OPERATOR_ACTION",
            "Supported operator actions are ACKNOWLEDGE, REPLAY_DUPLICATE_EVENT, and REPROCESS_FAILED_SCENARIO.",
        )

    runtime.repo.record_operator_acknowledgement(
        scenario_id=clean_id,
        action=action,
        note=note,
        acknowledged_by_role=role,
        now_utc=now_utc,
        extra=extra,
    )
    logger.info(
        "Operator action recorded",
        extra={
            "scenario_id": clean_id,
            "action": action,
            "acknowledged_by_role": role,
        },
    )

    provenance = ProvenanceEnvelope(
        data_mode=DataMode(str(meta["data_mode"])),
        dataset_version=str(meta["dataset_version"]),
        engine_bundle_version=str(meta["engine_bundle_version"]),
        generated_at=now_utc,
        input_hash=str(meta["input_hash"]),
        freshness_status=FreshnessStatus(str(meta["freshness_status"])),
        limitations=list(meta.get("limitations") or _DEFAULT_PROVENANCE_LIMITATIONS),
    )
    response_payload = OperatorAcknowledgeResponse(
        scenario_id=clean_id,
        acknowledged=True,
        acknowledged_at=now_utc,
        acknowledged_by_role=role,
        note=note,
        provenance=provenance,
    ).to_dict()
    response_payload["action"] = action
    response_payload.update(extra)
    return _json_response(200, response_payload)


def _sim_provenance(
    *, payload: Mapping[str, Any], generated_at: str, freshness: FreshnessStatus = FreshnessStatus.FRESH
) -> dict[str, Any]:
    digest = hashlib.sha256(canonical_json_dumps(payload).encode("utf-8")).hexdigest()
    return ProvenanceEnvelope(
        data_mode=DataMode.SIMULATED,
        dataset_version=SIMULATION_DATASET_VERSION,
        engine_bundle_version=SIMULATION_BUNDLE_VERSION,
        generated_at=normalize_utc_iso8601(generated_at),
        input_hash=digest,
        freshness_status=freshness,
        limitations=[
            "Synthetic 5-train, 2-platform, 500-passenger corridor simulation; no live Indian Railways/NTES/CRIS telemetry.",
            "SageMaker GBDT forecasts and Bedrock analyses are bounded simulation tools; Alert Gate retains deterministic passenger gating.",
        ],
    ).to_dict()


def _sanitize_operator_record(record: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in record.items():
        if key in {"PK", "SK", "expires_at", "journey_code_hash", "journey_access_code"}:
            continue
        if isinstance(val, Mapping):
            out[key] = _sanitize_operator_record(val)
        elif isinstance(val, list):
            out[key] = [
                _sanitize_operator_record(item) if isinstance(item, Mapping) else item
                for item in val
            ]
        else:
            out[key] = val
    return out


def _sanitize_passenger_service_updates(raw_services: Any) -> list[dict[str, Any]]:
    """Return at most 2 passenger-friendly service advisories without internal IDs or fleet counts."""
    if not isinstance(raw_services, list):
        return []
    sanitized: list[dict[str, Any]] = []
    for item in raw_services[:2]:
        if not isinstance(item, Mapping):
            continue
        label = str(item.get("service_label") or item.get("service_name") or "Corridor Service").strip()
        if label.upper().startswith("DEMO-SVC-") or not label:
            label = "Corridor Train Service"
        entry: dict[str, Any] = {"service_label": label}
        delay_val = item.get("predicted_hub_delay_minutes", item.get("delay_minutes"))
        if delay_val is not None:
            entry["predicted_hub_delay_minutes"] = delay_val
        arrival_val = item.get("predicted_arrival_utc")
        if isinstance(arrival_val, str) and arrival_val.strip():
            entry["predicted_arrival_utc"] = arrival_val.strip()
        sanitized.append(entry)
    return sanitized


def _sanitize_passenger_run_summary(
    meta: Mapping[str, Any], *, joined_record: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Strictly project human-safe journey guidance scoped to the passenger without internal simulation config."""
    raw_view = meta.get("latest_passenger_view")
    advisory: dict[str, Any] | None = None
    safe_disclosure = (
        "Synthetic corridor demonstration updates only; not live Indian Railways, NTES, or CRIS feeds."
    )
    if isinstance(raw_view, Mapping):
        freshness = str(
            raw_view.get("freshness_status") or raw_view.get("freshness_state") or "UNKNOWN"
        )
        raw_services = raw_view.get("service_updates") or raw_view.get("services")
        services = (
            _sanitize_passenger_service_updates(raw_services)
            if freshness != FreshnessStatus.STALE.value
            else []
        )
        crowding_summary = str(
            raw_view.get("crowding_summary")
            or (
                "Station concourse crowding information is currently unavailable."
                if freshness != FreshnessStatus.FRESH.value
                else "Monitor station platform indicators before boarding."
            )
        )
        raw_acc_state = str(
            raw_view.get("accessibility_state")
            or raw_view.get("accessible_route_status")
            or "UNKNOWN"
        )
        # Never promote generic ROUTE_FOUND to STEP_FREE_VERIFIED without FRESH + verified path steps
        verified_steps = raw_view.get("verified_path_steps")
        has_verified_steps = isinstance(verified_steps, list) and len(verified_steps) > 0
        if freshness == FreshnessStatus.STALE.value:
            accessibility_state = "STALE"
        elif raw_acc_state == "CONFLICTED":
            accessibility_state = "CONFLICTED"
        elif (
            freshness == FreshnessStatus.FRESH.value
            and raw_acc_state == "STEP_FREE_VERIFIED"
            and has_verified_steps
        ):
            accessibility_state = "STEP_FREE_VERIFIED"
        elif raw_acc_state == "UNAVAILABLE":
            accessibility_state = "UNAVAILABLE"
        elif raw_acc_state == "NO_KNOWN_STEP_FREE_ROUTE":
            accessibility_state = "NO_KNOWN_STEP_FREE_ROUTE"
        else:
            accessibility_state = "UNKNOWN"

        advisory = {
            "occurred_at": str(raw_view.get("occurred_at") or raw_view.get("updated_at") or ""),
            "incident_title": str(
                raw_view.get("incident_title")
                or raw_view.get("advisory_title")
                or "Corridor Condition Update"
            ),
            "severity": str(raw_view.get("severity", "UNKNOWN")),
            "freshness_status": freshness,
            "stale_warning": raw_view.get("stale_warning"),
            "service_updates": services,
            "transfer_status": str(
                raw_view.get("transfer_status") or raw_view.get("connection_status") or "UNKNOWN"
            ),
            "transfer_explanation": str(
                raw_view.get("transfer_explanation")
                or "Check station departure indicators for connecting train margins."
            ),
            "crowding_summary": crowding_summary,
            "accessible_route_status": accessibility_state,
            "accessibility_state": accessibility_state,
            "accessible_route_explanation": str(
                raw_view.get("accessible_route_explanation")
                or raw_view.get("accessibility_notice")
                or ""
            ),
            "verified_path_steps": verified_steps if accessibility_state == "STEP_FREE_VERIFIED" else [],
            "passenger_information_allowed": bool(
                raw_view.get(
                    "passenger_information_allowed",
                    raw_view.get("guidance_available", False),
                )
            ),
            "passenger_guidance_headline": str(
                raw_view.get("passenger_guidance_headline")
                or raw_view.get("status_headline")
                or "Journey Status Pending"
            ),
            "passenger_guidance_detail": str(
                raw_view.get("passenger_guidance_detail")
                or raw_view.get("status_detail")
                or "Waiting for verified corridor assessment."
            ),
            "data_disclaimer": safe_disclosure,
        }

    out: dict[str, Any] = {
        "run_id": str(meta.get("run_id", "")),
        "corridor_label": "Winter Fog Rail Corridor",
        "state": str(meta.get("state", "UNKNOWN")),
        "state_version": int(meta.get("state_version", 1)),
        "updated_at": str(meta.get("updated_at") or meta.get("started_at") or ""),
        "persisted_at": str(meta.get("persisted_at") or meta.get("updated_at") or meta.get("started_at") or ""),
        "joined": joined_record is not None,
        "passenger_advisory": advisory,
        "synthetic_disclosure": safe_disclosure,
    }
    if joined_record is not None:
        out["joined_at"] = str(joined_record.get("joined_at", ""))
        out["step_free_required"] = bool(joined_record.get("step_free_required", True))
        out["avoid_crowded_zones"] = bool(joined_record.get("avoid_crowded_zones", True))
    return out


def _handle_operator_start_simulation(
    event: Mapping[str, Any],
    headers: Mapping[str, str],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    _require_operator_jwt(event, runtime)
    body = _parse_json_body(event, headers)
    max_cycles, interval_seconds, initial_template_id = parse_simulation_run_config(body)

    bundle = runtime.s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)
    templates = list((bundle.incident_templates or {}).get("templates", []))
    matched_tpl = next(
        (tpl for tpl in templates if str(tpl.get("template_id")) == initial_template_id),
        None,
    )
    if matched_tpl is None:
        raise ContractValidationError(
            "UNKNOWN_SIMULATION_TEMPLATE",
            f"Initial template '{initial_template_id}' is not in the approved 20-template catalog.",
        )

    plan = CycleIncidentPlan.from_template_dict(matched_tpl, director_source="TEMPLATE_SEED")
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    run_id = validate_opaque_id(runtime.id_factory("sim"), "run_id")
    cycle_event_id = validate_opaque_id(runtime.id_factory("cyc"), "cycle_event_id")
    sim_repo = runtime.get_sim_repo()

    sim_repo.create_simulation_run(
        run_id=run_id,
        corridor_id=str(bundle.metadata.get("corridor_id") or "DEMO-CORRIDOR-V2"),
        started_at=now_utc,
        max_cycles=max_cycles,
        interval_seconds=interval_seconds,
        initial_plan=plan.to_dict(),
        first_cycle_event_id=cycle_event_id,
        max_daily_runs=runtime.max_daily_sim_runs,
        max_daily_cycles=runtime.max_daily_sim_cycles,
        max_daily_ai_calls=runtime.max_daily_ai_calls,
        max_monthly_cycles=runtime.max_monthly_sim_cycles,
        max_monthly_ai_calls=runtime.max_monthly_ai_calls,
    )

    if runtime.sim_cycle_queue_url:
        if runtime.sqs_client is None:
            sim_repo.request_stop_simulation(run_id=run_id, now_utc=now_utc)
            raise PersistenceError(
                "SIMULATION_QUEUE_CLIENT_MISSING",
                "SQS client is not configured to enqueue simulation cycles.",
            )
        try:
            runtime.sqs_client.send_message(
                QueueUrl=runtime.sim_cycle_queue_url,
                DelaySeconds=0,
                MessageBody=json.dumps(
                    {
                        "cycle_event_id": cycle_event_id,
                        "eventId": cycle_event_id,
                        "run_id": run_id,
                        "runId": run_id,
                        "cycle_index": 1,
                        "cycleNumber": 1,
                        "stateVersion": 1,
                        "eventType": "SimulationRunStarted",
                        "schemaVersion": "3.1.0",
                        "occurredAt": now_utc,
                    }
                ),
            )
        except (ClientError, BotoCoreError) as exc:
            try:
                sim_repo.request_stop_simulation(run_id=run_id, now_utc=now_utc)
            except RailfrostError:
                pass
            raise EventPublishError(
                "SIMULATION_QUEUE_FAILED",
                "Failed to schedule initial autonomous simulation cycle.",
            ) from exc

    metrics.add_metric(name="SimulationRunStarted", unit=MetricUnit.Count, value=1)
    logger.info(
        "Started bounded RAILFROST 3.0 simulation run",
        extra={
            "run_id": run_id,
            "max_cycles": max_cycles,
            "interval_seconds": interval_seconds,
            "initial_template_id": initial_template_id,
        },
    )
    payload = {
        "run_id": run_id,
        "corridor_id": str(bundle.metadata.get("corridor_id") or "DEMO-CORRIDOR-V2"),
        "state": "RUNNING",
        "current_cycle": 0,
        "max_cycles": max_cycles,
        "interval_seconds": interval_seconds,
        "initial_template_id": initial_template_id,
        "first_cycle_event_id": cycle_event_id,
        "queue_dispatched": bool(runtime.sim_cycle_queue_url),
    }
    return _json_response(202, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _handle_operator_stop_simulation(
    run_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    role = _require_operator_jwt(event, runtime)
    clean_run_id = validate_opaque_id(run_id, field_name="runId")
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    headers = _lowercase_headers(event.get("headers"))
    body: dict[str, Any] = {}
    if event.get("body"):
        body = _parse_json_body(event, headers)
    note = str(body.get("note") or "Emergency stop / DLQ acknowledgement by operator.").strip()[:500]
    dlq_sk = str(body.get("dlq_sk") or "").strip() or None

    sim_repo = runtime.get_sim_repo()
    updated = sim_repo.request_stop_simulation(run_id=clean_run_id, now_utc=now_utc)
    dlq_resolved = sim_repo.mark_simulation_dlq_records_resolved(
        run_id=clean_run_id,
        recovery_status="ACKNOWLEDGED_ABORTED",
        note=note,
        recovered_by_role=role,
        now_utc=now_utc,
        dlq_sk=dlq_sk,
    )
    metrics.add_metric(name="SimulationRunStopped", unit=MetricUnit.Count, value=1)
    payload = {
        "run_id": clean_run_id,
        "state": updated.get("state", "ABORTED"),
        "state_version": int(updated.get("state_version", 1)),
        "stop_requested": bool(updated.get("stop_requested", True)),
        "current_cycle": int(updated.get("current_cycle", 0)),
        "max_cycles": int(updated.get("max_cycles", 6)),
        "dlq_records_acknowledged": dlq_resolved,
        "updated_at": str(updated.get("updated_at") or now_utc),
    }
    return _json_response(200, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _handle_operator_list_simulations(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    _require_operator_jwt(event, runtime)
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    sim_repo = runtime.get_sim_repo()
    runs = [_sanitize_operator_record(r) for r in sim_repo.list_simulation_runs(limit=20)]
    playbooks = [_sanitize_operator_record(p) for p in sim_repo.list_validated_playbooks(limit=25)]
    dlq_items = runtime.repo.list_dlq_archived_events(limit=25)
    dlq_sim_cycles = [
        {**_sanitize_operator_record(item), "dlq_sk": item.get("SK")}
        for item in dlq_items
        if item.get("entity_type") == "SIMULATION_CYCLE_DLQ"
    ]
    quota_snap = sim_repo.get_quota_snapshot(now_utc=now_utc)
    quota_snap["limits"] = {
        "max_daily_runs": runtime.max_daily_sim_runs,
        "max_daily_cycles": runtime.max_daily_sim_cycles,
        "max_daily_ai_calls": runtime.max_daily_ai_calls,
        "max_monthly_cycles": runtime.max_monthly_sim_cycles,
        "max_monthly_ai_calls": runtime.max_monthly_ai_calls,
    }

    dataset_bundle = runtime.s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)
    templates = list((dataset_bundle.incident_templates or {}).get("templates", []))
    cohorts = dict(dataset_bundle.passenger_cohorts or {})
    corridor_info = dataset_bundle.get_corridor_payload(
        str(dataset_bundle.metadata.get("corridor_id") or "DEMO-CORRIDOR-V2")
    )

    payload = {
        "runs": runs,
        "validated_playbooks": playbooks,
        "dlq_simulation_cycles": dlq_sim_cycles,
        "quota_status": quota_snap,
        "incident_templates": templates,
        "passenger_cohorts": cohorts,
        "services": corridor_info.get("services", []),
        "stations": dataset_bundle.stations.get("stations", []),
    }
    return _json_response(200, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _handle_operator_get_simulation(
    run_id: str, event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    _require_operator_jwt(event, runtime)
    clean_run_id = validate_opaque_id(run_id, field_name="runId")
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    raw_bundle = runtime.get_sim_repo().get_simulation_run_bundle(clean_run_id)
    meta = _sanitize_operator_record(raw_bundle["meta"])
    cycles = [
        {
            "cycle_index": int(cyc["cycle_index"]),
            "artifacts": _sanitize_operator_record(cyc["artifacts"]),
        }
        for cyc in raw_bundle["cycles"]
    ]
    payload = {"meta": meta, "cycles": cycles}
    return _json_response(200, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _sanitize_passenger_journey_record(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in record.items()
        if key not in {"PK", "SK", "passenger_sub", "expires_at"}
    }


def _is_synthetic_passenger_itinerary(record: Mapping[str, Any]) -> bool:
    """Return true only when every itinerary leg has synthetic provenance."""
    legs = record.get("legs")
    if not isinstance(legs, list) or not legs:
        return False

    return all(
        isinstance(leg, Mapping)
        and str(leg.get("source_id", "")).strip().upper().startswith("SYNTHETIC_")
        for leg in legs
    )


def _handle_passenger_list_journeys(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    """List disruption-linked journeys, independently from saved itineraries."""
    _require_passenger_jwt(event, runtime)

    # No passenger-to-disruption association repository exists yet.
    # Do not misrepresent saved itineraries as disruption memberships.
    return _json_response(
        200,
        {
            "journeys": [],
            "data_mode": "SYNTHETIC",
            "synthetic_disclosure": (
                "Synthetic railway simulation only. No live railway data is used. "
                "No disruption-linked journeys are currently associated with this account."
            ),
        },
    )


def _handle_passenger_get_journey(
    journey_id: str, event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    """Read a disruption-linked journey, not a saved passenger itinerary."""
    _require_passenger_jwt(event, runtime)
    validate_opaque_id(journey_id, field_name="journeyId")

    raise ForbiddenError(
        "PASSENGER_JOURNEY_NOT_OWNED",
        "This passenger account does not own a linked synthetic disruption journey.",
    )


def _handle_passenger_list_itineraries(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    passenger_sub = _require_passenger_jwt(event, runtime)

    saved = runtime.get_sim_repo().list_passenger_journeys(
        passenger_sub=passenger_sub
    )

    itineraries = [
        _sanitize_passenger_journey_record(item)
        for item in saved
        if _is_synthetic_passenger_itinerary(item)
    ]

    return _json_response(
        200,
        {
            "itineraries": itineraries,
            "data_mode": "SYNTHETIC",
            "synthetic_disclosure": (
                "Synthetic railway schedules and passenger itineraries only. "
                "No live railway data or real passenger travel records are used."
            ),
        },
    )


def _handle_passenger_get_itinerary(
    journey_id: str, event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    passenger_sub = _require_passenger_jwt(event, runtime)
    clean_journey_id = validate_opaque_id(
        journey_id, field_name="journeyId"
    )

    journey = runtime.get_sim_repo().get_passenger_journey(
        passenger_sub=passenger_sub,
        journey_id=clean_journey_id,
    )

    if journey is None:
        raise ForbiddenError(
            "PASSENGER_JOURNEY_NOT_OWNED",
            "This passenger account does not own the requested itinerary.",
        )

    if not _is_synthetic_passenger_itinerary(journey):
        raise ForbiddenError(
            "SYNTHETIC_ITINERARY_REQUIRED",
            "Only synthetic railway itineraries are available through this API.",
        )

    return _json_response(
        200,
        {
            "journey": _sanitize_passenger_journey_record(journey),
            "data_mode": "SYNTHETIC",
            "realtime_status": "UNAVAILABLE",
            "synthetic_disclosure": (
                "Synthetic railway schedule and itinerary. "
                "This is not a live railway journey."
            ),
        },
    )


def _handle_operator_pause_simulation(
    run_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    _require_operator_jwt(event, runtime)
    clean_run_id = validate_opaque_id(run_id, field_name="runId")
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    updated = runtime.get_sim_repo().pause_simulation_run(run_id=clean_run_id, now_utc=now_utc)
    payload = {
        "run_id": clean_run_id,
        "state": updated.get("state", "PAUSED"),
        "current_cycle": int(updated.get("current_cycle", 0)),
        "max_cycles": int(updated.get("max_cycles", 6)),
        "updated_at": str(updated.get("updated_at") or now_utc),
    }
    return _json_response(200, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _handle_operator_resume_simulation(
    run_id: str,
    event: Mapping[str, Any],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    role = _require_operator_jwt(event, runtime)
    clean_run_id = validate_opaque_id(run_id, field_name="runId")
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    headers = _lowercase_headers(event.get("headers"))
    body: dict[str, Any] = {}
    if event.get("body"):
        body = _parse_json_body(event, headers)

    action = str(body.get("action") or "RESUME").strip().upper()
    if not runtime.sim_cycle_queue_url or runtime.sqs_client is None:
        raise PersistenceError(
            "SIMULATION_QUEUE_UNCONFIGURED",
            "Simulation cycle SQS queue is not configured; cannot schedule resumed cycle.",
        )
    sim_repo = runtime.get_sim_repo()
    if action == "RECOVER_DLQ_CYCLE":
        note = str(body.get("note") or "").strip()
        if not note:
            raise ContractValidationError(
                "MISSING_RECOVERY_NOTE",
                "Simulation DLQ recovery requires a non-empty audit 'note'.",
            )
        if len(note) > 500:
            raise ContractValidationError(
                "RECOVERY_NOTE_TOO_LONG",
                "Recovery 'note' must not exceed 500 characters.",
            )
        dlq_sk = str(body.get("dlq_sk") or "").strip()
        if not dlq_sk:
            raise ContractValidationError(
                "MISSING_DLQ_SK",
                "Simulation DLQ recovery requires explicit 'dlq_sk' record identifier.",
            )
        updated = sim_repo.recover_simulation_dlq_run(
            run_id=clean_run_id,
            dlq_sk=dlq_sk,
            note=note,
            recovered_by_role=role,
            now_utc=now_utc,
        )
    else:
        updated = sim_repo.resume_simulation_run(run_id=clean_run_id, now_utc=now_utc)

    pending = updated.get("pending_next_dispatch")
    if not isinstance(pending, Mapping):
        raise PersistenceError(
            "MISSING_RESUME_OUTBOX",
            "Resumed simulation run lacks durable pending dispatch record.",
        )
    next_cycle = int(pending.get("cycle_index", int(updated.get("current_cycle", 0)) + 1))
    next_event_id = str(pending["cycle_event_id"])
    dispatch_status = str(pending.get("dispatch_status") or "PENDING")

    if dispatch_status == "PENDING":
        msg_payload = {
            "cycle_event_id": next_event_id,
            "eventId": str(pending.get("eventId", next_event_id)),
            "run_id": clean_run_id,
            "runId": clean_run_id,
            "cycle_index": next_cycle,
            "cycleNumber": next_cycle,
            "stateVersion": int(updated.get("state_version", 1)),
            "eventType": str(pending.get("eventType", "SimulationRunResumed")),
            "schemaVersion": str(pending.get("schemaVersion", "3.1.0")),
            "occurredAt": str(pending.get("occurredAt", now_utc)),
        }
        try:
            runtime.sqs_client.send_message(
                QueueUrl=runtime.sim_cycle_queue_url,
                DelaySeconds=0,
                MessageBody=json.dumps(msg_payload),
            )
        except (ClientError, BotoCoreError) as exc:
            raise EventPublishError(
                "SIMULATION_QUEUE_FAILED",
                "Failed to schedule resumed simulation cycle; pending outbox preserved for retry.",
            ) from exc
        sim_repo.update_next_cycle_dispatch_status(
            run_id=clean_run_id,
            expected_state_version=int(updated.get("state_version", 1)),
            pending_dispatch=pending,
            dispatch_status="DISPATCHED",
            now_utc=now_utc,
        )
        dispatch_status = "DISPATCHED"

    if dispatch_status != "DISPATCHED":
        raise PersistenceError(
            "SIMULATION_DISPATCH_NOT_CONFIRMED",
            "Resumed simulation cycle dispatch could not be durably confirmed.",
        )

    payload = {
        "run_id": clean_run_id,
        "state": updated.get("state", "RUNNING"),
        "state_version": int(updated.get("state_version", 1)),
        "current_cycle": int(updated.get("current_cycle", 0)),
        "max_cycles": int(updated.get("max_cycles", 6)),
        "next_cycle_index": next_cycle,
        "next_cycle_event_id": next_event_id,
        "dispatch_status": dispatch_status,
        "updated_at": str(updated.get("updated_at") or now_utc),
        "persisted_at": str(updated.get("persisted_at") or updated.get("updated_at") or now_utc),
    }
    return _json_response(200, {**payload, **_sim_provenance(payload=payload, generated_at=now_utc)})


def _route_request(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    http_meta = (
        event.get("requestContext", {}).get("http", {})
        if isinstance(event.get("requestContext"), Mapping)
        else {}
    )
    method = str(http_meta.get("method") or event.get("httpMethod") or "").upper()
    raw_path = str(event.get("rawPath") or http_meta.get("path") or event.get("path") or "/")
    path = raw_path.rstrip("/") or "/"
    headers = _lowercase_headers(event.get("headers"))

    if path == "/v1/scenarios":
        if method == "POST":
            return _handle_post_scenarios(event, headers, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for /v1/scenarios."
        )

    if path == "/v1/judge/scenarios":
        if method == "POST":
            judge_sub = _require_judge_jwt(event, runtime)
            return _handle_post_scenarios(
                event, headers, runtime, judge_sub=judge_sub
            )
        if method == "GET":
            return _handle_get_judge_scenarios(event, runtime)
        return _error_response(
            405,
            error_code="METHOD_NOT_ALLOWED",
            message="Method not allowed for judge scenarios.",
        )

    match_judge_results = _RE_JUDGE_RESULTS.match(path)
    if match_judge_results:
        if method == "GET":
            return _handle_get_judge_scenario(
                match_judge_results.group("scenario_id"), event, runtime
            )
        return _error_response(
            405,
            error_code="METHOD_NOT_ALLOWED",
            message="Method not allowed for judge scenario results.",
        )

    match_judge_scenario = _RE_JUDGE_SCENARIO.match(path)
    if match_judge_scenario:
        if method == "GET":
            return _handle_get_judge_scenario(
                match_judge_scenario.group("scenario_id"), event, runtime
            )
        return _error_response(
            405,
            error_code="METHOD_NOT_ALLOWED",
            message="Method not allowed for judge scenario.",
        )

    match_scn = _RE_SCENARIO.match(path)
    if match_scn:
        if method == "GET":
            return _handle_get_scenario(match_scn.group("scenario_id"), runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for scenario route."
        )

    match_cor = _RE_CORRIDOR.match(path)
    if match_cor:
        if method == "GET":
            return _handle_get_corridor(match_cor.group("corridor_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for corridor route."
        )

    match_zones = _RE_STATION_ZONES.match(path)
    if match_zones:
        if method == "GET":
            return _handle_get_station_zones(
                match_zones.group("station_id"), event, runtime
            )
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for zones route."
        )

    if path == "/v1/operator/overview":
        if method == "GET":
            return _handle_operator_overview(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for operator overview."
        )

    match_ack = _RE_OPERATOR_ACK.match(path)
    if match_ack:
        if method == "POST":
            return _handle_operator_acknowledge(
                match_ack.group("scenario_id"), event, headers, runtime
            )
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for operator acknowledge."
        )

    if path in {"/v1/operator/simulations", "/v1/simulations"}:
        if method == "POST":
            return _handle_operator_start_simulation(event, headers, runtime)
        if method == "GET" and path == "/v1/operator/simulations":
            return _handle_operator_list_simulations(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for simulations route."
        )

    match_stop = _RE_OPERATOR_SIM_STOP.match(path)
    if match_stop:
        if method == "POST":
            return _handle_operator_stop_simulation(match_stop.group("run_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for simulation stop."
        )

    match_pause = _RE_OPERATOR_SIM_PAUSE.match(path)
    if match_pause:
        if method == "POST":
            return _handle_operator_pause_simulation(match_pause.group("run_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for simulation pause."
        )

    match_resume = _RE_OPERATOR_SIM_RESUME.match(path)
    if match_resume:
        if method == "POST":
            return _handle_operator_resume_simulation(match_resume.group("run_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for simulation resume."
        )

    match_sim_run = _RE_OPERATOR_SIM_RUN.match(path)
    if match_sim_run:
        if method == "GET":
            return _handle_operator_get_simulation(match_sim_run.group("run_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for simulation detail."
        )

    if path == "/v1/network/state":
        if method == "GET":
            return _handle_public_network_state(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for network state."
        )

    if path == "/v1/operator/network/advance":
        if method == "POST":
            return _handle_operator_advance_network(event, headers, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for network advance."
        )

    facilities_match = _RE_STATION_FACILITIES.match(path)
    if facilities_match is not None:
        if method == "GET":
            return _handle_get_station_facilities(facilities_match.group("station_id"), runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for station facilities."
        )

    if path == "/v1/passenger/notifications":
        if method == "GET":
            return _handle_passenger_notifications(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for passenger notifications."
        )

    if path == "/v1/passenger/services":
        if method == "GET":
            return _handle_passenger_search_services(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for passenger services."
        )

    if path == "/v1/passenger/itineraries":
        if method == "GET":
            return _handle_passenger_list_itineraries(event, runtime)
        if method == "POST":
            return _handle_passenger_select_journey(event, headers, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED",
            message="Method not allowed for passenger itineraries."
        )

    if path == "/v1/passenger/journeys/select":
        if method == "POST":
            return _handle_passenger_select_journey(event, headers, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for passenger select."
        )

    if path == "/v1/passenger/journeys/join":
        _require_passenger_jwt(event, runtime)
        return _error_response(
            404, error_code="ROUTE_NOT_FOUND", message="Requested API route does not exist."
        )

    if path == "/v1/passenger/journeys":
        if method == "GET":
            return _handle_passenger_list_journeys(event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for passenger journeys."
        )

    match_pax_itinerary = _RE_PASSENGER_ITINERARY.match(path)
    if match_pax_itinerary:
        if method == "GET":
            return _handle_passenger_get_itinerary(
                match_pax_itinerary.group("journey_id"), event, runtime
            )
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED",
            message="Method not allowed for passenger itinerary."
        )

    match_pax_run = _RE_PASSENGER_JOURNEY.match(path)
    if match_pax_run:
        if method == "GET":
            return _handle_passenger_get_journey(match_pax_run.group("journey_id"), event, runtime)
        return _error_response(
            405, error_code="METHOD_NOT_ALLOWED", message="Method not allowed for passenger journey."
        )

    return _error_response(
        404, error_code="ROUTE_NOT_FOUND", message="Requested API route does not exist."
    )


_DEFAULT_RUNTIME: CommandRuntime | None = None
_DEFAULT_RUNTIME_SIGNATURE: tuple[str, ...] | None = None


def _get_default_runtime() -> CommandRuntime:
    global _DEFAULT_RUNTIME, _DEFAULT_RUNTIME_SIGNATURE
    sig = (
        os.environ.get("AWS_REGION", "ap-south-1").strip(),
        os.environ.get("RAILFROST_TABLE_NAME", "").strip(),
        os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip(),
        os.environ.get("RAILFROST_EVENT_BUS_NAME", "").strip(),
        os.environ.get("RAILFROST_SIM_CYCLE_QUEUE_URL", "").strip(),
        os.environ.get("RAILFROST_GTFS_FEED_PATH", "").strip(),
        os.environ.get("RAILFROST_GTFS_SOURCE_ID", "").strip(),
        os.environ.get("RAILFROST_GTFS_SOURCE_NAME", "").strip(),
        os.environ.get("RAILFROST_GTFS_LICENSE_REFERENCE", "").strip(),
        os.environ.get("RAILFROST_GTFS_ATTRIBUTION", "").strip(),
        os.environ.get("RAILFROST_GTFS_AUTHORIZATION_STATUS", "").strip(),
        os.environ.get("RAILFROST_GTFS_AUTHORIZATION_EVIDENCE", "").strip(),
        os.environ.get("RAILFROST_GTFS_AUTHORIZATION_REVIEWED_AT", "").strip(),
    )
    if _DEFAULT_RUNTIME is None or _DEFAULT_RUNTIME_SIGNATURE != sig:
        _DEFAULT_RUNTIME = CommandRuntime.from_env()
        _DEFAULT_RUNTIME_SIGNATURE = sig
    return _DEFAULT_RUNTIME


def lambda_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    runtime: CommandRuntime | None = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for API Gateway HTTP API v2 requests."""
    active_runtime = runtime or _get_default_runtime()
    try:
        return _route_request(event, active_runtime)
    except RailfrostError as exc:
        status_code = 400
        for err_type, code in _STATUS_MAP:
            if isinstance(exc, err_type):
                status_code = code
                break
        logger.warning(
            "Handled API request error",
            extra={
                "error_code": exc.error_code,
                "status_code": status_code,
            },
        )
        return _error_response(
            status_code,
            error_code=exc.error_code,
            message=exc.public_message,
        )
    except Exception:
        logger.error(
            "Unhandled API error",
            extra={"error_code": "INTERNAL_ERROR", "status_code": 500},
        )
        return _error_response(
            500,
            error_code="INTERNAL_ERROR",
            message="An internal processing error occurred.",
        )
    finally:
        metrics.flush_metrics(raise_on_empty_metrics=False)


_NETWORK_STATE_CACHE: dict[str, dict[str, Any]] = {}


def _get_or_init_network_state(now_utc: str) -> dict[str, Any]:
    service_date = now_utc[:10]
    if service_date not in _NETWORK_STATE_CACHE:
        from railfrost.network.timetable_engine import initialize_service_day

        _NETWORK_STATE_CACHE[service_date] = initialize_service_day(
            service_date=service_date, clock_time_utc=now_utc
        )
    return _NETWORK_STATE_CACHE[service_date]


def _serialize_network_state(net: dict[str, Any], *, include_operator_details: bool) -> dict[str, Any]:
    from dataclasses import asdict

    runs = [r.to_dict() for r in net["runs"].values()]
    consignments = [
        {
            "consignment_id": c.consignment_id,
            "commodity": c.commodity,
            "origin_terminal_id": c.origin_terminal_id,
            "destination_terminal_id": c.destination_terminal_id,
            "wagon_type": c.wagon_type,
            "wagon_count": c.wagon_count,
            "rake_id": c.rake_id,
            "assigned_run_id": c.assigned_run_id,
            "loading_status": c.loading_status,
            "delivery_status": c.delivery_status,
        }
        for c in net["consignments"].values()
    ]
    payload: dict[str, Any] = {
        "data_mode": "DEMO_DATA",
        "synthetic_disclosure": "Synthetic Indian-style railway network model (DEMO_DATA). Not live Indian Railways/NTES/COA/FOIS/RTIS data.",
        "clock": net["clock"].to_dict(),
        "stations": [asdict(s) for s in net["stations"].values()],
        "segments": [asdict(seg) for seg in net["segments"].values()],
        "blocks": [asdict(b) for b in net["blocks"].values()],
        "level_crossings": [asdict(lc) for lc in net["level_crossings"].values()],
        "runs": runs,
        "consignments": consignments,
        "crossings_log": [asdict(x) for x in net["crossings_log"]],
    }
    if include_operator_details:
        payload["conflicts_log"] = [asdict(c) for c in net["conflicts_log"]]
        payload["terminals"] = [asdict(t) for t in net["terminals"].values()]
        payload["yards"] = [asdict(y) for y in net["yards"].values()]
    return payload


def _handle_public_network_state(event: Mapping[str, Any], runtime: CommandRuntime) -> dict[str, Any]:
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    net = _get_or_init_network_state(now_utc)
    return _json_response(200, _serialize_network_state(net, include_operator_details=False))


def _handle_operator_advance_network(
    event: Mapping[str, Any], headers: Mapping[str, str], runtime: CommandRuntime
) -> dict[str, Any]:
    from datetime import datetime, timedelta, timezone
    from railfrost.network.timetable_engine import advance_operating_clock

    _require_operator_jwt(event, runtime)
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    body = _parse_json_body(event, headers) if event.get("body") else {}
    minutes = int(body.get("minutes", 15))
    if minutes < 1 or minutes > 240:
        raise ContractValidationError("INVALID_ADVANCE_MINUTES", "minutes must be between 1 and 240.")
    net = _get_or_init_network_state(now_utc)
    curr_dt = datetime.fromisoformat(net["clock"].sim_time_utc.replace("Z", "+00:00")).astimezone(timezone.utc)
    target_utc = (curr_dt + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    events_emitted = advance_operating_clock(net, target_utc)
    payload = _serialize_network_state(net, include_operator_details=True)
    payload["events_emitted"] = events_emitted
    return _json_response(200, payload)



def _build_synthetic_passenger_schedule(
    runtime: CommandRuntime, service_date: str
) -> tuple[Any, list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Build date-specific passenger schedule records from synthetic fixtures."""
    from datetime import date as date_type, datetime, time, timedelta, timezone
    from zoneinfo import ZoneInfo

    from railfrost.network.synthetic_timetable import generate_synthetic_timetable

    bundle = runtime.get_dataset_bundle()
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    timetable = generate_synthetic_timetable(
        bundle.services,
        service_date,
        generated_at_utc=now_utc,
        evaluated_at_utc=now_utc,
        schedule_version="synthetic-timetable-v1",
        timezone_name="Asia/Kolkata",
    )

    zone = ZoneInfo(timetable.timezone)
    midnight = datetime.combine(
        date_type.fromisoformat(service_date), time.min, tzinfo=zone
    )

    def as_utc(seconds: int | None) -> str | None:
        if seconds is None:
            return None
        value = midnight + timedelta(seconds=seconds)
        return value.astimezone(timezone.utc).isoformat(
            timespec="seconds"
        ).replace("+00:00", "Z")

    station_names: dict[str, str] = {}
    station_document = getattr(bundle, "stations", {})
    if isinstance(station_document, Mapping):
        for station in station_document.get("stations", []):
            if isinstance(station, Mapping):
                station_id = station.get("station_id")
                station_name = station.get("station_name")
                if isinstance(station_id, str) and isinstance(station_name, str):
                    station_names[station_id] = station_name

    trips_by_id = {item.trip_id: item for item in timetable.trips}
    instances_by_trip = {
        item.trip_id: item for item in timetable.trip_instances
    }

    services: list[dict[str, Any]] = []
    lookup: dict[str, dict[str, Any]] = {}

    for trip_id, scheduled_trip in trips_by_id.items():
        instance = instances_by_trip[trip_id]
        stops: list[dict[str, Any]] = []

        for stop_time in timetable.stop_times_for_trip(trip_id):
            arrival = as_utc(stop_time.arrival_seconds)
            departure = as_utc(stop_time.departure_seconds)
            stops.append({
                "stop_id": stop_time.stop_id,
                "stop_sequence": stop_time.stop_sequence,
                "station_name": station_names.get(
                    stop_time.stop_id, stop_time.stop_id
                ),
                "arrival_utc": arrival,
                "departure_utc": departure,
                "scheduled_arrival_utc": arrival,
                "scheduled_departure_utc": departure,
            })

        first_departure = next(
            (item["departure_utc"] for item in stops if item["departure_utc"]),
            None,
        )
        final_arrival = next(
            (item["arrival_utc"] for item in reversed(stops) if item["arrival_utc"]),
            None,
        )

        record = {
            "trip_instance_id": instance.trip_instance_id,
            "trip_id": scheduled_trip.trip_id,
            "service_id": scheduled_trip.service_id,
            "route_id": scheduled_trip.route_id,
            "service_date": timetable.service_date,
            "schedule_status": instance.status,
            "source_id": instance.source_id,
            "schedule_version": instance.schedule_version,
            "timezone": instance.timezone,
            "departure_utc": first_departure,
            "arrival_utc": final_arrival,
            "departure_time_utc": first_departure,
            "arrival_time_utc": final_arrival,
            "origin_station_id": stops[0]["stop_id"],
            "origin_station_name": stops[0]["station_name"],
            "destination_station_id": stops[-1]["stop_id"],
            "destination_station_name": stops[-1]["station_name"],
            "stops": stops,
            "schedule_provenance": timetable.provenance(),
        }
        services.append(record)
        lookup[instance.trip_instance_id] = record

    services.sort(
        key=lambda item: (
            item.get("departure_utc") or "",
            item["service_id"],
        )
    )
    return timetable, services, lookup


def _handle_passenger_search_services(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    _require_passenger_jwt(event, runtime)

    query = event.get("queryStringParameters") or {}
    if not isinstance(query, Mapping):
        raise ContractValidationError(
            "INVALID_SEARCH_QUERY",
            "Passenger service search parameters must be an object.",
        )

    raw_service_date = query.get("service_date")
    if not isinstance(raw_service_date, str) or not raw_service_date.strip():
        raise ContractValidationError(
            "MISSING_SERVICE_DATE",
            "service_date is required and must use YYYY-MM-DD.",
        )

    try:
        parsed_service_date = date.fromisoformat(raw_service_date)
        if parsed_service_date.isoformat() != raw_service_date:
            raise ValueError("Expected YYYY-MM-DD.")
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(
            "INVALID_SERVICE_DATE",
            "service_date must use YYYY-MM-DD.",
        ) from exc

    raw_limit = query.get("limit", "20")
    try:
        if isinstance(raw_limit, bool):
            raise ValueError("Invalid limit.")
        limit = int(raw_limit)
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(
            "INVALID_QUERY_LIMIT",
            "limit must be an integer between 1 and 100.",
        ) from exc

    if not 1 <= limit <= 100:
        raise ContractValidationError(
            "INVALID_QUERY_LIMIT",
            "limit must be an integer between 1 and 100.",
        )

    from railfrost.domain.exceptions import DatasetLoadError

    try:
        timetable, services, _ = _build_synthetic_passenger_schedule(
            runtime, parsed_service_date.isoformat()
        )
    except DatasetLoadError:
        # Keep the established API contract: the search itself succeeds,
        # but unavailable synthetic fixtures produce no service results.
        return _json_response(
            200,
            {
                "services": [],
                "data_mode": "SYNTHETIC",
                "availability_status": "SYNTHETIC_SCHEDULES_NOT_READY",
                "message": (
                    "The synthetic timetable dataset is not configured or "
                    "available. No real railway timetable feeds are used."
                ),
            },
        )

        timetable, services, _ = _build_synthetic_passenger_schedule(
            runtime, parsed_service_date.isoformat()
        )
    except DatasetLoadError:
        return _error_response(
            503,
            error_code="SYNTHETIC_DATASET_UNAVAILABLE",
            message="The server-owned synthetic railway dataset is unavailable.",
        )

    return _json_response(
        200,
        {
            "services": services[:limit],
            "data_mode": "SYNTHETIC",
            "availability_status": "AVAILABLE" if services else "NO_SERVICES",
            "schedule_provenance": timetable.provenance(),
            "synthetic_disclosure": (
                "Generated synthetic timetable for the requested service date. "
                "No real railway feeds, schedules, or passenger records are used."
            ),
        },
    )


def _handle_passenger_select_journey(
    event: Mapping[str, Any], headers: Mapping[str, str], runtime: CommandRuntime
) -> dict[str, Any]:
    passenger_sub = _require_passenger_jwt(event, runtime)
    body = _parse_json_body(event, headers)

    if "passenger_sub" in body:
        raise ContractValidationError(
            "CLIENT_PASSENGER_ID_FORBIDDEN",
            "Passenger identity is derived from the authenticated session.",
        )

    raw_legs = body.get("legs")
    if raw_legs is None:
        raw_legs = [body]

    if not isinstance(raw_legs, list) or not 1 <= len(raw_legs) <= 25:
        raise ContractValidationError(
            "INVALID_JOURNEY_LEGS",
            "A journey must contain between 1 and 25 scheduled legs.",
        )

    generated_schedules_by_date: dict[
        str, tuple[Any, list[dict[str, Any]], dict[str, dict[str, Any]]]
    ] = {}
    leg_timing_by_id: dict[str, dict[str, Any]] = {}
    normalized_legs: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_legs, 1):
        if not isinstance(raw, Mapping):
            raise ContractValidationError(
                "INVALID_JOURNEY_LEG",
                f"Journey leg {index} must be an object.",
            )

        if "passenger_sub" in raw:
            raise ContractValidationError(
                "CLIENT_PASSENGER_ID_FORBIDDEN",
                "Passenger identity is derived from the authenticated session.",
            )

        required = (
            "trip_instance_id",
            "service_date",
            "board_stop_id",
            "board_stop_sequence",
            "alight_stop_id",
            "alight_stop_sequence",
        )
        if any(field not in raw for field in required):
            raise ContractValidationError(
                "MISSING_JOURNEY_FIELDS",
                f"Journey leg {index} is missing required trip or stop fields.",
            )

        trip_id = validate_opaque_id(
            str(raw["trip_instance_id"]), "trip_instance_id"
        )

        try:
            service_date = date.fromisoformat(str(raw["service_date"])).isoformat()
            if service_date != raw["service_date"]:
                raise ValueError("Date must use YYYY-MM-DD.")
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(
                "INVALID_SERVICE_DATE",
                "service_date must use YYYY-MM-DD.",
            ) from exc

        board_stop = validate_opaque_id(
            str(raw["board_stop_id"]), "board_stop_id"
        )
        alight_stop = validate_opaque_id(
            str(raw["alight_stop_id"]), "alight_stop_id"
        )

        board_seq = raw["board_stop_sequence"]
        alight_seq = raw["alight_stop_sequence"]

        if (
            isinstance(board_seq, bool)
            or not isinstance(board_seq, int)
            or board_seq < 1
            or isinstance(alight_seq, bool)
            or not isinstance(alight_seq, int)
            or alight_seq <= board_seq
        ):
            raise ContractValidationError(
                "INVALID_STOP_SEQUENCE",
                "Boarding and alighting stop sequences must be positive and ordered.",
            )

        if runtime.scheduled_trip_lookup_fn is not None:
            trip = runtime.scheduled_trip_lookup_fn(trip_id, service_date)
        elif runtime.schedule_catalog is not None and runtime.schedule_catalog.is_publishable:
            trip = runtime.schedule_catalog.lookup_trip_instance(
                trip_id, service_date
            )
        else:
            if service_date not in generated_schedules_by_date:
                from railfrost.domain.exceptions import DatasetLoadError
                try:
                    generated_schedules_by_date[service_date] = (
                        _build_synthetic_passenger_schedule(runtime, service_date)
                    )
                except DatasetLoadError:
                    return _error_response(
                        503,
                        error_code="SYNTHETIC_DATASET_UNAVAILABLE",
                        message="The server-owned synthetic railway dataset is unavailable.",
                    )
            trip = generated_schedules_by_date[service_date][2].get(trip_id)

        if not isinstance(trip, Mapping) or trip.get("trip_instance_id") != trip_id:
            raise ResourceNotFoundError(
                "TRIP_INSTANCE_NOT_FOUND",
                f"Scheduled trip for journey leg {index} was not found.",
            )

        if (
            trip.get("service_date") != service_date
            or trip.get("schedule_status") != "SCHEDULED"
        ):
            raise ContractValidationError(
                "TRIP_INSTANCE_MISMATCH",
                f"Journey leg {index} does not match the published schedule.",
            )

        stops = trip.get("stops")
        if not isinstance(stops, list):
            raise ContractValidationError(
                "INVALID_SCHEDULE_STOPS",
                f"Journey leg {index} has no valid published stop sequence.",
            )

        stop_refs = {
            (str(stop.get("stop_id")), stop.get("stop_sequence"))
            for stop in stops
            if isinstance(stop, Mapping)
        }

        if (
            (board_stop, board_seq) not in stop_refs
            or (alight_stop, alight_seq) not in stop_refs
        ):
            raise ContractValidationError(
                "STOP_NOT_ON_TRIP",
                f"Boarding or alighting stop for journey leg {index} is not on the selected trip.",
            )

        source_id = str(trip.get("source_id") or "").strip()
        service_id = str(trip.get("service_id") or "").strip()

        if not source_id or not service_id:
            raise ContractValidationError(
                "MISSING_SCHEDULE_PROVENANCE",
                f"Journey leg {index} lacks schedule source provenance.",
            )

        if not source_id.upper().startswith("SYNTHETIC_"):
            raise ContractValidationError(
                "NON_SYNTHETIC_SCHEDULE_FORBIDDEN",
                "Passenger itineraries can only use synthetic railway schedules.",
            )

        normalized_leg = {
            "leg_id": validate_opaque_id(
                runtime.id_factory("journey-leg"), "leg_id"
            ),
            "trip_instance_id": trip_id,
            "service_id": service_id,
            "service_date": service_date,
            "source_id": source_id,
            "schedule_version": str(
                trip.get("schedule_version") or source_id
            ),
            "board_stop_id": board_stop,
            "board_stop_sequence": board_seq,
            "alight_stop_id": alight_stop,
            "alight_stop_sequence": alight_seq,
        }
        normalized_legs.append(normalized_leg)

        stops_by_sequence = {
            stop.get("stop_sequence"): stop
            for stop in stops
            if isinstance(stop, Mapping)
        }
        board_timing = stops_by_sequence.get(board_seq, {})
        alight_timing = stops_by_sequence.get(alight_seq, {})
        leg_timing_by_id[normalized_leg["leg_id"]] = {
            "board_departure_utc": (
                board_timing.get("departure_utc")
                or board_timing.get("scheduled_departure_utc")
            ),
            "alight_arrival_utc": (
                alight_timing.get("arrival_utc")
                or alight_timing.get("scheduled_arrival_utc")
            ),
        }

    # Resolve transfer policy from the validated, server-owned synthetic dataset.
    # Policy availability is not proof of passenger-specific connection feasibility.
    from railfrost.domain.exceptions import DatasetLoadError
    from railfrost.network.connection_intelligence import (
        resolve_synthetic_transfer_policy,
    )

    services_document: dict[str, Any] = {}
    dataset_unavailable = False
    if len(normalized_legs) > 1:
        try:
            services_document = runtime.get_dataset_bundle().services
        except DatasetLoadError:
            # Preserve the passenger's saved itinerary, but never claim
            # transfer feasibility when the server-owned policy is unavailable.
            dataset_unavailable = True

    connections: list[dict[str, Any]] = []

    for index in range(len(normalized_legs) - 1):
        previous = normalized_legs[index]
        following = normalized_legs[index + 1]

        if previous["alight_stop_id"] != following["board_stop_id"]:
            raise ContractValidationError(
                "JOURNEY_INTERCHANGE_UNVERIFIED",
                "Adjacent journey legs must connect at the same verified stop until an authorized interchange source is configured.",
            )

        if dataset_unavailable:
            transfer_policy = {
                "status": "UNAVAILABLE",
                "reason_codes": ["SYNTHETIC_DATASET_UNAVAILABLE"],
            }
        else:
            transfer_policy = resolve_synthetic_transfer_policy(
                services_document,
                from_service_id=previous["service_id"],
                to_service_id=following["service_id"],
                transfer_station_id=previous["alight_stop_id"],
            )

        previous_timing = leg_timing_by_id.get(previous["leg_id"], {})
        following_timing = leg_timing_by_id.get(following["leg_id"], {})
        predicted_arrival_utc = previous_timing.get("alight_arrival_utc")
        connecting_departure_utc = (
            following_timing.get("board_departure_utc")
            or transfer_policy.get("connecting_departure_utc")
        )
        available_transfer_minutes = None
        connection_reason_codes = [
            "INTERCHANGE_PATH_EVIDENCE_NOT_CONFIGURED",
            "SCHEDULED_TIMING_ONLY",
            *(transfer_policy.get("reason_codes") or []),
        ]

        if predicted_arrival_utc and connecting_departure_utc:
            from datetime import datetime
            arrival_dt = datetime.fromisoformat(
                predicted_arrival_utc.replace("Z", "+00:00")
            )
            departure_dt = datetime.fromisoformat(
                connecting_departure_utc.replace("Z", "+00:00")
            )
            scheduled_gap = (departure_dt - arrival_dt).total_seconds() / 60
            if scheduled_gap >= 0:
                available_transfer_minutes = int(scheduled_gap)
            else:
                connection_reason_codes.append(
                    "CONNECTING_DEPARTURE_PRECEDES_ARRIVAL"
                )
        else:
            connection_reason_codes.append(
                "SCHEDULED_CONNECTION_TIMING_MISSING"
            )

        if transfer_policy.get("status") != "SCHEDULED":
            connection_reason_codes.extend(
                transfer_policy.get(
                    "reason_codes", ["TRANSFER_POLICY_UNRESOLVED"]
                )
            )

        assessment = None
        interchange_obj = None
        bundle_for_interchange = getattr(runtime, "dataset_bundle_cache", None)
        interchange_map = getattr(bundle_for_interchange, "interchange_connections", None)
        if isinstance(interchange_map, Mapping):
            interchange_obj = interchange_map.get(
                (previous["alight_stop_id"], previous["service_id"], following["service_id"])
            ) or interchange_map.get(previous["alight_stop_id"])

        if interchange_obj is not None:
            from railfrost.network.connection_intelligence import assess_interchange_connection

            assessment = assess_interchange_connection(
                interchange_obj,
                predicted_arrival_utc=predicted_arrival_utc,
                connecting_departure_utc=connecting_departure_utc,
                arrival_uncertainty_minutes=previous_timing.get("arrival_uncertainty_minutes", 2),
                departure_uncertainty_minutes=following_timing.get("departure_uncertainty_minutes", 1),
                timing_status=previous_timing.get("timing_status", "SCHEDULED"),
                freshness_status=previous_timing.get("freshness_status", "FRESH"),
                timing_evidence_ref=previous_timing.get("timing_evidence_ref"),
            )

        if assessment is not None:
            conn_status = assessment.get("status", "UNKNOWN")
            merged_reasons = list(dict.fromkeys([
                *(assessment.get("reason_codes") or []),
                *(transfer_policy.get("reason_codes") or []),
            ]))
            conn_record = {
                "connection_id": validate_opaque_id(
                    runtime.id_factory("journey-connection"), "connection_id"
                ),
                "from_leg_id": previous["leg_id"],
                "to_leg_id": following["leg_id"],
                "transfer_station_id": previous["alight_stop_id"],
                "minimum_transfer_minutes": transfer_policy.get(
                    "minimum_transfer_minutes",
                    assessment.get("minimum_transfer_minutes", "UNKNOWN"),
                ),
                "available_transfer_minutes": available_transfer_minutes,
                "conservative_transfer_minutes": assessment.get("conservative_transfer_minutes"),
                "transfer_margin_minutes": assessment.get("transfer_margin_minutes"),
                "risk_band": assessment.get("risk_band", "UNKNOWN"),
                "walking_path_evidence": assessment.get("walking_path_evidence"),
                "timing_evidence_ref": assessment.get("timing_evidence_ref"),
                "freshness_status": assessment.get("freshness_status", "UNKNOWN"),
                "status": conn_status,
                "policy_status": transfer_policy.get("status", "UNKNOWN"),
                "connecting_departure_utc": connecting_departure_utc,
                "policy_source_id": transfer_policy.get("source_id"),
                "policy_source_timestamp": transfer_policy.get("source_timestamp"),
                "reason_codes": merged_reasons,
            }
        else:
            conn_record = {
                "connection_id": validate_opaque_id(
                    runtime.id_factory("journey-connection"), "connection_id"
                ),
                "from_leg_id": previous["leg_id"],
                "to_leg_id": following["leg_id"],
                "transfer_station_id": previous["alight_stop_id"],
                "minimum_transfer_minutes": transfer_policy.get(
                    "minimum_transfer_minutes", "UNKNOWN"
                ),
                "available_transfer_minutes": available_transfer_minutes,
                # Scheduled time is calculated, but feasibility remains UNKNOWN
                # until the required platform-to-platform path is evidenced.
                "status": "UNKNOWN",
                "policy_status": transfer_policy.get("status", "UNKNOWN"),
                "connecting_departure_utc": connecting_departure_utc,
                "policy_source_id": transfer_policy.get("source_id"),
                "policy_source_timestamp": transfer_policy.get("source_timestamp"),
                "reason_codes": list(dict.fromkeys(connection_reason_codes)),
            }

        connections.append(conn_record)

    now_utc = normalize_utc_iso8601(runtime.now_fn())
    journey_id = validate_opaque_id(
        runtime.id_factory("journey"), "journey_id"
    )

    journey = runtime.get_sim_repo().save_passenger_journey_itinerary(
        passenger_sub=passenger_sub,
        journey_id=journey_id,
        legs=normalized_legs,
        connections=connections,
        selected_at_utc=now_utc,
    )

    return _json_response(
        201,
        {
            "journey": _sanitize_passenger_journey_record(journey),
            "data_mode": "SYNTHETIC",
            "realtime_status": "UNAVAILABLE",
        },
    )



def _handle_get_station_facilities(
    station_id: str, runtime: CommandRuntime
) -> dict[str, Any]:
    clean_station = validate_opaque_id(station_id, field_name="station_id")
    bundle = runtime.get_dataset_bundle()
    graph = bundle.get_station_graph(clean_station)
    nodes = list(graph.get("nodes") or [])
    edges = list(graph.get("edges") or [])

    non_step_free_types = {"stairs", "staircase", "escalator", "steps"}
    facilities = []
    for idx, n in enumerate(nodes):
        node_type = str(n.get("node_type") or "concourse")
        node_type_lower = node_type.lower()
        raw_status = n.get("availability_status") or n.get("status")
        if raw_status:
            status = str(raw_status).upper()
        elif node_type_lower == "lift":
            status = "UNKNOWN"
        else:
            status = "OPERATIONAL"

        if node_type_lower in non_step_free_types:
            is_step_free = False
        elif node_type_lower == "lift" and status not in {"AVAILABLE", "OPERATIONAL", "OPEN"}:
            is_step_free = False
        else:
            is_step_free = bool(n.get("step_free", True))

        facilities.append(
            {
                "facility_id": str(n.get("node_id") or f"{clean_station}-node-{idx}"),
                "type": node_type,
                "step_free": is_step_free,
                "status": status,
            }
        )

    accessibility_constraints = []
    for e in edges:
        from_n = e.get("from_node") or e.get("from_node_id") or "UNKNOWN_FROM"
        to_n = e.get("to_node") or e.get("to_node_id") or "UNKNOWN_TO"
        edge_id = str(e.get("edge_id") or f"{from_n}->{to_n}")
        edge_status = str(e.get("availability_status") or e.get("status") or "UNKNOWN").upper()
        edge_step_free = bool(e.get("step_free", False)) and edge_status in {"AVAILABLE", "OPEN", "OPERATIONAL"}
        if not edge_step_free or edge_status not in {"AVAILABLE", "OPEN", "OPERATIONAL"}:
            accessibility_constraints.append(
                {
                    "edge_id": edge_id,
                    "from_node": str(from_n),
                    "to_node": str(to_n),
                    "step_free": edge_step_free,
                    "status": edge_status,
                }
            )

    return _json_response(
        200,
        {
            "station_id": clean_station,
            "data_mode": "SYNTHETIC",
            "facilities": facilities,
            "accessibility_constraints": accessibility_constraints,
            "synthetic_disclosure": (
                "Synthetic station facility status and accessibility constraints only. "
                "No live railway station telemetry is used."
            ),
        },
    )


def _handle_passenger_notifications(
    event: Mapping[str, Any], runtime: CommandRuntime
) -> dict[str, Any]:
    passenger_sub = _require_passenger_jwt(event, runtime)
    sim_repo = runtime.get_sim_repo()
    persisted_items = sim_repo.list_passenger_notifications(passenger_sub=passenger_sub)
    saved = sim_repo.list_passenger_journeys(passenger_sub=passenger_sub)
    notifications = [
        {
            "notification_id": item.get("notification_id"),
            "journey_id": item.get("journey_id"),
            "scenario_id": item.get("scenario_id"),
            "cycle_id": item.get("cycle_id"),
            "decision": item.get("decision"),
            "severity": "INFO" if item.get("decision") == "STATUS_ONLY" else "WARNING",
            "message": item.get("message") or item.get("reason") or "",
            "reason": item.get("reason") or "",
            "affected_legs": list(item.get("affected_legs") or []),
            "evidence_refs": list(item.get("evidence_refs") or []),
            "status": item.get("status") or "AVAILABLE_IN_PORTAL",
            "delivery_channel": item.get("delivery_channel") or "IN_APP_ONLY",
            "created_at": item.get("created_at"),
            "advisory_only": True,
            "data_mode": "SYNTHETIC",
        }
        for item in persisted_items
    ]
    for item in saved:
        if not _is_synthetic_passenger_itinerary(item):
            continue
        for conn in item.get("connections") or []:
            status = str(conn.get("status") or "UNKNOWN")
            if status in {"UNKNOWN", "AT_RISK", "STALE", "UNAVAILABLE", "REVIEW_REQUIRED"}:
                notifications.append(
                    {
                        "notification_id": f"notif-{item.get('journey_id')}-{conn.get('connection_id')}",
                        "journey_id": item.get("journey_id"),
                        "transfer_station_id": conn.get("transfer_station_id"),
                        "severity": "ADVISORY" if status == "UNKNOWN" else "WARNING",
                        "connection_status": status,
                        "reason_codes": list(conn.get("reason_codes") or []),
                        "advisory_only": True,
                        "data_mode": "SYNTHETIC",
                    }
                )
    return _json_response(
        200,
        {
            "notifications": notifications,
            "data_mode": "SYNTHETIC",
            "synthetic_disclosure": (
                "Synthetic passenger-impact notifications derived from canonical synthetic state. "
                "Advisory only; AI does not execute operational changes."
            ),
        },
    )


handler = lambda_handler
