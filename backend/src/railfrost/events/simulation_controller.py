"""AWS Lambda Controller executing bounded autonomous RAILFROST 3.0 cycles (<= 20 max cycles, >= 60s delay)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from typing import Any
from uuid import uuid4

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

from railfrost.ai.bedrock_director import BedrockScenarioDirector, DEFAULT_BEDROCK_MODEL_ID
from railfrost.ml.gbdt import MODEL_VERSION as DEFAULT_SAGEMAKER_MODEL_VERSION
from railfrost.domain.constants import (
    MAX_DAILY_AI_CALLS,
    MAX_DAILY_AI_CALLS_CEILING,
    MAX_DAILY_SIMULATION_CYCLES,
    MAX_DAILY_SIMULATION_CYCLES_CEILING,
    MAX_MONTHLY_AI_CALLS,
    MAX_MONTHLY_AI_CALLS_CEILING,
    MAX_MONTHLY_SIMULATION_CYCLES,
    MAX_MONTHLY_SIMULATION_CYCLES_CEILING,
    MAX_SIMULATION_CYCLES_CAP,
    MAX_SIMULATION_INTERVAL_SECONDS,
    MIN_SIMULATION_INTERVAL_SECONDS,
    SIMULATION_DATASET_VERSION,
    SimulationRunState,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    IdempotencyConflictError,
    PersistenceError,
    QuotaExceededError,
    RailfrostError,
)
from railfrost.ml.forecaster_client import SageMakerDelayClient
from railfrost.provenance.freshness import format_utc_iso8601, normalize_utc_iso8601
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.repositories.dynamo_keys import POWERTOOLS_IDEMPOTENCY_PK
from railfrost.repositories.s3_fixtures import S3FixtureRepository
from railfrost.repositories.simulation_repo import SimulationRepository
from railfrost.schemas.scenario import assert_no_forbidden_pii, validate_opaque_id
from railfrost.schemas.simulation import CycleIncidentPlan
from railfrost.simulation.corridor_sim import (
    build_playbook_id,
    compare_baseline_vs_candidate,
    evaluate_playbook_applicability,
    project_passenger_safe_cycle_view,
    run_shared_cycle_simulation,
)

logger = Logger(service="railfrost-sim-controller", utc=True)
metrics = Metrics(namespace="RAILFROST", service="railfrost-sim-controller")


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
class SimulationControllerRuntime:
    """Dependency container for the single RAILFROST 3.0 Controller Lambda."""

    table_name: str
    fixtures_bucket: str
    cycle_queue_url: str
    region_name: str
    sim_repo: SimulationRepository
    s3_repo: S3FixtureRepository
    ml_client: SageMakerDelayClient
    ai_director: BedrockScenarioDirector
    sqs_client: Any
    persistence_store: DynamoDBPersistenceLayer
    idempotency_config: IdempotencyConfig
    now_fn: Callable[[], str] = _utc_now_iso
    id_factory: Callable[[str], str] = _default_id_factory
    max_daily_sim_cycles: int = MAX_DAILY_SIMULATION_CYCLES
    max_daily_ai_calls: int = MAX_DAILY_AI_CALLS
    max_monthly_sim_cycles: int = MAX_MONTHLY_SIMULATION_CYCLES
    max_monthly_ai_calls: int = MAX_MONTHLY_AI_CALLS

    @classmethod
    def from_env(
        cls,
        *,
        dynamodb_client: Any | None = None,
        s3_client: Any | None = None,
        sqs_client: Any | None = None,
        sagemaker_client: Any | None = None,
        bedrock_client: Any | None = None,
        now_fn: Callable[[], str] = _utc_now_iso,
        id_factory: Callable[[str], str] = _default_id_factory,
    ) -> "SimulationControllerRuntime":
        region_name = os.environ.get("AWS_REGION", "ap-south-1").strip() or "ap-south-1"
        table_name = os.environ.get("RAILFROST_TABLE_NAME", "").strip()
        fixtures_bucket = os.environ.get("RAILFROST_FIXTURES_BUCKET", "").strip()
        cycle_queue_url = os.environ.get("RAILFROST_SIM_CYCLE_QUEUE_URL", "").strip()
        sm_endpoint = os.environ.get("RAILFROST_SAGEMAKER_ENDPOINT_NAME", "").strip()
        bedrock_model = (
            os.environ.get("RAILFROST_BEDROCK_MODEL_ID", DEFAULT_BEDROCK_MODEL_ID).strip()
            or DEFAULT_BEDROCK_MODEL_ID
        )

        ddb = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        s3 = s3_client or boto3.client("s3", region_name=region_name)
        sqs = sqs_client or boto3.client("sqs", region_name=region_name)

        store = DynamoDBPersistenceLayer(
            table_name=table_name,
            key_attr="PK",
            sort_key_attr="SK",
            static_pk_value=POWERTOOLS_IDEMPOTENCY_PK,
            expiry_attr="expires_at",
            in_progress_expiry_attr="in_progress_expiration",
            status_attr="idempotency_status",
            data_attr="idempotency_data",
            validation_key_attr="idempotency_validation",
            boto3_client=ddb,
        )
        idem_cfg = IdempotencyConfig(
            event_key_jmespath="cycle_event_id",
            payload_validation_jmespath="payload_fingerprint",
            raise_on_no_idempotency_key=True,
            expires_after_seconds=7 * 86400,
            use_local_cache=False,
            hash_function="sha256",
        )
        return cls(
            table_name=table_name,
            fixtures_bucket=fixtures_bucket,
            cycle_queue_url=cycle_queue_url,
            region_name=region_name,
            sim_repo=SimulationRepository(
                table_name=table_name, dynamodb_client=ddb, region_name=region_name
            ),
            s3_repo=S3FixtureRepository(
                bucket_name=fixtures_bucket, s3_client=s3, region_name=region_name
            ),
            ml_client=SageMakerDelayClient(
                endpoint_name=sm_endpoint,
                runtime_client=sagemaker_client,
                region_name=region_name,
            ),
            ai_director=BedrockScenarioDirector(
                model_id=bedrock_model,
                bedrock_client=bedrock_client,
                region_name=region_name,
            ),
            sqs_client=sqs,
            persistence_store=store,
            idempotency_config=idem_cfg,
            now_fn=now_fn,
            id_factory=id_factory,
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
        )


def parse_cycle_sqs_message(raw_body: str) -> dict[str, Any]:
    try:
        data = json.loads(raw_body)
    except (TypeError, ValueError) as exc:
        raise ContractValidationError("INVALID_CYCLE_JSON", "Cycle SQS payload must be JSON.") from exc
    if not isinstance(data, Mapping):
        raise ContractValidationError("INVALID_CYCLE_ENVELOPE", "Cycle message must be a JSON object.")
    assert_no_forbidden_pii(data, "cycle_event")

    cycle_event_id = validate_opaque_id(
        str(data.get("cycle_event_id") or data.get("eventId") or ""), "cycle_event_id"
    )
    run_id = validate_opaque_id(str(data.get("run_id") or data.get("runId") or ""), "run_id")
    raw_idx = data.get("cycle_index", data.get("cycleNumber"))
    if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 1 or raw_idx > MAX_SIMULATION_CYCLES_CAP:
        raise ContractValidationError(
            "INVALID_CYCLE_INDEX",
            f"cycle_index must be 1..{MAX_SIMULATION_CYCLES_CAP}.",
        )
    raw_state_version = data.get("state_version", data.get("stateVersion"))
    state_version: int | None = None
    if raw_state_version is not None:
        if isinstance(raw_state_version, bool) or not isinstance(raw_state_version, int) or raw_state_version < 1:
            raise ContractValidationError("INVALID_STATE_VERSION", "stateVersion must be a positive integer.")
        state_version = raw_state_version
    event_type = str(data.get("eventType") or data.get("event_type") or "SimulationCycleRequested").strip()
    schema_version = str(data.get("schemaVersion") or data.get("schema_version") or "3.1.0").strip()
    occurred_at_raw = data.get("occurredAt") or data.get("occurred_at")
    occurred_at = normalize_utc_iso8601(str(occurred_at_raw)) if occurred_at_raw else None

    normalized: dict[str, Any] = {
        "cycle_event_id": cycle_event_id,
        "run_id": run_id,
        "cycle_index": raw_idx,
        "event_type": event_type,
        "schema_version": schema_version,
    }
    if state_version is not None:
        normalized["state_version"] = state_version
    if occurred_at is not None:
        normalized["occurred_at"] = occurred_at
    fp = hashlib.sha256(canonical_json_dumps(normalized).encode("utf-8")).hexdigest()
    return {
        "cycle_event_id": cycle_event_id,
        "payload_fingerprint": fp,
        "detail": normalized,
    }


def _build_deterministic_next_cycle_dispatch(
    *,
    run_id: str,
    next_cycle_index: int,
    expected_state_version: int,
    delay_seconds: int,
    occurred_at: str,
) -> dict[str, Any]:
    digest = hashlib.sha256(
        f"{run_id}:{next_cycle_index}:{expected_state_version}".encode("utf-8")
    ).hexdigest()[:16]
    next_event_id = f"cyc_{digest}"
    return {
        "cycle_event_id": next_event_id,
        "eventId": next_event_id,
        "run_id": run_id,
        "runId": run_id,
        "cycle_index": next_cycle_index,
        "cycleNumber": next_cycle_index,
        "stateVersion": expected_state_version,
        "expected_state_version": expected_state_version,
        "delay_seconds": delay_seconds,
        "eventType": "SimulationCycleRequested",
        "schemaVersion": "3.1.0",
        "occurredAt": occurred_at,
        "dispatch_status": "PENDING",
    }


def _reconcile_pending_dispatch(
    *,
    run_id: str,
    runtime: SimulationControllerRuntime,
    now_utc: str,
) -> dict[str, Any]:
    """Reconcile any persisted PENDING outbox dispatch against authoritative run lifecycle state."""
    authoritative_meta = runtime.sim_repo.get_simulation_run_meta(run_id)
    pending = authoritative_meta.get("pending_next_dispatch")
    if not isinstance(pending, Mapping):
        return {"dispatched": False, "already_resolved": True}
    status = str(pending.get("dispatch_status") or "")
    if status in {"DISPATCHED", "CANCELLED_BY_LIFECYCLE"}:
        return {"dispatched": False, "already_resolved": True}

    auth_sv = int(authoritative_meta.get("state_version", 1))
    auth_state = str(authoritative_meta.get("state") or "")
    if auth_state != SimulationRunState.RUNNING.value or bool(authoritative_meta.get("stop_requested")):
        runtime.sim_repo.update_next_cycle_dispatch_status(
            run_id=run_id,
            expected_state_version=auth_sv,
            pending_dispatch=pending,
            dispatch_status="CANCELLED_BY_LIFECYCLE",
            now_utc=now_utc,
        )
        return {"dispatched": False, "cancelled_by_lifecycle": True}

    if not runtime.cycle_queue_url or runtime.sqs_client is None:
        return {"dispatched": False, "queue_unconfigured": True}

    delay_seconds = max(
        0,
        min(900, int(pending.get("delay_seconds", 60))),
    )
    msg_payload = {
        "cycle_event_id": str(pending["cycle_event_id"]),
        "eventId": str(pending["eventId"]),
        "run_id": str(pending["run_id"]),
        "runId": str(pending["runId"]),
        "cycle_index": int(pending["cycle_index"]),
        "cycleNumber": int(pending["cycleNumber"]),
        "stateVersion": int(pending["stateVersion"]),
        "eventType": str(pending.get("eventType", "SimulationCycleRequested")),
        "schemaVersion": str(pending.get("schemaVersion", "3.1.0")),
        "occurredAt": str(pending.get("occurredAt", now_utc)),
    }
    try:
        runtime.sqs_client.send_message(
            QueueUrl=runtime.cycle_queue_url,
            DelaySeconds=delay_seconds,
            MessageBody=json.dumps(msg_payload),
        )
    except (ClientError, BotoCoreError) as exc:
        raise PersistenceError(
            "SIMULATION_NEXT_CYCLE_ENQUEUE_FAILED",
            "Failed to enqueue durable pending next-cycle SQS message.",
        ) from exc

    runtime.sim_repo.update_next_cycle_dispatch_status(
        run_id=run_id,
        expected_state_version=auth_sv,
        pending_dispatch=pending,
        dispatch_status="DISPATCHED",
        now_utc=now_utc,
    )
    return {"dispatched": True, "cycle_event_id": msg_payload["cycle_event_id"]}


def _execute_single_cycle(
    *, envelope: Mapping[str, Any], runtime: SimulationControllerRuntime
) -> dict[str, Any]:
    detail = envelope["detail"]
    run_id = str(detail["run_id"])
    cycle_index = int(detail["cycle_index"])
    now_utc = normalize_utc_iso8601(runtime.now_fn())

    run_meta = runtime.sim_repo.get_simulation_run_meta(run_id)
    max_cycles = min(MAX_SIMULATION_CYCLES_CAP, max(1, int(run_meta.get("max_cycles", 6))))
    interval_seconds = max(
        MIN_SIMULATION_INTERVAL_SECONDS,
        min(MAX_SIMULATION_INTERVAL_SECONDS, int(run_meta.get("interval_seconds", 60))),
    )
    current_cycle = int(run_meta.get("current_cycle", 0))
    current_state_version = int(run_meta.get("state_version", 1))
    event_state_version = detail.get("state_version")
    run_state = str(run_meta.get("state") or "")
    stop_requested = bool(run_meta.get("stop_requested"))

    # 1. Already-completed duplicate -> reconcile any pending outbox dispatch, then acknowledge cleanly
    if cycle_index <= current_cycle:
        reconciled = (
            _reconcile_pending_dispatch(run_id=run_id, runtime=runtime, now_utc=now_utc)
            if cycle_index == current_cycle
            else {"dispatched": False}
        )
        logger.info(
            "Acknowledging already-completed duplicate cycle event",
            extra={
                "run_id": run_id,
                "cycle_index": cycle_index,
                "current_cycle": current_cycle,
                "reconciled_dispatch": reconciled.get("dispatched", False),
                "skip_reason": "ALREADY_COMPLETED_DUPLICATE",
            },
        )
        return {
            "run_id": run_id,
            "cycle_index": cycle_index,
            "skipped": True,
            "skip_reason": "ALREADY_COMPLETED_DUPLICATE",
            "next_cycle_enqueued": bool(reconciled.get("dispatched", False)),
        }

    # 2. Stale stateVersion -> acknowledge/discard cleanly (never regress newer state or retry forever)
    if event_state_version is not None and int(event_state_version) < current_state_version:
        logger.info(
            "Discarding stale simulation cycle event",
            extra={
                "run_id": run_id,
                "cycle_index": cycle_index,
                "current_state_version": current_state_version,
                "event_state_version": event_state_version,
                "skip_reason": "STALE_STATE_VERSION",
            },
        )
        return {"run_id": run_id, "cycle_index": cycle_index, "skipped": True, "skip_reason": "STALE_STATE_VERSION"}

    # 3. Halted, paused, terminal, or over-max-cycles -> acknowledge cleanly (never restart)
    if run_state != SimulationRunState.RUNNING.value or stop_requested or cycle_index > max_cycles:
        skip_reason = "CYCLE_EXCEEDS_MAX" if cycle_index > max_cycles else f"RUN_STATE_{run_state}"
        logger.info(
            "Discarding cycle event for halted/paused/terminal run",
            extra={
                "run_id": run_id,
                "cycle_index": cycle_index,
                "run_state": run_state,
                "stop_requested": stop_requested,
                "skip_reason": skip_reason,
            },
        )
        return {"run_id": run_id, "cycle_index": cycle_index, "skipped": True, "skip_reason": skip_reason}

    # 4. Future out-of-order cycle while run is RUNNING -> raise retryable error (do NOT silently drop!)
    if cycle_index > current_cycle + 1:
        logger.warning(
            "Future cycle arrived before predecessor; returning for SQS retry",
            extra={
                "run_id": run_id,
                "cycle_index": cycle_index,
                "expected_next_cycle": current_cycle + 1,
                "skip_reason": "OUT_OF_ORDER_FUTURE_CYCLE",
            },
        )
        raise PersistenceError(
            "OUT_OF_ORDER_FUTURE_CYCLE",
            f"Cycle {cycle_index} arrived before Cycle {current_cycle + 1} completed.",
        )

    # Atomic cumulative daily/monthly AI + cycle budget check BEFORE any Bedrock or SageMaker call
    try:
        runtime.sim_repo.reserve_cycle_and_ai_quota(
            now_utc=now_utc,
            max_daily_cycles=runtime.max_daily_sim_cycles,
            max_daily_ai_calls=runtime.max_daily_ai_calls,
            max_monthly_cycles=runtime.max_monthly_sim_cycles,
            max_monthly_ai_calls=runtime.max_monthly_ai_calls,
        )
    except QuotaExceededError as exc:
        runtime.sim_repo.halt_simulation_on_quota(
            run_id=run_id,
            started_at=str(run_meta["started_at"]),
            reason_code=exc.error_code,
            now_utc=now_utc,
        )
        metrics.add_metric(name="SimulationAiQuotaReached", unit=MetricUnit.Count, value=1)
        logger.warning(
            "Cumulative daily/monthly AI budget reached; halted simulation before ML/AI execution",
            extra={
                "run_id": run_id,
                "cycle_index": cycle_index,
                "halt_reason_code": exc.error_code,
            },
        )
        return {
            "run_id": run_id,
            "cycle_index": cycle_index,
            "halted_by_quota": True,
            "reason_code": exc.error_code,
        }

    dataset_bundle = runtime.s3_repo.load_dataset_bundle(SIMULATION_DATASET_VERSION)
    templates_catalog = list((dataset_bundle.incident_templates or {}).get("templates", []))

    raw_plan = run_meta.get("pending_next_plan")
    if isinstance(raw_plan, Mapping) and raw_plan.get("template_id"):
        plan = CycleIncidentPlan.from_template_dict(
            raw_plan,
            director_source=str(raw_plan.get("director_source") or "AI_DIRECTOR"),
        )
    else:
        plan = CycleIncidentPlan.from_template_dict(templates_catalog[0], director_source="FALLBACK_SEED")

    # 1. Run ALL 5 coupled pure deterministic engines (Baseline) across 5 trains, 2 platforms & 500 cohorts
    baseline = run_shared_cycle_simulation(
        run_id=run_id,
        cycle_index=cycle_index,
        dataset_bundle=dataset_bundle,
        plan=plan,
        occurred_at_utc=now_utc,
        adjustment=None,
        mode_label="BASELINE",
    )

    # 2. Run ONE batched SageMaker Serverless prediction for all 5 trains & score error against FOGCAST
    sim_delays = {
        t["service_id"]: float(t["predicted_hub_delay_minutes"]) for t in baseline["trains"]
    }
    sagemaker_forecast = runtime.ml_client.predict_batch(
        train_features=baseline["train_feature_batch"],
        simulated_delays_by_service=sim_delays,
        predicted_at_utc=now_utc,
    )

    # 3. Query Intelligence Memory, check conditional applicability (never blindly replay), & evaluate candidate pass
    validated_playbooks = runtime.sim_repo.list_validated_playbooks(limit=25)
    memory_match = evaluate_playbook_applicability(
        current_plan=plan,
        memory_records=validated_playbooks,
    )
    selected_candidate_adj = memory_match["selected_adjustment"] or plan.candidate_adjustment
    candidate_outcome = run_shared_cycle_simulation(
        run_id=run_id,
        cycle_index=cycle_index,
        dataset_bundle=dataset_bundle,
        plan=plan,
        occurred_at_utc=now_utc,
        adjustment=selected_candidate_adj,
        mode_label="CANDIDATE",
    )
    comparison = compare_baseline_vs_candidate(baseline, candidate_outcome)
    comparison["recalled_playbook_evaluations"] = memory_match["evaluations"]
    comparison["recalled_playbook_id"] = memory_match["selected_playbook_id"]

    covered_ids = list(run_meta.get("covered_template_ids") or [])
    if plan.template_id not in covered_ids:
        covered_ids.append(plan.template_id)

    # 4. Run ONE bounded Bedrock Open-Ended Scenario Director + AI Analyst call
    bedrock_analysis = runtime.ai_director.analyze_and_plan_next_cycle(
        run_id=run_id,
        cycle_index=cycle_index,
        max_cycles=max_cycles,
        current_plan=plan,
        baseline_outcome=baseline,
        sagemaker_forecast=sagemaker_forecast,
        comparison=comparison,
        templates_catalog=templates_catalog,
        covered_template_ids=covered_ids,
        validated_playbooks=validated_playbooks,
    )
    bedrock_analysis["recalled_playbook_evaluations"] = memory_match["evaluations"]

    # Re-check stop/pause/version flags immediately before final atomic commit & outbox persistence
    latest_meta = runtime.sim_repo.get_simulation_run_meta(run_id)
    latest_state = str(latest_meta.get("state") or "")
    latest_sv = int(latest_meta.get("state_version", current_state_version))
    latest_stop_flag = bool(latest_meta.get("stop_requested"))
    stop_now = latest_stop_flag or latest_state == SimulationRunState.ABORTED.value
    paused_now = (not stop_now) and latest_state == SimulationRunState.PAUSED.value
    finished_run = stop_now or (not paused_now and cycle_index >= max_cycles)
    final_state = (
        SimulationRunState.ABORTED
        if stop_now
        else (
            SimulationRunState.PAUSED
            if paused_now
            else (SimulationRunState.COMPLETED if finished_run else SimulationRunState.RUNNING)
        )
    )
    expected_lifecycle_state = (
        SimulationRunState(latest_state)
        if latest_state in {s.value for s in SimulationRunState}
        else SimulationRunState.RUNNING
    )
    pending_dispatch = (
        None
        if (finished_run or paused_now)
        else _build_deterministic_next_cycle_dispatch(
            run_id=run_id,
            next_cycle_index=cycle_index + 1,
            expected_state_version=latest_sv + 1,
            delay_seconds=interval_seconds,
            occurred_at=now_utc,
        )
    )

    # Persist BOTH VALIDATED and REJECTED_NO_GAIN intelligence memory entries cleanly
    pb_id = build_playbook_id(
        plan.incident_fingerprint, selected_candidate_adj.adjustment_version
    )
    validation_status = (
        "VALIDATED" if comparison.get("improvement_validated") else "REJECTED_NO_GAIN"
    )
    playbook_entry: dict[str, Any] = {
        "playbook_id": pb_id,
        "template_id": plan.template_id,
        "incident_fingerprint": plan.incident_fingerprint,
        "incident_type": plan.scenario_category,
        "affected_services": [d.affected_service_id for d in plan.disruptions],
        "affected_station": "DEMO-STN-03",
        "validation_status": validation_status,
        "applicable_conditions": {
            "affected_services": [d.affected_service_id for d in plan.disruptions],
            "severity": plan.severity.value,
            "stale_telemetry": plan.stale_telemetry,
            "lift_pf2_status": plan.lift_pf2_status.value,
            "conflicting_source": plan.conflicting_source,
        },
        "adjustment": selected_candidate_adj.to_dict(),
        "baseline_metrics": comparison["baseline_metrics"],
        "candidate_metrics": comparison["candidate_metrics"],
        "deltas": comparison["deltas"],
        "recalled_playbook_id": memory_match["selected_playbook_id"],
        "model_version": str(sagemaker_forecast.get("model_version") or DEFAULT_SAGEMAKER_MODEL_VERSION),
        "ruleset_version": "2.0.0",
        "validated_at": now_utc,
        "source_run_id": run_id,
        "source_cycle_index": cycle_index,
    }

    pax_view = project_passenger_safe_cycle_view(
        run_id=run_id,
        cycle_index=cycle_index,
        occurred_at=now_utc,
        plan=plan,
        baseline=baseline,
    )

    # 5. Atomically persist cycle bundle + outbox dispatch with strict version & lifecycle conditions
    try:
        runtime.sim_repo.atomic_persist_cycle_results(
            run_id=run_id,
            cycle_index=cycle_index,
            started_at=str(run_meta["started_at"]),
            occurred_at=now_utc,
            plan=plan.to_dict(),
            baseline=baseline,
            sagemaker_forecast=sagemaker_forecast,
            candidate_comparison=comparison,
            bedrock_analysis=bedrock_analysis,
            passenger_projection=pax_view,
            covered_template_ids=covered_ids,
            finished_run=finished_run,
            final_state=final_state,
            playbook_entry=playbook_entry,
            expected_state_version=latest_sv,
            expected_lifecycle_state=expected_lifecycle_state,
            expected_stop_requested=latest_stop_flag,
            pending_next_dispatch=pending_dispatch,
        )
    except IdempotencyConflictError:
        # Concurrent lifecycle change (Pause/Stop) occurred between latest_meta read and commit:
        # Reread authoritative state and reconcile WITHOUT rerunning SageMaker or Bedrock.
        auth_meta = runtime.sim_repo.get_simulation_run_meta(run_id)
        if int(auth_meta.get("current_cycle", 0)) >= cycle_index:
            reconciled = _reconcile_pending_dispatch(run_id=run_id, runtime=runtime, now_utc=now_utc)
            return {
                "run_id": run_id,
                "cycle_index": cycle_index,
                "final_run_state": str(auth_meta.get("state")),
                "next_cycle_enqueued": bool(reconciled.get("dispatched", False)),
                "reconciled": True,
            }
        auth_state_str = str(auth_meta.get("state") or "")
        auth_stop = bool(auth_meta.get("stop_requested")) or auth_state_str == SimulationRunState.ABORTED.value
        auth_paused = (not auth_stop) and auth_state_str == SimulationRunState.PAUSED.value
        if not (auth_stop or auth_paused):
            raise
        final_state = SimulationRunState.ABORTED if auth_stop else SimulationRunState.PAUSED
        finished_run = auth_stop
        runtime.sim_repo.atomic_persist_cycle_results(
            run_id=run_id,
            cycle_index=cycle_index,
            started_at=str(auth_meta["started_at"]),
            occurred_at=now_utc,
            plan=plan.to_dict(),
            baseline=baseline,
            sagemaker_forecast=sagemaker_forecast,
            candidate_comparison=comparison,
            bedrock_analysis=bedrock_analysis,
            passenger_projection=pax_view,
            covered_template_ids=covered_ids,
            finished_run=finished_run,
            final_state=final_state,
            playbook_entry=playbook_entry,
            expected_state_version=int(auth_meta.get("state_version", latest_sv)),
            expected_lifecycle_state=SimulationRunState(auth_state_str),
            expected_stop_requested=bool(auth_meta.get("stop_requested")),
            pending_next_dispatch=None,
        )

    # 6. Dispatch durable outbox event (ONLY when persisted and still RUNNING)
    reconciled = _reconcile_pending_dispatch(run_id=run_id, runtime=runtime, now_utc=now_utc)
    next_cycle_enqueued = bool(reconciled.get("dispatched", False))

    metrics.add_metric(name="SimulationCycleCompleted", unit=MetricUnit.Count, value=1)
    logger.info(
        "Completed bounded RAILFROST 3.0 simulation cycle",
        extra={
            "run_id": run_id,
            "cycle_index": cycle_index,
            "template_id": plan.template_id,
            "sagemaker_status": sagemaker_forecast.get("status"),
            "bedrock_source": bedrock_analysis.get("director_source"),
            "next_cycle_enqueued": next_cycle_enqueued,
            "final_run_state": final_state.value,
        },
    )
    return {
        "run_id": run_id,
        "cycle_index": cycle_index,
        "final_run_state": final_state.value,
        "next_cycle_enqueued": next_cycle_enqueued,
    }


def _process_record(record: SQSRecord, *, runtime: SimulationControllerRuntime) -> dict[str, Any]:
    envelope = parse_cycle_sqs_message(record.body)

    @idempotent_function(
        data_keyword_argument="cycle_envelope",
        persistence_store=runtime.persistence_store,
        config=runtime.idempotency_config,
        key_prefix="CycleRequested",
    )
    def _run_idempotent(*, cycle_envelope: Mapping[str, Any]) -> dict[str, Any]:
        return _execute_single_cycle(envelope=cycle_envelope, runtime=runtime)

    try:
        result = _run_idempotent(cycle_envelope=envelope)
    except (IdempotencyValidationError, IdempotencyAlreadyInProgressError):
        raise

    # If a replayed/cached cycle still has a PENDING outbox dispatch on DynamoDB, reconcile it now.
    if isinstance(result, Mapping) and result.get("final_run_state") == SimulationRunState.RUNNING.value:
        run_id = str(envelope["detail"]["run_id"])
        now_utc = normalize_utc_iso8601(runtime.now_fn())
        _reconcile_pending_dispatch(run_id=run_id, runtime=runtime, now_utc=now_utc)
    return result


_DEFAULT_RUNTIME: SimulationControllerRuntime | None = None


def _get_runtime() -> SimulationControllerRuntime:
    global _DEFAULT_RUNTIME
    if _DEFAULT_RUNTIME is None:
        _DEFAULT_RUNTIME = SimulationControllerRuntime.from_env()
    return _DEFAULT_RUNTIME


def lambda_handler(
    event: dict[str, Any],
    context: LambdaContext | None = None,
    *,
    runtime: SimulationControllerRuntime | None = None,
) -> dict[str, Any]:
    active = runtime or _get_runtime()
    if context is not None:
        active.idempotency_config.register_lambda_context(context)

    processor = BatchProcessor(event_type=EventType.SQS, raise_on_entire_batch_failure=False)

    def _record_fn(record: SQSRecord) -> dict[str, Any]:
        return _process_record(record, runtime=active)

    try:
        return process_partial_response(
            event=event,
            record_handler=_record_fn,
            processor=processor,
            context=context,
        )
    finally:
        metrics.flush_metrics(raise_on_empty_metrics=False)


handler = lambda_handler
