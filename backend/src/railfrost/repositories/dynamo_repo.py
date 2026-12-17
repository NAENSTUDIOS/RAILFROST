"""DynamoDB single-table repository adapter using Boto3 low-level client."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import json
import math
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import (
    DYNAMODB_MAX_SAFE_ITEM_BYTES,
    DYNAMODB_TTL_DAYS,
    EngineName,
    PipelineStage,
    ScenarioLifecycleState,
)
from railfrost.domain.exceptions import (
    IdempotencyConflictError,
    PersistenceError,
    ResourceNotFoundError,
)
from railfrost.provenance.freshness import normalize_utc_iso8601, parse_utc_iso8601
from railfrost.repositories.dynamo_keys import (
    DLQ_INDEX_PK,
    SCENARIO_INDEX_PK,
    api_idempotency_key,
    compute_ttl_epoch,
    dlq_index_key,
    engine_result_key,
    scenario_index_key,
    scenario_meta_key,
    scenario_summary_key,
)
from railfrost.schemas.results import ScenarioBundleResult
from railfrost.schemas.scenario import ScenarioContext


def _to_dynamo_python(value: Any) -> Any:
    """Convert Python floats recursively to Decimal for Boto3 TypeSerializer."""
    if isinstance(value, bool) or value is None or isinstance(value, (str, int, Decimal)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PersistenceError(
                "NON_FINITE_DYNAMO_VALUE",
                "Cannot persist NaN or Infinity into DynamoDB.",
            )
        return Decimal(str(value))
    if isinstance(value, Mapping):
        return {str(k): _to_dynamo_python(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_dynamo_python(item) for item in value]
    raise PersistenceError(
        "UNSUPPORTED_DYNAMO_TYPE",
        f"Unsupported attribute type '{type(value).__name__}' for DynamoDB.",
    )


def _from_dynamo_python(value: Any) -> Any:
    """Convert DynamoDB Decimal values recursively back to int/float JSON-native types."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, Mapping):
        return {str(k): _from_dynamo_python(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamo_python(item) for item in value]
    return value


class DynamoDBScenarioRepository:
    """Single-table DynamoDB repository enforcing conditional writes, TTL, and size limits."""

    def __init__(
        self,
        *,
        table_name: str,
        dynamodb_client: Any | None = None,
        region_name: str = "ap-south-1",
    ) -> None:
        if not isinstance(table_name, str) or not table_name.strip():
            raise PersistenceError(
                "DYNAMODB_TABLE_UNCONFIGURED",
                "DynamoDB table name is not configured.",
            )
        self.table_name = table_name.strip()
        self.client = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        self._serializer = TypeSerializer()
        self._deserializer = TypeDeserializer()

    def _serialize_item(self, item: dict[str, Any]) -> dict[str, Any]:
        encoded_json = json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded_json) > DYNAMODB_MAX_SAFE_ITEM_BYTES:
            raise PersistenceError(
                "DYNAMODB_ITEM_SIZE_EXCEEDED",
                f"Serialized item ({len(encoded_json)} bytes) exceeds safe DynamoDB limit ({DYNAMODB_MAX_SAFE_ITEM_BYTES}).",
            )
        converted = _to_dynamo_python(item)
        return {k: self._serializer.serialize(v) for k, v in converted.items()}

    def _serialize_key(self, key: dict[str, str]) -> dict[str, Any]:
        return {k: self._serializer.serialize(v) for k, v in key.items()}

    def _deserialize_item(self, raw_item: dict[str, Any]) -> dict[str, Any]:
        plain = {k: self._deserializer.deserialize(v) for k, v in raw_item.items()}
        return _from_dynamo_python(plain)

    def reserve_api_idempotency(
        self,
        client_key: str,
        *,
        scenario_id: str,
        event_id: str,
        input_hash: str,
        now_utc: str,
    ) -> dict[str, Any] | None:
        """Reserve an optional HTTP Idempotency-Key conditionally; return prior summary if replayed."""
        clean_now = normalize_utc_iso8601(now_utc)
        now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        key = api_idempotency_key(client_key)
        item = {
            **key,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "input_hash": input_hash,
            "created_at": clean_now,
            "expires_at": ttl_epoch,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(item),
                ConditionExpression="attribute_not_exists(PK) OR expires_at < :now",
                ExpressionAttributeValues={":now": {"N": str(now_epoch)}},
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
            return None
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                old_raw = exc.response.get("Item")
                if old_raw is None:
                    get_resp = self.client.get_item(
                        TableName=self.table_name,
                        Key=self._serialize_key(key),
                        ConsistentRead=True,
                    )
                    old_raw = get_resp.get("Item")
                if old_raw is None:
                    raise PersistenceError(
                        "IDEMPOTENCY_STATE_ERROR",
                        "Failed to resolve existing API idempotency record.",
                    ) from exc
                existing = self._deserialize_item(old_raw)
                if existing.get("input_hash") != input_hash:
                    raise IdempotencyConflictError(
                        "IDEMPOTENCY_KEY_CONFLICT",
                        "Idempotency-Key was previously used with different scenario inputs.",
                    ) from exc
                return existing
            raise PersistenceError(
                "DYNAMODB_WRITE_ERROR",
                "Failed to record API idempotency reservation.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB connection error during idempotency check.",
            ) from exc

    def create_initial_scenario(
        self,
        *,
        context: ScenarioContext,
        event_id: str,
        origin_node_id: str,
        destination_node_id: str,
        now_utc: str,
    ) -> None:
        """Persist initial ACCEPTED META item and chronological operator index item."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        meta_item = {
            **scenario_meta_key(context.scenario_id),
            "entity_type": "SCENARIO_META",
            "scenario_id": context.scenario_id,
            "event_id": event_id,
            "corridor_id": context.corridor_id,
            "occurred_at": context.occurred_at,
            "state": ScenarioLifecycleState.ACCEPTED.value,
            "data_mode": context.data_mode.value,
            "dataset_version": context.dataset_version,
            "engine_bundle_version": context.engine_bundle_version,
            "input_hash": context.input_hash,
            "freshness_status": context.overall_freshness_status.value,
            "limitations": [
                "Scenario accepted for asynchronous processing; results not yet computed."
            ],
            "route_query": {
                "origin_node_id": origin_node_id,
                "destination_node_id": destination_node_id,
            },
            "scenario_context": context.to_dict(),
            "pipeline_telemetry": [
                {
                    "stage": PipelineStage.COMMAND_ACCEPTED.value,
                    "timestamp": clean_now,
                    "status": "SUCCEEDED",
                }
            ],
            "operator_acknowledgements": [],
            "created_at": clean_now,
            "updated_at": clean_now,
            "expires_at": ttl_epoch,
        }
        index_item = {
            **scenario_index_key(context.occurred_at, context.scenario_id),
            "entity_type": "SCENARIO_INDEX",
            "scenario_id": context.scenario_id,
            "event_id": event_id,
            "corridor_id": context.corridor_id,
            "occurred_at": context.occurred_at,
            "state": ScenarioLifecycleState.ACCEPTED.value,
            "freshness_status": context.overall_freshness_status.value,
            "input_hash": context.input_hash,
            "dataset_version": context.dataset_version,
            "engine_bundle_version": context.engine_bundle_version,
            "updated_at": clean_now,
            "expires_at": ttl_epoch,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(meta_item),
                ConditionExpression="attribute_not_exists(PK)",
            )
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(index_item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_CREATE_FAILED",
                "Failed to persist initial scenario metadata.",
            ) from exc

    def update_command_publish_status(
        self,
        *,
        scenario_id: str,
        occurred_at: str,
        published: bool,
        event_id: str,
        now_utc: str,
        eventbridge_event_id: str | None = None,
        failure_reason_code: str | None = None,
    ) -> None:
        """Record real EventBridge PutEvents acceptance or failure on META and index items."""
        clean_now = normalize_utc_iso8601(now_utc)
        key = scenario_meta_key(scenario_id)
        idx_key = scenario_index_key(occurred_at, scenario_id)

        if published:
            stage_entry = {
                "stage": PipelineStage.EVENTBRIDGE_PUBLISH_ACCEPTED.value,
                "timestamp": clean_now,
                "status": "SUCCEEDED",
                "event_id": event_id,
                "eventbridge_event_id": eventbridge_event_id or "",
            }
            new_state = ScenarioLifecycleState.ACCEPTED.value
            update_expr = (
                "SET #updated_at = :now, #eb_id = :eb_id, "
                "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stage)"
            )
            expr_names = {"#updated_at": "updated_at", "#eb_id": "eventbridge_event_id"}
            expr_values = _to_dynamo_python(
                {
                    ":now": clean_now,
                    ":eb_id": eventbridge_event_id or "",
                    ":empty": [],
                    ":stage": [stage_entry],
                }
            )
        else:
            reason = failure_reason_code or "EVENTBRIDGE_PUBLISH_FAILED"
            new_state = ScenarioLifecycleState.FAILED.value
            stages = [
                {
                    "stage": PipelineStage.EVENTBRIDGE_PUBLISH_FAILED.value,
                    "timestamp": clean_now,
                    "status": "FAILED",
                    "event_id": event_id,
                    "failure_reason_code": reason,
                },
                {
                    "stage": PipelineStage.SCENARIO_FAILED.value,
                    "timestamp": clean_now,
                    "status": "FAILED",
                    "failure_reason_code": reason,
                },
            ]
            update_expr = (
                "SET #state = :state, #updated_at = :now, failure_reason_code = :reason, "
                "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stage)"
            )
            expr_names = {"#state": "state", "#updated_at": "updated_at"}
            expr_values = _to_dynamo_python(
                {
                    ":state": new_state,
                    ":now": clean_now,
                    ":reason": reason,
                    ":empty": [],
                    ":stage": stages,
                }
            )

        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConditionExpression="attribute_exists(PK)",
                UpdateExpression=update_expr,
                ExpressionAttributeNames=expr_names,
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v) for k, v in expr_values.items()
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(idx_key),
                UpdateExpression="SET #state = :state, updated_at = :now",
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":state": self._serializer.serialize(new_state),
                    ":now": self._serializer.serialize(clean_now),
                },
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_UPDATE_FAILED",
                "Failed to update scenario EventBridge publish state.",
            ) from exc

    def get_scenario_record(self, scenario_id: str) -> dict[str, Any]:
        """Retrieve META record for scenario_id via GetItem (zero Scan)."""
        key = scenario_meta_key(scenario_id)
        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_READ_FAILED",
                "Failed to retrieve scenario metadata.",
            ) from exc

        raw_item = resp.get("Item")
        if raw_item is None:
            raise ResourceNotFoundError(
                "SCENARIO_NOT_FOUND",
                f"Scenario '{scenario_id}' does not exist.",
            )
        return self._deserialize_item(raw_item)

    def get_scenario_bundle(self, scenario_id: str) -> dict[str, Any]:
        """Retrieve META, SUMMARY, and ENGINE#* items for a scenario in one Query (zero Scan)."""
        meta_pk = scenario_meta_key(scenario_id)["PK"]
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": meta_pk}},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED",
                "Failed to retrieve scenario items.",
            ) from exc

        raw_items = resp.get("Items", [])
        if not raw_items:
            raise ResourceNotFoundError(
                "SCENARIO_NOT_FOUND",
                f"Scenario '{scenario_id}' does not exist.",
            )

        items = [self._deserialize_item(item) for item in raw_items]
        by_sk = {item["SK"]: item for item in items if "SK" in item}
        meta = by_sk.get("META")
        if meta is None:
            raise ResourceNotFoundError(
                "SCENARIO_NOT_FOUND",
                f"Scenario '{scenario_id}' metadata record is missing.",
            )

        return {
            "meta": meta,
            "summary": by_sk.get("RESULT#SUMMARY"),
            "engines": {
                "fogcast": by_sk.get("ENGINE#FOGCAST"),
                "fogbridge": by_sk.get("ENGINE#FOGBRIDGE"),
                "platformflow": by_sk.get("ENGINE#PLATFORMFLOW"),
                "journeyguard": by_sk.get("ENGINE#JOURNEYGUARD"),
                "alert_gate": by_sk.get("ENGINE#ALERT_GATE"),
            },
        }

    def mark_worker_started(
        self,
        *,
        scenario_id: str,
        occurred_at: str,
        event_id: str,
        now_utc: str,
    ) -> None:
        """Conditionally transition META to PROCESSING and append SQS/worker telemetry stages."""
        clean_now = normalize_utc_iso8601(now_utc)
        stages = [
            {
                "stage": PipelineStage.SQS_MESSAGE_RECEIVED.value,
                "timestamp": clean_now,
                "status": "SUCCEEDED",
                "event_id": event_id,
            },
            {
                "stage": PipelineStage.WORKER_STARTED.value,
                "timestamp": clean_now,
                "status": "SUCCEEDED",
                "event_id": event_id,
            },
        ]
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND #state <> :complete AND #state <> :failed",
                UpdateExpression=(
                    "SET #state = :processing, #updated_at = :now, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":processing": ScenarioLifecycleState.PROCESSING.value,
                            ":now": clean_now,
                            ":empty": [],
                            ":stages": stages,
                        }
                    ).items()
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                UpdateExpression="SET #state = :processing, updated_at = :now",
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":processing": self._serializer.serialize(
                        ScenarioLifecycleState.PROCESSING.value
                    ),
                    ":now": self._serializer.serialize(clean_now),
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                # Could be missing scenario, already COMPLETE, or terminal FAILED; disambiguate.
                existing = self.get_scenario_record(scenario_id)
                current_state = existing.get("state")
                if current_state == ScenarioLifecycleState.COMPLETE.value:
                    return
                if current_state == ScenarioLifecycleState.FAILED.value:
                    raise PersistenceError(
                        "SCENARIO_TERMINAL_FAILURE",
                        "Scenario is in terminal FAILED state; explicit operator recovery is required.",
                    ) from exc
                raise PersistenceError(
                    "SCENARIO_STATE_CONFLICT",
                    "Failed conditional transition to PROCESSING.",
                ) from exc
            raise PersistenceError(
                "DYNAMODB_UPDATE_FAILED",
                "Failed to transition scenario to PROCESSING.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB error transitioning scenario to PROCESSING.",
            ) from exc

    def persist_execution_results(
        self,
        *,
        scenario_id: str,
        occurred_at: str,
        event_id: str,
        bundle: ScenarioBundleResult,
        now_utc: str,
        duration_ms: int,
    ) -> None:
        """Persist 5 ENGINE#* items, RESULT#SUMMARY, and mark META COMPLETE."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        engine_items = (
            (EngineName.FOGCAST, bundle.fogcast),
            (EngineName.FOGBRIDGE, bundle.fogbridge),
            (EngineName.PLATFORMFLOW, bundle.platformflow),
            (EngineName.JOURNEYGUARD, bundle.journeyguard),
            (EngineName.ALERT_GATE, bundle.alert_gate),
        )
        try:
            for engine_name, engine_res in engine_items:
                item = {
                    **engine_result_key(scenario_id, engine_name),
                    "entity_type": "ENGINE_RESULT",
                    "scenario_id": scenario_id,
                    "expires_at": ttl_epoch,
                    **engine_res.to_dict(),
                }
                self.client.put_item(
                    TableName=self.table_name,
                    Item=self._serialize_item(item),
                    ConditionExpression="attribute_not_exists(PK) OR input_hash = :ihash",
                    ExpressionAttributeValues={
                        ":ihash": self._serializer.serialize(bundle.provenance.input_hash)
                    },
                )

            prov_dict = bundle.provenance.to_dict()
            summary_item = {
                **scenario_summary_key(scenario_id),
                "entity_type": "RESULT_SUMMARY",
                "scenario_id": scenario_id,
                "event_id": event_id,
                "state": ScenarioLifecycleState.COMPLETE.value,
                "alert_gate_decision": bundle.alert_gate.result.get("decision"),
                "notification_eligible": bundle.alert_gate.result.get(
                    "notification_eligible"
                ),
                "dispatch_status": bundle.alert_gate.result.get("dispatch_status"),
                "fogbridge_risk_band": bundle.fogbridge.result.get("risk_band"),
                "journeyguard_route_status": bundle.journeyguard.result.get("route_status"),
                "duration_ms": duration_ms,
                "expires_at": ttl_epoch,
                **prov_dict,
                "provenance": prov_dict,
            }
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(summary_item),
                ConditionExpression="attribute_not_exists(PK) OR input_hash = :ihash",
                ExpressionAttributeValues={
                    ":ihash": self._serializer.serialize(bundle.provenance.input_hash)
                },
            )

            completion_stages = [
                {
                    "stage": PipelineStage.ENGINE_EXECUTION_COMPLETED.value,
                    "timestamp": clean_now,
                    "status": "SUCCEEDED",
                    "event_id": event_id,
                    "duration_ms": duration_ms,
                },
                {
                    "stage": PipelineStage.RESULTS_PERSISTED.value,
                    "timestamp": clean_now,
                    "status": "SUCCEEDED",
                    "event_id": event_id,
                },
                {
                    "stage": PipelineStage.SCENARIO_COMPLETED.value,
                    "timestamp": clean_now,
                    "status": "SUCCEEDED",
                    "event_id": event_id,
                    "alert_gate_decision": bundle.alert_gate.result.get("decision"),
                },
            ]
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND input_hash = :ihash AND #state <> :failed",
                UpdateExpression=(
                    "SET #state = :complete, #updated_at = :now, "
                    "freshness_status = :freshness, "
                    "alert_gate_decision = :ag_decision, "
                    "execution_duration_ms = :dur, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":now": clean_now,
                            ":ihash": bundle.provenance.input_hash,
                            ":freshness": bundle.provenance.freshness_status.value,
                            ":ag_decision": bundle.alert_gate.result.get("decision"),
                            ":dur": duration_ms,
                            ":empty": [],
                            ":stages": completion_stages,
                        }
                    ).items()
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                UpdateExpression=(
                    "SET #state = :complete, updated_at = :now, "
                    "freshness_status = :freshness, alert_gate_decision = :ag_decision"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":now": clean_now,
                            ":freshness": bundle.provenance.freshness_status.value,
                            ":ag_decision": bundle.alert_gate.result.get("decision"),
                        }
                    ).items()
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise PersistenceError(
                    "SCENARIO_TERMINAL_FAILURE",
                    "Terminal scenario state prevented transition to COMPLETE.",
                ) from exc
            raise PersistenceError(
                "DYNAMODB_PERSIST_RESULTS_FAILED",
                "Failed to persist engine outputs or mark scenario COMPLETE.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_PERSIST_RESULTS_FAILED",
                "Failed to persist engine outputs or mark scenario COMPLETE.",
            ) from exc

    def mark_worker_retry_pending(
        self,
        *,
        scenario_id: str,
        occurred_at: str | None,
        event_id: str,
        reason_code: str,
        attempt: int,
        max_receive_count: int,
        now_utc: str,
    ) -> None:
        """Transition META & index to nonterminal RETRY_PENDING without clobbering terminal states."""
        clean_now = normalize_utc_iso8601(now_utc)
        retry_stage = {
            "stage": PipelineStage.RETRY_PENDING.value,
            "timestamp": clean_now,
            "status": "RETRY_SCHEDULED",
            "event_id": event_id,
            "reason_code": reason_code,
            "attempt": attempt,
            "max_receive_count": max_receive_count,
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND #state <> :complete AND #state <> :failed",
                UpdateExpression=(
                    "SET #state = :retry_pending, #updated_at = :now, last_error_code = :reason, "
                    "retry_count = :attempt, max_receive_count = :max_rcv, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":retry_pending": ScenarioLifecycleState.RETRY_PENDING.value,
                            ":now": clean_now,
                            ":reason": reason_code,
                            ":attempt": attempt,
                            ":max_rcv": max_receive_count,
                            ":empty": [],
                            ":stages": [retry_stage],
                        }
                    ).items()
                },
            )
            if occurred_at:
                self.client.update_item(
                    TableName=self.table_name,
                    Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                    ConditionExpression="attribute_exists(PK) AND #state <> :complete AND #state <> :failed",
                    UpdateExpression=(
                        "SET #state = :retry_pending, updated_at = :now, "
                        "last_error_code = :reason, retry_count = :attempt"
                    ),
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues={
                        k: self._serializer.serialize(v)
                        for k, v in _to_dynamo_python(
                            {
                                ":complete": ScenarioLifecycleState.COMPLETE.value,
                                ":failed": ScenarioLifecycleState.FAILED.value,
                                ":retry_pending": ScenarioLifecycleState.RETRY_PENDING.value,
                                ":now": clean_now,
                                ":reason": reason_code,
                                ":attempt": attempt,
                            }
                        ).items()
                    },
                )
        except (ClientError, BotoCoreError):
            return

    def mark_worker_dlq_exhausted(
        self,
        *,
        scenario_id: str | None,
        occurred_at: str | None,
        event_id: str,
        message_id: str,
        receive_count: int,
        reason_code: str,
        now_utc: str,
    ) -> None:
        """Archive dead-letter exhaustion for operator visibility and finalize terminal FAILED state."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        record_suffix = scenario_id if scenario_id else f"RAW#{message_id}"
        dlq_item = {
            **dlq_index_key(clean_now, record_suffix),
            "entity_type": "DLQ_ARCHIVE",
            "scenario_id": scenario_id or "UNKNOWN",
            "event_id": event_id or "UNKNOWN",
            "message_id": message_id,
            "receive_count": receive_count,
            "reason_code": reason_code,
            "archived_at": clean_now,
            "expires_at": ttl_epoch,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(dlq_item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_DLQ_ARCHIVE_FAILED",
                "Failed to persist DLQ exhaustion archive entry.",
            ) from exc

        if not scenario_id:
            return

        dlq_stages = [
            {
                "stage": PipelineStage.SQS_DLQ_ARCHIVED.value,
                "timestamp": clean_now,
                "status": "FAILED",
                "event_id": event_id,
                "message_id": message_id,
                "receive_count": receive_count,
                "failure_reason_code": reason_code,
            },
            {
                "stage": PipelineStage.SCENARIO_FAILED.value,
                "timestamp": clean_now,
                "status": "FAILED",
                "event_id": event_id,
                "failure_reason_code": reason_code,
            },
        ]
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND #state <> :complete",
                UpdateExpression=(
                    "SET #state = :failed, #updated_at = :now, failure_reason_code = :reason, "
                    "dlq_archived = :dlq_true, dlq_archived_at = :now, dlq_message_id = :msg_id, "
                    "retry_count = :rcv, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":now": clean_now,
                            ":reason": reason_code,
                            ":dlq_true": True,
                            ":msg_id": message_id,
                            ":rcv": receive_count,
                            ":empty": [],
                            ":stages": dlq_stages,
                        }
                    ).items()
                },
            )
            if occurred_at:
                self.client.update_item(
                    TableName=self.table_name,
                    Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                    ConditionExpression="attribute_exists(PK) AND #state <> :complete",
                    UpdateExpression=(
                        "SET #state = :failed, updated_at = :now, failure_reason_code = :reason, "
                        "dlq_archived = :dlq_true, retry_count = :rcv"
                    ),
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues={
                        k: self._serializer.serialize(v)
                        for k, v in _to_dynamo_python(
                            {
                                ":complete": ScenarioLifecycleState.COMPLETE.value,
                                ":failed": ScenarioLifecycleState.FAILED.value,
                                ":now": clean_now,
                                ":reason": reason_code,
                                ":dlq_true": True,
                                ":rcv": receive_count,
                            }
                        ).items()
                    },
                )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return
            raise PersistenceError(
                "DYNAMODB_DLQ_STATE_FAILED",
                "Failed to update terminal FAILED state during DLQ exhaustion handling.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB transport error updating DLQ exhaustion state.",
            ) from exc

    def list_dlq_archived_events(self, *, limit: int = 25) -> list[dict[str, Any]]:
        """Query archived DLQ exhaustion records chronologically (zero Scan)."""
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": DLQ_INDEX_PK}},
                ScanIndexForward=False,
                Limit=max(1, min(limit, 100)),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED",
                "Failed to query archived DLQ exhaustion records.",
            ) from exc
        return [self._deserialize_item(item) for item in resp.get("Items", [])]

    def reopen_failed_scenario_for_recovery(
        self,
        *,
        scenario_id: str,
        occurred_at: str,
        new_event_id: str,
        note: str,
        acknowledged_by_role: str,
        now_utc: str,
    ) -> None:
        """Explicit operator recovery transitioning a terminal FAILED scenario back to ACCEPTED."""
        clean_now = normalize_utc_iso8601(now_utc)
        stages = [
            {
                "stage": PipelineStage.OPERATOR_RECOVERY_REQUESTED.value,
                "timestamp": clean_now,
                "status": "SUCCEEDED",
                "event_id": new_event_id,
            },
        ]
        ack_entry = {
            "action": "REPROCESS_FAILED_SCENARIO",
            "acknowledged": True,
            "acknowledged_at": clean_now,
            "acknowledged_by_role": acknowledged_by_role,
            "note": note,
            "recovery_event_id": new_event_id,
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND #state = :failed",
                UpdateExpression=(
                    "SET #state = :accepted, #updated_at = :now, event_id = :new_eid, "
                    "dlq_archived = :dlq_false, recovered_from_failed = :rec_true, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages), "
                    "operator_acknowledgements = list_append(if_not_exists(operator_acknowledgements, :empty), :ack)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":accepted": ScenarioLifecycleState.ACCEPTED.value,
                            ":now": clean_now,
                            ":new_eid": new_event_id,
                            ":dlq_false": False,
                            ":rec_true": True,
                            ":empty": [],
                            ":stages": stages,
                            ":ack": [ack_entry],
                        }
                    ).items()
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                UpdateExpression=(
                    "SET #state = :accepted, updated_at = :now, event_id = :new_eid, dlq_archived = :dlq_false"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":accepted": ScenarioLifecycleState.ACCEPTED.value,
                            ":now": clean_now,
                            ":new_eid": new_event_id,
                            ":dlq_false": False,
                        }
                    ).items()
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise PersistenceError(
                    "SCENARIO_NOT_IN_FAILED_STATE",
                    "Only scenarios in terminal FAILED state can be reopened via REPROCESS_FAILED_SCENARIO.",
                ) from exc
            raise PersistenceError(
                "DYNAMODB_RECOVERY_FAILED",
                "Failed to transition scenario back to ACCEPTED during operator recovery.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB connection error during operator recovery.",
            ) from exc

    def mark_worker_failed(
        self,
        *,
        scenario_id: str,
        occurred_at: str | None,
        event_id: str,
        reason_code: str,
        now_utc: str,
    ) -> None:
        """Record SCENARIO_FAILED telemetry without clobbering an already COMPLETE scenario."""
        clean_now = normalize_utc_iso8601(now_utc)
        fail_stage = {
            "stage": PipelineStage.SCENARIO_FAILED.value,
            "timestamp": clean_now,
            "status": "FAILED",
            "event_id": event_id,
            "failure_reason_code": reason_code,
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK) AND #state <> :complete",
                UpdateExpression=(
                    "SET #state = :failed, #updated_at = :now, failure_reason_code = :reason, "
                    "pipeline_telemetry = list_append(if_not_exists(pipeline_telemetry, :empty), :stages)"
                ),
                ExpressionAttributeNames={"#state": "state", "#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":complete": ScenarioLifecycleState.COMPLETE.value,
                            ":failed": ScenarioLifecycleState.FAILED.value,
                            ":now": clean_now,
                            ":reason": reason_code,
                            ":empty": [],
                            ":stages": [fail_stage],
                        }
                    ).items()
                },
            )
            if occurred_at:
                self.client.update_item(
                    TableName=self.table_name,
                    Key=self._serialize_key(scenario_index_key(occurred_at, scenario_id)),
                    UpdateExpression="SET #state = :failed, updated_at = :now, failure_reason_code = :reason",
                    ExpressionAttributeNames={"#state": "state"},
                    ExpressionAttributeValues={
                        ":failed": self._serializer.serialize(
                            ScenarioLifecycleState.FAILED.value
                        ),
                        ":now": self._serializer.serialize(clean_now),
                        ":reason": self._serializer.serialize(reason_code),
                    },
                )
        except ClientError:
            # Best-effort failure update should not mask the original worker failure or crash missing items.
            return
        except BotoCoreError:
            return

    def list_operator_overview(self, *, limit: int = 25) -> list[dict[str, Any]]:
        """Query chronological scenario index items (zero table Scan)."""
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": SCENARIO_INDEX_PK}},
                ScanIndexForward=False,
                Limit=max(1, min(limit, 100)),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED",
                "Failed to query operator scenario overview.",
            ) from exc
        return [self._deserialize_item(item) for item in resp.get("Items", [])]

    def record_operator_acknowledgement(
        self,
        *,
        scenario_id: str,
        action: str,
        note: str,
        acknowledged_by_role: str,
        now_utc: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        """Conditionally append a non-PII operator acknowledgement or replay audit entry."""
        clean_now = normalize_utc_iso8601(now_utc)
        ack_entry = {
            "action": action,
            "acknowledged": True,
            "acknowledged_at": clean_now,
            "acknowledged_by_role": acknowledged_by_role,
            "note": note,
            **(extra or {}),
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(scenario_meta_key(scenario_id)),
                ConditionExpression="attribute_exists(PK)",
                UpdateExpression=(
                    "SET #updated_at = :now, "
                    "operator_acknowledgements = list_append(if_not_exists(operator_acknowledgements, :empty), :ack)"
                ),
                ExpressionAttributeNames={"#updated_at": "updated_at"},
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":now": clean_now,
                            ":empty": [],
                            ":ack": [ack_entry],
                        }
                    ).items()
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ResourceNotFoundError(
                    "SCENARIO_NOT_FOUND",
                    f"Scenario '{scenario_id}' does not exist.",
                ) from exc
            raise PersistenceError(
                "DYNAMODB_ACK_FAILED",
                "Failed to persist operator acknowledgement.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB connection error recording acknowledgement.",
            ) from exc
