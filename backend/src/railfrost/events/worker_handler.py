"""AWS Lambda SQS worker handler executing RAILFROST v2.0 intelligence engines.

Consumes EventBridge ``ScenarioRequested`` envelopes delivered via SQS,
enforces application-level idempotency via AWS Lambda Powertools
``DynamoDBPersistenceLayer``, loads versioned fixtures strictly from private S3,
runs the deterministic coupled engine orchestrator, and persists results to
DynamoDB with partial-batch failure semantics.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import time
from typing import Any

from aws_lambda_powertools import Logger, Metrics
from aws_lambda_powertools.metrics import MetricUnit
from aws_lambda_powertools.utilities.batch import (
    BatchProcessor,
    EventType,
    process_partial_response,
)
from aws_lambda_powertools.utilities.data_classes.sqs_event import SQSRecord
from aws_lambda_powertools.utilities.idempotency import (
    DynamoDBPersistenceLayer,
    IdempotencyConfig,
    idempotent_function,
)
from aws_lambda_powertools.utilities.idempotency.exceptions import (
    IdempotencyAlreadyInProgressError,
    IdempotencyValidationError,
)
from aws_lambda_powertools.utilities.typing import LambdaContext
import boto3

from railfrost.domain.constants import (
    DATASET_VERSION,
    DEFAULT_SQS_MAX_RECEIVE_COUNT,
    DYNAMODB_TTL_DAYS,
    ENGINE_BUNDLE_VERSION,
    EVENT_SOURCE_COMMAND,
    PipelineStage,
    SCHEMA_VERSION,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    DatasetLoadError,
    IntegrityMismatchError,
    PersistenceError,
    RailfrostError,
)
from railfrost.engines import run_coupled_engines
from railfrost.events.contracts import EVENT_TYPE_SCENARIO_REQUESTED
from railfrost.provenance.freshness import format_utc_iso8601, normalize_utc_iso8601
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.repositories.dynamo_keys import POWERTOOLS_IDEMPOTENCY_PK
from railfrost.repositories.dynamo_repo import DynamoDBScenarioRepository
from railfrost.repositories.simulation_repo import SimulationRepository
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.schemas.scenario import (
    ScenarioContext,
    assert_no_forbidden_pii,
    validate_opaque_id,
)

logger = Logger(service="railfrost-worker", utc=True)
metrics = Metrics(namespace="RAILFROST", service="railfrost-worker")

_REQUIRED_DETAIL_FIELDS = (
    "schema_version",
    "event_type",
    "event_id",
    "scenario_id",
    "occurred_at",
    "corridor_id",
    "disruption",
    "data_mode",
    "dataset_version",
    "engine_bundle_version",
    "input_hash",
)

_NON_RECOVERABLE_ERROR_CODES: frozenset[str] = frozenset(
    {
        "INPUT_HASH_MISMATCH",
        "DATASET_VERSION_MISMATCH",
        "ENGINE_BUNDLE_VERSION_MISMATCH",
        "CORRIDOR_ID_MISMATCH",
        "MISSING_SCENARIO_CONTEXT",
        "CANONICAL_HASH_VERIFICATION_FAILED",
        "MISSING_ROUTE_QUERY",
        "INVALID_DATASET_SCHEMA",
        "INVALID_DATASET_MODE",
        "MISSING_DATASET_LIMITATIONS",
        "FORBIDDEN_PII_FIELD",
        "UNSUPPORTED_EVENT_SCHEMA_VERSION",
        "UNSUPPORTED_EVENT_TYPE",
        "UNSUPPORTED_DATASET_VERSION",
        "UNSUPPORTED_ENGINE_BUNDLE_VERSION",
        "SCENARIO_TERMINAL_FAILURE",
    }
)


def _parse_receive_count(record: SQSRecord) -> int:
    attrs = record.attributes if isinstance(record.attributes, Mapping) else {}
    raw = attrs.get("ApproximateReceiveCount", 1)
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        return 1
    return max(1, parsed)


def _is_dlq_record(record: SQSRecord, runtime: "WorkerRuntime") -> bool:
    arn = str(getattr(record, "event_source_arn", "") or "").strip()
    if not arn:
        return False
    if runtime.dlq_arn and arn == runtime.dlq_arn:
        return True
    return arn.endswith("-scenario-dlq")


def _utc_now_iso() -> str:
    return format_utc_iso8601(datetime.now(timezone.utc))


def build_worker_persistence_layer(
    *,
    table_name: str,
    dynamodb_client: Any | None = None,
    region_name: str = "ap-south-1",
) -> DynamoDBPersistenceLayer:
    """Create the Powertools DynamoDB persistence layer aligned with RailfrostTable."""
    client = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
    return DynamoDBPersistenceLayer(
        table_name=table_name,
        key_attr="PK",
        sort_key_attr="SK",
        static_pk_value=POWERTOOLS_IDEMPOTENCY_PK,
        expiry_attr="expires_at",
        in_progress_expiry_attr="in_progress_expiration",
        status_attr="idempotency_status",
        data_attr="idempotency_data",
        validation_key_attr="idempotency_validation",
        boto3_client=client,
    )


def build_worker_idempotency_config(
    *,
    expires_after_seconds: int = DYNAMODB_TTL_DAYS * 86400,
) -> IdempotencyConfig:
    """Build Powertools IdempotencyConfig keyed on event_id with payload validation."""
    return IdempotencyConfig(
        event_key_jmespath="event_id",
        payload_validation_jmespath="payload_fingerprint",
        raise_on_no_idempotency_key=True,
        expires_after_seconds=expires_after_seconds,
        use_local_cache=False,
        hash_function="sha256",
    )


@dataclass(slots=True)
class WorkerRuntime:
    """Dependency bundle for the RAILFROST SQS Worker Lambda."""

    table_name: str
    fixtures_bucket: str
    region_name: str
    repo: DynamoDBScenarioRepository
    s3_repo: S3FixtureRepository
    persistence_store: DynamoDBPersistenceLayer
    idempotency_config: IdempotencyConfig
    expected_dataset_version: str = DATASET_VERSION
    expected_engine_bundle_version: str = ENGINE_BUNDLE_VERSION
    max_receive_count: int = DEFAULT_SQS_MAX_RECEIVE_COUNT
    dlq_arn: str | None = None
    now_fn: Callable[[], str] = _utc_now_iso

    @classmethod
    def from_env(
        cls,
        *,
        dynamodb_client: Any | None = None,
        s3_client: Any | None = None,
        persistence_store: DynamoDBPersistenceLayer | None = None,
        idempotency_config: IdempotencyConfig | None = None,
        now_fn: Callable[[], str] = _utc_now_iso,
    ) -> "WorkerRuntime":
        region_name = os.environ.get("AWS_REGION", "ap-south-1").strip() or "ap-south-1"
        table_name = os.environ.get("RAILFROST_TABLE_NAME", "").strip()
        fixtures_bucket = os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip()
        expected_dataset = (
            os.environ.get("RAILFROST_DATASET_VERSION", DATASET_VERSION).strip()
            or DATASET_VERSION
        )
        expected_bundle = (
            os.environ.get("RAILFROST_ENGINE_BUNDLE_VERSION", ENGINE_BUNDLE_VERSION).strip()
            or ENGINE_BUNDLE_VERSION
        )
        raw_max_rcv = os.environ.get(
            "RAILFROST_SQS_MAX_RECEIVE_COUNT", str(DEFAULT_SQS_MAX_RECEIVE_COUNT)
        ).strip()
        try:
            max_receive_count = max(1, int(raw_max_rcv))
        except ValueError:
            max_receive_count = DEFAULT_SQS_MAX_RECEIVE_COUNT
        dlq_arn = os.environ.get("RAILFROST_DLQ_ARN", "").strip() or None

        ddb = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        s3 = s3_client or boto3.client("s3", region_name=region_name)
        repo = DynamoDBScenarioRepository(
            table_name=table_name,
            dynamodb_client=ddb,
            region_name=region_name,
        )
        s3_repo = S3FixtureRepository(
            bucket_name=fixtures_bucket,
            s3_client=s3,
            region_name=region_name,
        )
        store = persistence_store or build_worker_persistence_layer(
            table_name=table_name,
            dynamodb_client=ddb,
            region_name=region_name,
        )
        config = idempotency_config or build_worker_idempotency_config()
        return cls(
            table_name=table_name,
            fixtures_bucket=fixtures_bucket,
            region_name=region_name,
            repo=repo,
            s3_repo=s3_repo,
            persistence_store=store,
            idempotency_config=config,
            expected_dataset_version=expected_dataset,
            expected_engine_bundle_version=expected_bundle,
            max_receive_count=max_receive_count,
            dlq_arn=dlq_arn,
            now_fn=now_fn,
        )


def parse_sqs_eventbridge_envelope(
    raw_body: str,
    *,
    expected_dataset_version: str = DATASET_VERSION,
    expected_engine_bundle_version: str = ENGINE_BUNDLE_VERSION,
) -> dict[str, Any]:
    """Parse and strictly validate an EventBridge ScenarioRequested envelope inside SQS."""
    try:
        envelope = json.loads(raw_body)
    except (TypeError, ValueError) as exc:
        raise ContractValidationError(
            "INVALID_SQS_JSON_BODY",
            "SQS record body is not valid JSON.",
        ) from exc

    if not isinstance(envelope, Mapping):
        raise ContractValidationError(
            "INVALID_EVENT_ENVELOPE",
            "SQS record body must deserialize to a JSON object.",
        )

    assert_no_forbidden_pii(envelope)

    if envelope.get("source") != EVENT_SOURCE_COMMAND:
        raise ContractValidationError(
            "UNSUPPORTED_EVENT_SOURCE",
            "EventBridge event source does not match railfrost.command.",
        )
    if envelope.get("detail-type") != EVENT_TYPE_SCENARIO_REQUESTED:
        raise ContractValidationError(
            "UNSUPPORTED_DETAIL_TYPE",
            "EventBridge detail-type does not match ScenarioRequested.",
        )

    detail = envelope.get("detail")
    if not isinstance(detail, Mapping):
        raise ContractValidationError(
            "MISSING_EVENT_DETAIL",
            "EventBridge envelope is missing detail payload.",
        )

    for required_field in _REQUIRED_DETAIL_FIELDS:
        if required_field not in detail:
            raise ContractValidationError(
                "MISSING_EVENT_FIELD",
                f"ScenarioRequested detail is missing required field '{required_field}'.",
            )

    if detail.get("schema_version") != SCHEMA_VERSION:
        raise ContractValidationError(
            "UNSUPPORTED_EVENT_SCHEMA_VERSION",
            f"Unsupported event schema_version '{detail.get('schema_version')}'.",
        )
    if detail.get("event_type") != EVENT_TYPE_SCENARIO_REQUESTED:
        raise ContractValidationError(
            "UNSUPPORTED_EVENT_TYPE",
            f"Unsupported event_type '{detail.get('event_type')}'.",
        )
    if detail.get("dataset_version") != expected_dataset_version:
        raise DatasetLoadError(
            "UNSUPPORTED_DATASET_VERSION",
            f"Unsupported dataset_version '{detail.get('dataset_version')}'.",
        )
    if detail.get("engine_bundle_version") != expected_engine_bundle_version:
        raise ContractValidationError(
            "UNSUPPORTED_ENGINE_BUNDLE_VERSION",
            f"Unsupported engine_bundle_version '{detail.get('engine_bundle_version')}'.",
        )

    event_id = validate_opaque_id(str(detail["event_id"]), field_name="event_id")
    scenario_id = validate_opaque_id(
        str(detail["scenario_id"]), field_name="scenario_id"
    )
    corridor_id = validate_opaque_id(
        str(detail["corridor_id"]), field_name="corridor_id"
    )
    occurred_at = normalize_utc_iso8601(str(detail["occurred_at"]))
    input_hash = str(detail["input_hash"]).strip()
    if len(input_hash) < 32:
        raise ContractValidationError(
            "INVALID_INPUT_HASH",
            "ScenarioRequested detail input_hash is invalid.",
        )

    normalized_detail = {
        "schema_version": SCHEMA_VERSION,
        "event_type": EVENT_TYPE_SCENARIO_REQUESTED,
        "event_id": event_id,
        "scenario_id": scenario_id,
        "occurred_at": occurred_at,
        "corridor_id": corridor_id,
        "disruption": dict(detail["disruption"])
        if isinstance(detail["disruption"], Mapping)
        else detail["disruption"],
        "data_mode": str(detail["data_mode"]),
        "dataset_version": str(detail["dataset_version"]),
        "engine_bundle_version": str(detail["engine_bundle_version"]),
        "input_hash": input_hash,
    }
    payload_fingerprint = hashlib.sha256(
        canonical_json_dumps(normalized_detail).encode("utf-8")
    ).hexdigest()
    return {
        "event_id": event_id,
        "payload_fingerprint": payload_fingerprint,
        "detail": normalized_detail,
    }


def _execute_validated_event(
    *,
    event_envelope: Mapping[str, Any],
    runtime: WorkerRuntime,
) -> dict[str, Any]:
    """Execute engines deterministically and persist outputs for one validated event."""
    detail = event_envelope["detail"]
    scenario_id = str(detail["scenario_id"])
    event_id = str(detail["event_id"])
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    meta = runtime.repo.get_scenario_record(scenario_id)
    if meta.get("input_hash") != detail["input_hash"]:
        raise IntegrityMismatchError(
            "INPUT_HASH_MISMATCH",
            "Stored scenario input_hash does not match ScenarioRequested event.",
        )
    if meta.get("dataset_version") != detail["dataset_version"]:
        raise IntegrityMismatchError(
            "DATASET_VERSION_MISMATCH",
            "Stored scenario dataset_version does not match ScenarioRequested event.",
        )
    if meta.get("engine_bundle_version") != detail["engine_bundle_version"]:
        raise IntegrityMismatchError(
            "ENGINE_BUNDLE_VERSION_MISMATCH",
            "Stored scenario engine_bundle_version does not match ScenarioRequested event.",
        )
    if meta.get("corridor_id") != detail["corridor_id"]:
        raise IntegrityMismatchError(
            "CORRIDOR_ID_MISMATCH",
            "Stored scenario corridor_id does not match ScenarioRequested event.",
        )

    raw_context = meta.get("scenario_context")
    if not isinstance(raw_context, Mapping):
        raise IntegrityMismatchError(
            "MISSING_SCENARIO_CONTEXT",
            "Stored scenario META record is missing scenario_context.",
        )
    context = ScenarioContext.from_dict(
        raw_context,
        evaluation_reference_time=str(meta.get("occurred_at") or detail["occurred_at"]),
    )
    if context.input_hash != detail["input_hash"]:
        raise IntegrityMismatchError(
            "CANONICAL_HASH_VERIFICATION_FAILED",
            "Reconstructed ScenarioContext input_hash does not match event input_hash.",
        )

    route_query = meta.get("route_query")
    if not isinstance(route_query, Mapping):
        raise ContractValidationError(
            "MISSING_ROUTE_QUERY",
            "Stored scenario META record is missing origin/destination route nodes.",
        )
    origin_node_id = validate_opaque_id(
        str(route_query.get("origin_node_id", "")), field_name="origin_node_id"
    )
    destination_node_id = validate_opaque_id(
        str(route_query.get("destination_node_id", "")),
        field_name="destination_node_id",
    )

    runtime.repo.mark_worker_started(
        scenario_id=scenario_id,
        occurred_at=context.occurred_at,
        event_id=event_id,
        now_utc=now_utc,
    )
    logger.info(
        "Worker execution started",
        extra={
            "stage": PipelineStage.WORKER_STARTED.value,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "dataset_version": context.dataset_version,
            "engine_bundle_version": context.engine_bundle_version,
        },
    )

    dataset_bundle = runtime.s3_repo.load_dataset_bundle(context.dataset_version)
    # Verify corridor exists in authoritative S3 dataset before engine computation.
    dataset_bundle.get_corridor_payload(context.corridor_id)
    station_graph = dataset_bundle.get_station_graph(
        context.station_graph_ref.station_id
    )

    perf_start = time.perf_counter()
    completed_at_utc = normalize_utc_iso8601(runtime.now_fn())
    bundle = run_coupled_engines(
        context,
        station_graph=station_graph,
        origin_node_id=origin_node_id,
        destination_node_id=destination_node_id,
        generated_at=completed_at_utc,
    )
    duration_ms = max(0, int(round((time.perf_counter() - perf_start) * 1000)))

    runtime.repo.persist_execution_results(
        scenario_id=scenario_id,
        occurred_at=context.occurred_at,
        event_id=event_id,
        bundle=bundle,
        now_utc=completed_at_utc,
        duration_ms=duration_ms,
    )

    decision = str(bundle.alert_gate.result.get("decision", "UNKNOWN"))
    if meta.get("owner_role") == "JUDGE":
        notification_summary = {
            "status": "NOT_APPLICABLE",
            "reason": "judge_workspace_scenarios_do_not_send_passenger_notifications",
        }
    else:
        notification_summary = _dispatch_canonical_passenger_notifications(
            runtime,
            context=context,
            bundle=bundle,
            scenario_id=scenario_id,
            event_id=event_id,
            completed_at_utc=completed_at_utc,
        )
    if meta.get("owner_role") == "JUDGE":
        runtime.repo.release_judge_execution(scenario_id, now_utc=completed_at_utc)
    logger.info(
        "Worker execution and persistence completed",
        extra={
            "stage": PipelineStage.SCENARIO_COMPLETED.value,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "dataset_version": context.dataset_version,
            "engine_bundle_version": context.engine_bundle_version,
            "duration_ms": duration_ms,
            "alert_gate_decision": decision,
        },
    )
    metrics.add_metric(name="ScenarioCompleted", unit=MetricUnit.Count, value=1)
    metrics.add_metric(
        name="WorkerExecutionDurationMs",
        unit=MetricUnit.Milliseconds,
        value=float(duration_ms),
    )

    return {
        "scenario_id": scenario_id,
        "event_id": event_id,
        "state": "COMPLETE",
        "input_hash": bundle.provenance.input_hash,
        "alert_gate_decision": decision,
        "passenger_notifications": notification_summary,
        "duration_ms": duration_ms,
    }


def _dispatch_canonical_passenger_notifications(
    runtime: WorkerRuntime,
    *,
    context: ScenarioContext,
    bundle: Any,
    scenario_id: str,
    event_id: str,
    completed_at_utc: str,
) -> dict[str, Any]:
    """Resolve saved passenger journeys server-side and persist canonical ALERT_GATE notifications."""
    sim_repo = getattr(runtime, "sim_repo", None) or SimulationRepository(
        table_name=runtime.repo.table_name,
        dynamodb_client=runtime.repo.client,
        region_name=runtime.region_name,
    )
    decision = str(bundle.alert_gate.result.get("decision", "UNKNOWN"))
    notification_eligible = bool(bundle.alert_gate.result.get("notification_eligible", False))
    reason_codes = [str(r) for r in (bundle.alert_gate.result.get("reason_codes") or [])]
    reason = ", ".join(reason_codes) if reason_codes else str(bundle.alert_gate.explanation or "")

    indexed_journeys = sim_repo.list_indexed_passenger_journeys()
    disrupted_services = {
        str(s).strip()
        for s in (
            getattr(context.transfer_requirements, "from_service_id", None),
            getattr(context.transfer_requirements, "to_service_id", None),
        )
        if s
    }
    disrupted_stops = {
        str(s).strip()
        for s in (
            getattr(context.transfer_requirements, "transfer_station_id", None),
            getattr(context.station_graph_ref, "station_id", None),
        )
        if s
    }

    matched = 0
    persisted = 0
    duplicates = 0
    suppressed = 0
    notification_ids: list[str] = []

    conn_notice = bundle.alert_gate.result.get("connection_notice") or {}
    route_guidance = bundle.alert_gate.result.get("route_guidance") or {}
    safe_message = str(
        conn_notice.get("summary")
        or route_guidance.get("note")
        or bundle.alert_gate.explanation
        or f"Canonical synthetic rail alert status: {decision}."
    )
    evidence_refs = [
        f"SCENARIO#{scenario_id}#ENGINE#ALERT_GATE",
        f"SCENARIO#{scenario_id}#RESULT#SUMMARY",
    ]

    for entry in indexed_journeys:
        passenger_sub = str(entry.get("passenger_sub") or "").strip()
        journey_id = str(entry.get("journey_id") or "").strip()
        if not passenger_sub or not journey_id:
            continue

        legs = list(entry.get("legs") or [])
        affected_legs = [
            leg
            for leg in legs
            if str(leg.get("service_id") or "").strip() in disrupted_services
            or str(leg.get("board_stop_id") or "").strip() in disrupted_stops
            or str(leg.get("alight_stop_id") or "").strip() in disrupted_stops
        ]
        if not affected_legs:
            entry_services = {str(s).strip() for s in (entry.get("service_ids") or [])}
            entry_stops = {str(s).strip() for s in (entry.get("stop_ids") or [])}
            if not (entry_services & disrupted_services) and not (entry_stops & disrupted_stops):
                continue

        matched += 1
        # SUPPRESS never invokes notification persistence.
        if decision == "SUPPRESS":
            suppressed += 1
            continue
        # Only persist when ALERT_GATE policy permits passenger-facing notification.
        if decision not in {"PASSENGER_INFO", "ACTIONABLE", "STATUS_ONLY"} and not notification_eligible:
            continue

        res = sim_repo.persist_passenger_notifications_idempotent(
            passenger_sub=passenger_sub,
            journey_id=journey_id,
            scenario_id=scenario_id,
            cycle_id=event_id,
            decision=decision,
            occurred_at=completed_at_utc,
            affected_legs=affected_legs,
            reason=reason,
            message=safe_message,
            evidence_refs=evidence_refs,
        )
        if res.get("persisted"):
            persisted += 1
        elif res.get("duplicate"):
            duplicates += 1
        if res.get("notification_id"):
            notification_ids.append(str(res["notification_id"]))

    return {
        "decision": decision,
        "matched_journeys": matched,
        "persisted": persisted,
        "duplicates": duplicates,
        "suppressed": suppressed,
        "notification_ids": notification_ids,
    }


def _extract_eventbridge_dlq_metadata(
    record: SQSRecord,
) -> tuple[str | None, dict[str, str]]:
    """Extract sanitized EventBridge DeadLetterConfig SQS message attributes if present."""
    attrs = getattr(record, "message_attributes", None)
    if not isinstance(attrs, Mapping) or not attrs:
        return None, {}

    extracted: dict[str, str] = {}
    for attr_name in ("ERROR_CODE", "ERROR_MESSAGE", "RULE_ARN", "TARGET_ARN"):
        raw_val = attrs.get(attr_name)
        if raw_val is None:
            continue
        str_val = getattr(raw_val, "string_value", None)
        if str_val is None and isinstance(raw_val, Mapping):
            str_val = raw_val.get("stringValue") or raw_val.get("StringValue")
        if isinstance(str_val, str) and str_val.strip():
            limit = 200 if attr_name == "ERROR_MESSAGE" else 160
            extracted[attr_name.lower()] = str_val.strip()[:limit]

    if not extracted:
        return None, {}

    assert_no_forbidden_pii(extracted, "eventbridge_dlq_attributes")
    raw_err_code = extracted.get("error_code", "")
    normalized_code = re.sub(r"[^A-Z0-9_]+", "_", raw_err_code.upper()).strip("_")
    reason_code = (
        f"EVENTBRIDGE_TARGET_{normalized_code[:32]}"
        if normalized_code
        else "EVENTBRIDGE_TARGET_DELIVERY_FAILED"
    )
    return reason_code, extracted


def _parse_simulation_cycle_dlq_payload(raw_obj: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and extract sanitized metadata for a dead-lettered simulation-cycle SQS payload."""
    assert_no_forbidden_pii(raw_obj, "simulation_cycle_dlq")
    run_id = validate_opaque_id(str(raw_obj.get("run_id") or raw_obj.get("runId") or ""), "run_id")
    cycle_event_id = validate_opaque_id(
        str(raw_obj.get("cycle_event_id") or raw_obj.get("eventId") or ""), "cycle_event_id"
    )
    raw_idx = raw_obj.get("cycle_index", raw_obj.get("cycleNumber"))
    if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 1 or raw_idx > 99:
        raise ContractValidationError("INVALID_CYCLE_INDEX", "cycle_index must be 1..99.")
    raw_sv = raw_obj.get("state_version", raw_obj.get("stateVersion"))
    state_version: int | None = None
    if raw_sv is not None and not isinstance(raw_sv, bool) and isinstance(raw_sv, int) and raw_sv >= 1:
        state_version = raw_sv
    raw_occ = raw_obj.get("occurredAt") or raw_obj.get("occurred_at")
    occurred_at = normalize_utc_iso8601(str(raw_occ)) if isinstance(raw_occ, str) and raw_occ.strip() else None
    return {
        "run_id": run_id,
        "cycle_event_id": cycle_event_id,
        "cycle_index": raw_idx,
        "state_version": state_version,
        "occurred_at": occurred_at,
    }


def _process_dlq_record(
    record: SQSRecord,
    *,
    runtime: WorkerRuntime,
) -> dict[str, Any]:
    """Observe a dead-lettered message reliably with explicit Scenario vs Simulation-Cycle vs Malformed classification."""
    receive_count = _parse_receive_count(record)
    eb_reason_code, eb_metadata = _extract_eventbridge_dlq_metadata(record)
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    # 1. Inspect raw JSON structure to distinguish Scenario EventBridge vs Simulation Cycle vs Malformed
    raw_obj: Any = None
    json_error_code: str | None = None
    try:
        raw_obj = json.loads(record.body)
        if isinstance(raw_obj, Mapping):
            assert_no_forbidden_pii(raw_obj)
        else:
            json_error_code = "INVALID_EVENT_ENVELOPE"
    except RailfrostError as exc:
        json_error_code = exc.error_code
    except (TypeError, ValueError):
        json_error_code = "INVALID_SQS_JSON_BODY"

    # 2. Simulation-Cycle DLQ classification (distinct SIMULATION_CYCLE_DLQ diagnostic record, zero scenario mutation)
    if (
        json_error_code is None
        and isinstance(raw_obj, Mapping)
        and ("run_id" in raw_obj or "runId" in raw_obj)
        and any(k in raw_obj for k in ("cycle_event_id", "eventId", "cycle_index", "cycleNumber"))
        and raw_obj.get("source") != EVENT_SOURCE_COMMAND
    ):
        try:
            sim_meta = _parse_simulation_cycle_dlq_payload(raw_obj)
            reason_code = eb_reason_code or "SIMULATION_CYCLE_DLQ_EXHAUSTED"
            runtime.repo.record_simulation_cycle_dlq_failure(
                run_id=sim_meta["run_id"],
                cycle_event_id=sim_meta["cycle_event_id"],
                cycle_index=sim_meta["cycle_index"],
                message_id=record.message_id,
                receive_count=receive_count,
                reason_code=reason_code,
                now_utc=now_utc,
                state_version=sim_meta["state_version"],
                occurred_at=sim_meta["occurred_at"],
            )
            logger.error(
                "Simulation-cycle DLQ message archived distinctly",
                extra={
                    "stage": PipelineStage.SQS_DLQ_ARCHIVED.value,
                    "dlq_classification": "SIMULATION_CYCLE_DLQ",
                    "run_id": sim_meta["run_id"],
                    "cycle_event_id": sim_meta["cycle_event_id"],
                    "cycle_index": sim_meta["cycle_index"],
                    "message_id": record.message_id,
                    "receive_count": receive_count,
                    "failure_reason_code": reason_code,
                },
            )
            metrics.add_metric(name="ScenarioDlqExhausted", unit=MetricUnit.Count, value=1)
            return {
                "dlq_archived": True,
                "dlq_classification": "SIMULATION_CYCLE_DLQ",
                "dlq_origin": "SIMULATION_CYCLE_SQS_REDRIVE",
                "run_id": sim_meta["run_id"],
                "cycle_event_id": sim_meta["cycle_event_id"],
                "cycle_index": sim_meta["cycle_index"],
                "message_id": record.message_id,
                "receive_count": receive_count,
            }
        except RailfrostError as exc:
            json_error_code = exc.error_code

    # 3. Scenario EventBridge DLQ or Malformed quarantine
    scenario_id: str | None = None
    event_id = ""
    occurred_at: str | None = None
    expected_input_hash: str | None = None
    dlq_origin = "EVENTBRIDGE_TARGET_DELIVERY" if eb_metadata else "SQS_WORKER_REDRIVE"
    reason_code = eb_reason_code or (f"DLQ_{json_error_code}" if json_error_code else "SQS_DLQ_EXHAUSTED")
    dlq_classification = "MALFORMED_DLQ" if json_error_code else "SCENARIO_DLQ"

    if json_error_code is None:
        try:
            envelope = parse_sqs_eventbridge_envelope(
                record.body,
                expected_dataset_version=runtime.expected_dataset_version,
                expected_engine_bundle_version=runtime.expected_engine_bundle_version,
            )
            detail = envelope["detail"]
            scenario_id = detail["scenario_id"]
            event_id = detail["event_id"]
            occurred_at = detail["occurred_at"]
            expected_input_hash = detail["input_hash"]
        except RailfrostError as exc:
            if not eb_reason_code:
                reason_code = f"DLQ_{exc.error_code}"
            dlq_classification = "MALFORMED_DLQ"
            scenario_id = None
            occurred_at = None
            expected_input_hash = None

    runtime.repo.mark_worker_dlq_exhausted(
        scenario_id=scenario_id,
        occurred_at=occurred_at,
        event_id=event_id,
        message_id=record.message_id,
        receive_count=receive_count,
        reason_code=reason_code,
        now_utc=now_utc,
        dlq_origin=dlq_origin,
        eventbridge_failure=eb_metadata or None,
        expected_input_hash=expected_input_hash,
    )
    if scenario_id is not None:
        runtime.repo.release_judge_execution(scenario_id, now_utc=now_utc)
    logger.error(
        "DLQ exhausted message observed and archived",
        extra={
            "stage": PipelineStage.SQS_DLQ_ARCHIVED.value,
            "dlq_classification": dlq_classification,
            "scenario_id": scenario_id or "UNKNOWN",
            "event_id": event_id or "UNKNOWN",
            "message_id": record.message_id,
            "receive_count": receive_count,
            "dlq_origin": dlq_origin,
            "failure_reason_code": reason_code,
        },
    )
    metrics.add_metric(name="ScenarioDlqExhausted", unit=MetricUnit.Count, value=1)
    return {
        "dlq_archived": True,
        "dlq_classification": dlq_classification,
        "dlq_origin": dlq_origin,
        "scenario_id": scenario_id or "UNKNOWN",
        "message_id": record.message_id,
        "receive_count": receive_count,
    }


def _process_single_sqs_record(
    record: SQSRecord,
    *,
    runtime: WorkerRuntime,
) -> dict[str, Any]:
    """Parse, validate, enforce Powertools idempotency, and execute one SQS record."""
    if _is_dlq_record(record, runtime):
        return _process_dlq_record(record, runtime=runtime)

    receive_count = _parse_receive_count(record)
    scenario_id_for_failure: str | None = None
    event_id_for_failure: str = ""
    occurred_at_for_failure: str | None = None

    try:
        envelope = parse_sqs_eventbridge_envelope(
            record.body,
            expected_dataset_version=runtime.expected_dataset_version,
            expected_engine_bundle_version=runtime.expected_engine_bundle_version,
        )
    except RailfrostError as exc:
        logger.error(
            "SQS message rejected during validation",
            extra={
                "stage": PipelineStage.SQS_MESSAGE_RECEIVED.value,
                "message_id": record.message_id,
                "receive_count": receive_count,
                "failure_reason_code": exc.error_code,
            },
        )
        metrics.add_metric(
            name="WorkerValidationFailure", unit=MetricUnit.Count, value=1
        )
        raise

    detail = envelope["detail"]
    scenario_id_for_failure = detail["scenario_id"]
    event_id_for_failure = detail["event_id"]
    occurred_at_for_failure = detail["occurred_at"]

    logger.info(
        "SQS ScenarioRequested received",
        extra={
            "stage": PipelineStage.SQS_MESSAGE_RECEIVED.value,
            "scenario_id": scenario_id_for_failure,
            "event_id": event_id_for_failure,
            "message_id": record.message_id,
            "receive_count": receive_count,
            "max_receive_count": runtime.max_receive_count,
            "dataset_version": detail["dataset_version"],
            "engine_bundle_version": detail["engine_bundle_version"],
        },
    )

    @idempotent_function(
        data_keyword_argument="event_envelope",
        persistence_store=runtime.persistence_store,
        config=runtime.idempotency_config,
        key_prefix=EVENT_TYPE_SCENARIO_REQUESTED,
    )
    def _run_idempotent(*, event_envelope: Mapping[str, Any]) -> dict[str, Any]:
        return _execute_validated_event(event_envelope=event_envelope, runtime=runtime)

    try:
        return _run_idempotent(event_envelope=envelope)
    except IdempotencyValidationError:
        logger.error(
            "Idempotency payload conflict detected",
            extra={
                "stage": PipelineStage.SCENARIO_FAILED.value,
                "scenario_id": scenario_id_for_failure,
                "event_id": event_id_for_failure,
                "message_id": record.message_id,
                "failure_reason_code": "IDEMPOTENCY_PAYLOAD_CONFLICT",
            },
        )
        metrics.add_metric(
            name="IdempotencyPayloadConflict", unit=MetricUnit.Count, value=1
        )
        raise
    except IdempotencyAlreadyInProgressError:
        logger.warning(
            "Duplicate SQS delivery while prior execution is in progress",
            extra={
                "stage": PipelineStage.WORKER_STARTED.value,
                "scenario_id": scenario_id_for_failure,
                "event_id": event_id_for_failure,
                "message_id": record.message_id,
                "failure_reason_code": "IDEMPOTENCY_IN_PROGRESS",
            },
        )
        raise
    except Exception as exc:
        reason_code = exc.error_code if isinstance(exc, RailfrostError) else type(exc).__name__
        if reason_code == "SCENARIO_TERMINAL_FAILURE":
            logger.error(
                "Blocked execution for scenario already in terminal FAILED state",
                extra={
                    "stage": PipelineStage.SCENARIO_FAILED.value,
                    "scenario_id": scenario_id_for_failure,
                    "event_id": event_id_for_failure,
                    "message_id": record.message_id,
                    "failure_reason_code": reason_code,
                },
            )
            metrics.add_metric(
                name="TerminalFailureBlocked", unit=MetricUnit.Count, value=1
            )
            raise

        is_non_recoverable = reason_code in _NON_RECOVERABLE_ERROR_CODES
        retries_remain = receive_count < runtime.max_receive_count
        now_utc = normalize_utc_iso8601(runtime.now_fn())

        if not is_non_recoverable and retries_remain:
            logger.warning(
                "Recoverable worker failure; scheduling SQS retry",
                extra={
                    "stage": PipelineStage.RETRY_PENDING.value,
                    "scenario_id": scenario_id_for_failure,
                    "event_id": event_id_for_failure,
                    "message_id": record.message_id,
                    "receive_count": receive_count,
                    "max_receive_count": runtime.max_receive_count,
                    "failure_reason_code": reason_code,
                },
            )
            metrics.add_metric(name="WorkerRetryScheduled", unit=MetricUnit.Count, value=1)
            runtime.repo.mark_worker_retry_pending(
                scenario_id=scenario_id_for_failure,
                occurred_at=occurred_at_for_failure,
                event_id=event_id_for_failure,
                reason_code=reason_code,
                attempt=receive_count,
                max_receive_count=runtime.max_receive_count,
                now_utc=now_utc,
            )
            raise

        logger.error(
            "Terminal worker execution failure",
            extra={
                "stage": PipelineStage.SCENARIO_FAILED.value,
                "scenario_id": scenario_id_for_failure,
                "event_id": event_id_for_failure,
                "message_id": record.message_id,
                "receive_count": receive_count,
                "max_receive_count": runtime.max_receive_count,
                "failure_reason_code": reason_code,
            },
        )
        metrics.add_metric(name="WorkerExecutionFailure", unit=MetricUnit.Count, value=1)
        runtime.repo.mark_worker_failed(
            scenario_id=scenario_id_for_failure,
            occurred_at=occurred_at_for_failure,
            event_id=event_id_for_failure,
            reason_code=reason_code,
            now_utc=now_utc,
        )
        runtime.repo.release_judge_execution(
            scenario_id_for_failure, now_utc=now_utc
        )
        raise


_DEFAULT_RUNTIME: WorkerRuntime | None = None
_DEFAULT_RUNTIME_SIGNATURE: tuple[str, str, str, str, str] | None = None


def _get_default_runtime() -> WorkerRuntime:
    global _DEFAULT_RUNTIME, _DEFAULT_RUNTIME_SIGNATURE
    sig = (
        os.environ.get("AWS_REGION", "ap-south-1").strip(),
        os.environ.get("RAILFROST_TABLE_NAME", "").strip(),
        os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip(),
        os.environ.get("RAILFROST_SQS_MAX_RECEIVE_COUNT", "3").strip(),
        os.environ.get("RAILFROST_DLQ_ARN", "").strip(),
    )
    if _DEFAULT_RUNTIME is None or _DEFAULT_RUNTIME_SIGNATURE != sig:
        _DEFAULT_RUNTIME = WorkerRuntime.from_env()
        _DEFAULT_RUNTIME_SIGNATURE = sig
    return _DEFAULT_RUNTIME


def lambda_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    runtime: WorkerRuntime | None = None,
) -> dict[str, Any]:
    """AWS Lambda entrypoint for SQS-triggered RAILFROST scenario processing."""
    active_runtime = runtime or _get_default_runtime()
    if context is not None:
        active_runtime.idempotency_config.register_lambda_context(context)

    processor = BatchProcessor(
        event_type=EventType.SQS,
        raise_on_entire_batch_failure=False,
    )

    def _record_handler(record: SQSRecord) -> dict[str, Any]:
        return _process_single_sqs_record(record, runtime=active_runtime)

    try:
        return process_partial_response(
            event=event,
            record_handler=_record_handler,
            processor=processor,
            context=context,
        )
    finally:
        metrics.flush_metrics(raise_on_empty_metrics=False)


handler = lambda_handler
