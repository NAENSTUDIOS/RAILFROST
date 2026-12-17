"""AWS Lambda HTTP API Gateway v2 handler for RAILFROST Command & Read endpoints.

Implements the six approved RAILFROST v2.0 HTTP routes behind Amazon API
Gateway HTTP API, persisting accepted scenario state in DynamoDB, loading
fixtures strictly from private S3, publishing ``ScenarioRequested`` events to
EventBridge with explicit entry verification, and enforcing Cognito JWT
``operator`` group authorization on privileged routes.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import re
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
    MAX_HTTP_PAYLOAD_BYTES,
    PipelineStage,
    SCHEMA_VERSION,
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
_RE_OPERATOR_ACK = re.compile(
    r"^/v1/operator/scenarios/(?P<scenario_id>[^/]+)/acknowledge$"
)

_STATUS_MAP: tuple[tuple[type[RailfrostError], int], ...] = (
    (UnauthorizedError, 401),
    (ForbiddenError, 403),
    (ResourceNotFoundError, 404),
    (IdempotencyConflictError, 409),
    (PayloadTooLargeError, 413),
    (UnsupportedMediaTypeError, 415),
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
        expected_dataset = (
            os.environ.get("RAILFROST_DATASET_VERSION", DATASET_VERSION).strip()
            or DATASET_VERSION
        )
        expected_bundle = (
            os.environ.get("RAILFROST_ENGINE_BUNDLE_VERSION", ENGINE_BUNDLE_VERSION).strip()
            or ENGINE_BUNDLE_VERSION
        )

        ddb = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        s3 = s3_client or boto3.client("s3", region_name=region_name)
        eb = events_client or boto3.client("events", region_name=region_name)
        sqs = sqs_client or (
            boto3.client("sqs", region_name=region_name) if dlq_url else None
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
        return {str(g).strip() for g in raw_groups if str(g).strip()}
    text = str(raw_groups).strip()
    if not text:
        return set()
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return set()
        tokens = [tok.strip().strip("'\"") for tok in re.split(r"[\s,]+", inner)]
        return {t for t in tokens if t}
    return {t for t in re.split(r"[\s,]+", text) if t}


def _require_operator_jwt(event: Mapping[str, Any]) -> str:
    """Validate Cognito JWT claims and 'operator' group membership without logging tokens."""
    req_ctx = event.get("requestContext")
    if not isinstance(req_ctx, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Operator authentication is required.")
    authorizer = req_ctx.get("authorizer")
    if not isinstance(authorizer, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Operator authentication is required.")
    jwt_block = authorizer.get("jwt")
    if not isinstance(jwt_block, Mapping):
        raise UnauthorizedError("UNAUTHORIZED", "Operator JWT claims are missing.")
    claims = jwt_block.get("claims")
    if not isinstance(claims, Mapping) or not str(claims.get("sub", "")).strip():
        raise UnauthorizedError("UNAUTHORIZED", "Operator JWT subject claim is missing.")

    groups = _parse_cognito_groups(claims.get("cognito:groups"))
    if "operator" not in groups:
        raise ForbiddenError(
            "OPERATOR_GROUP_REQUIRED",
            "Authenticated account does not belong to the 'operator' group.",
        )
    return "operator"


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


def _handle_post_scenarios(
    event: Mapping[str, Any],
    headers: Mapping[str, str],
    runtime: CommandRuntime,
) -> dict[str, Any]:
    body = _parse_json_body(event, headers)
    now_utc = normalize_utc_iso8601(runtime.now_fn())
    scenario_id = validate_opaque_id(
        runtime.id_factory("scn"), field_name="scenario_id"
    )
    event_id = validate_opaque_id(runtime.id_factory("evt"), field_name="event_id")

    context, origin_node_id, destination_node_id = _build_scenario_context_and_route(
        body=body,
        scenario_id=scenario_id,
        now_utc=now_utc,
        runtime=runtime,
    )

    idempotency_key_header = headers.get("idempotency-key")
    if idempotency_key_header is not None and idempotency_key_header.strip():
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


def _handle_get_scenario(scenario_id: str, runtime: CommandRuntime) -> dict[str, Any]:
    clean_id = validate_opaque_id(scenario_id, field_name="scenarioId")
    record_bundle = runtime.repo.get_scenario_bundle(clean_id)
    meta = record_bundle["meta"]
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
    if requested_version != runtime.expected_dataset_version:
        raise ContractValidationError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{requested_version}'.",
        )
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
    if requested_version != runtime.expected_dataset_version:
        raise ContractValidationError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{requested_version}'.",
        )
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
    _require_operator_jwt(event)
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
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    dlq_status: dict[str, Any] = {
        "configured": bool(runtime.dlq_url),
        "archived_dlq_count": len(dlq_archived),
        "dlq_exhausted_scenarios": dlq_archived,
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
    role = _require_operator_jwt(event)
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

    return _error_response(
        404, error_code="ROUTE_NOT_FOUND", message="Requested API route does not exist."
    )


_DEFAULT_RUNTIME: CommandRuntime | None = None
_DEFAULT_RUNTIME_SIGNATURE: tuple[str, str, str, str] | None = None


def _get_default_runtime() -> CommandRuntime:
    global _DEFAULT_RUNTIME, _DEFAULT_RUNTIME_SIGNATURE
    sig = (
        os.environ.get("AWS_REGION", "ap-south-1").strip(),
        os.environ.get("RAILFROST_TABLE_NAME", "").strip(),
        os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip(),
        os.environ.get("RAILFROST_EVENT_BUS_NAME", "").strip(),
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


handler = lambda_handler
