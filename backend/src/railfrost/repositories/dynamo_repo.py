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
    QuotaExceededError,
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
    global_judge_daily_quota_key,
    judge_active_quota_key,
    judge_api_idempotency_key,
    judge_daily_quota_key,
    judge_partition_key,
    judge_scenario_index_key,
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
            "entity_type": "API_IDEMPOTENCY",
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
        judge_sub: str | None = None,
        judge_idempotency_key: str | None = None,
        max_judge_scenarios_per_day: int | None = None,
        max_global_judge_scenarios_per_day: int | None = None,
        max_judge_concurrent_executions: int | None = None,
    ) -> None:
        """Persist an initial scenario, with owner partition and atomic quotas for judges."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        if judge_sub is not None:
            if (
                not judge_idempotency_key
                or not max_judge_scenarios_per_day
                or not max_global_judge_scenarios_per_day
                or not max_judge_concurrent_executions
            ):
                raise PersistenceError(
                    "JUDGE_QUOTA_CONFIG_INVALID",
                    "Judge idempotency and quota limits must be configured.",
                )
            clean_judge_sub = judge_partition_key(judge_sub)["PK"].removeprefix("JUDGE#")
            idem_key = judge_api_idempotency_key(clean_judge_sub, judge_idempotency_key)
            daily_key = judge_daily_quota_key(clean_judge_sub, clean_now[:10])
            active_key = judge_active_quota_key(clean_judge_sub)
            global_key = global_judge_daily_quota_key(clean_now[:10])
            quota_ttl = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS + 1)

        else:
            clean_judge_sub = ""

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
            "record_manifest": {
                "partition_pk": f"SCENARIO#{context.scenario_id}",
                "expected_partition_items": 1,
                "partition_sort_keys": ["META"],
                "external_index_items": [
                    {
                        "PK": SCENARIO_INDEX_PK,
                        "SK": f"{context.occurred_at}#{context.scenario_id}",
                        "entity_type": "SCENARIO_INDEX",
                    }
                ],
                "powertools_idempotency_partition": "EVENT#IDEMPOTENCY",
                "reconciliation_note": "On COMPLETE, SCENARIO#<id> partition holds 7 items; full table includes +1 INDEX#SCENARIOS, +1 EVENT#IDEMPOTENCY (Powertools), and optional +1 IDEMPOTENCY#API#*.",
            },
            "created_at": clean_now,
            "updated_at": clean_now,
            "expires_at": ttl_epoch,
        }
        if clean_judge_sub:
            meta_item.update(
                {
                    "owner_role": "JUDGE",
                    "owner_sub": clean_judge_sub,
                    "judge_active": True,
                }
            )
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
            if clean_judge_sub:
                judge_index = {
                    **judge_scenario_index_key(
                        clean_judge_sub, context.occurred_at, context.scenario_id
                    ),
                    "entity_type": "JUDGE_SCENARIO_INDEX",
                    "scenario_id": context.scenario_id,
                    "occurred_at": context.occurred_at,
                    "state": ScenarioLifecycleState.ACCEPTED.value,
                    "freshness_status": context.overall_freshness_status.value,
                    "updated_at": clean_now,
                    "expires_at": ttl_epoch,
                }
                idempotency_item = {
                    **idem_key,
                    "entity_type": "JUDGE_API_IDEMPOTENCY",
                    "scenario_id": context.scenario_id,
                    "event_id": event_id,
                    "input_hash": context.input_hash,
                    "created_at": clean_now,
                    "expires_at": ttl_epoch,
                }
                zero = self._serializer.serialize(0)
                one = self._serializer.serialize(1)
                now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
                self.client.transact_write_items(
                    TransactItems=[
                        {
                            "Put": {
                                "TableName": self.table_name,
                                "Item": self._serialize_item(meta_item),
                                "ConditionExpression": "attribute_not_exists(PK)",
                            }
                        },
                        {
                            "Put": {
                                "TableName": self.table_name,
                                "Item": self._serialize_item(judge_index),
                                "ConditionExpression": "attribute_not_exists(PK)",
                            }
                        },
                        {
                            "Put": {
                                "TableName": self.table_name,
                                "Item": self._serialize_item(idempotency_item),
                                "ConditionExpression": "attribute_not_exists(PK) OR expires_at < :now",
                                "ExpressionAttributeValues": {
                                    ":now": self._serializer.serialize(now_epoch)
                                },
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.table_name,
                                "Key": self._serialize_key(daily_key),
                                "UpdateExpression": (
                                    "SET scenarios_today = if_not_exists(scenarios_today, :zero) + :one, "
                                    "expires_at = :ttl"
                                ),
                                "ConditionExpression": (
                                    "attribute_not_exists(scenarios_today) OR scenarios_today < :limit"
                                ),
                                "ExpressionAttributeValues": {
                                    ":zero": zero,
                                    ":one": one,
                                    ":ttl": self._serializer.serialize(quota_ttl),
                                    ":limit": self._serializer.serialize(
                                        max_judge_scenarios_per_day
                                    ),
                                },
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.table_name,
                                "Key": self._serialize_key(global_key),
                                "UpdateExpression": (
                                    "SET scenarios_today = if_not_exists(scenarios_today, :zero) + :one, "
                                    "expires_at = :ttl"
                                ),
                                "ConditionExpression": (
                                    "attribute_not_exists(scenarios_today) OR scenarios_today < :limit"
                                ),
                                "ExpressionAttributeValues": {
                                    ":zero": zero,
                                    ":one": one,
                                    ":ttl": self._serializer.serialize(quota_ttl),
                                    ":limit": self._serializer.serialize(
                                        max_global_judge_scenarios_per_day
                                    ),
                                },
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.table_name,
                                "Key": self._serialize_key(active_key),
                                "UpdateExpression": (
                                    "SET active_executions = if_not_exists(active_executions, :zero) + :one, "
                                    "expires_at = :ttl"
                                ),
                                "ConditionExpression": (
                                    "attribute_not_exists(active_executions) OR active_executions < :limit"
                                ),
                                "ExpressionAttributeValues": {
                                    ":zero": zero,
                                    ":one": one,
                                    ":ttl": self._serializer.serialize(quota_ttl),
                                    ":limit": self._serializer.serialize(
                                        max_judge_concurrent_executions
                                    ),
                                },
                            }
                        },
                    ]
                )
                return

            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(meta_item),
                ConditionExpression="attribute_not_exists(PK)",
            )
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(index_item),
            )
        except ClientError as exc:
            if clean_judge_sub and exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                prior = self.get_judge_api_idempotency(
                    clean_judge_sub,
                    judge_idempotency_key or "",
                    now_utc=clean_now,
                )
                if prior is not None:
                    if prior.get("input_hash") != context.input_hash:
                        raise IdempotencyConflictError(
                            "JUDGE_IDEMPOTENCY_KEY_CONFLICT",
                            "Idempotency-Key was already used for different judge scenario inputs.",
                        ) from exc
                    raise IdempotencyConflictError(
                        "JUDGE_IDEMPOTENT_REPLAY",
                        "This judge scenario request was already accepted.",
                    ) from exc
                quota = self.get_judge_quota(clean_judge_sub, clean_now[:10])
                if (
                    quota["scenarios_today"] >= max_judge_scenarios_per_day
                    or quota["active_executions"] >= max_judge_concurrent_executions
                    or quota["global_scenarios_today"] >= max_global_judge_scenarios_per_day
                ):
                    raise QuotaExceededError(
                        "JUDGE_SCENARIO_QUOTA_EXCEEDED",
                        "Judge scenario quota or concurrent execution limit has been reached.",
                    ) from exc
            raise PersistenceError(
                "DYNAMODB_CREATE_FAILED",
                "Failed to persist initial scenario metadata.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_CREATE_FAILED",
                "Failed to persist initial scenario metadata.",
            ) from exc

    def get_judge_api_idempotency(
        self, judge_sub: str, client_key: str, *, now_utc: str | None = None
    ) -> dict[str, Any] | None:
        """Retrieve an idempotency record from a single judge's partition."""
        key = judge_api_idempotency_key(judge_sub, client_key)
        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_READ_FAILED",
                "Failed to retrieve judge request idempotency state.",
            ) from exc
        raw_item = resp.get("Item")
        if raw_item is None:
            return None
        item = self._deserialize_item(raw_item)
        if now_utc is not None and int(item.get("expires_at", 0)) < int(
            parse_utc_iso8601(normalize_utc_iso8601(now_utc)).timestamp()
        ):
            return None
        return item

    def get_judge_quota(self, judge_sub: str, utc_date: str) -> dict[str, int]:
        """Read judge-only quota counters; global usage is kept internal to API handling."""
        keys = (
            judge_daily_quota_key(judge_sub, utc_date),
            judge_active_quota_key(judge_sub),
            global_judge_daily_quota_key(utc_date),
        )
        try:
            records = [
                self.client.get_item(
                    TableName=self.table_name,
                    Key=self._serialize_key(key),
                    ConsistentRead=True,
                ).get("Item")
                for key in keys
            ]
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_READ_FAILED",
                "Failed to retrieve judge quota state.",
            ) from exc
        decoded = [
            self._deserialize_item(record) if record is not None else {}
            for record in records
        ]
        return {
            "scenarios_today": int(decoded[0].get("scenarios_today", 0)),
            "active_executions": int(decoded[1].get("active_executions", 0)),
            "global_scenarios_today": int(decoded[2].get("scenarios_today", 0)),
        }

    def release_judge_execution(self, scenario_id: str, *, now_utc: str) -> None:
        """Release one judge concurrency slot exactly once after terminal processing."""
        meta = self.get_scenario_record(scenario_id)
        judge_sub = str(meta.get("owner_sub") or "").strip()
        if meta.get("owner_role") != "JUDGE" or not judge_sub or not meta.get("judge_active"):
            return
        clean_now = normalize_utc_iso8601(now_utc)
        active_key = judge_active_quota_key(judge_sub)
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(scenario_meta_key(scenario_id)),
                            "UpdateExpression": "SET judge_active = :false",
                            "ConditionExpression": "judge_active = :true AND owner_sub = :sub",
                            "ExpressionAttributeValues": {
                                ":false": self._serializer.serialize(False),
                                ":true": self._serializer.serialize(True),
                                ":sub": self._serializer.serialize(judge_sub),
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(active_key),
                            "UpdateExpression": (
                                "SET active_executions = active_executions - :one, "
                                "expires_at = :ttl"
                            ),
                            "ConditionExpression": "active_executions >= :one",
                            "ExpressionAttributeValues": {
                                ":one": self._serializer.serialize(1),
                                ":ttl": self._serializer.serialize(
                                    compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS + 1)
                                ),
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "TransactionCanceledException":
                current = self.get_scenario_record(scenario_id)
                if not current.get("judge_active"):
                    return
            raise PersistenceError(
                "JUDGE_QUOTA_RELEASE_FAILED",
                "Failed to release judge concurrent execution quota.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "JUDGE_QUOTA_RELEASE_FAILED",
                "Failed to release judge concurrent execution quota.",
            ) from exc

    def list_judge_scenarios(
        self, judge_sub: str, *, limit: int = 25
    ) -> list[dict[str, Any]]:
        """List only a judge's history through their partition, without a table Scan."""
        base = judge_partition_key(judge_sub)
        bounded_limit = max(1, min(int(limit), 50))
        try:
            response = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
                ExpressionAttributeValues={
                    ":pk": self._serializer.serialize(base["PK"]),
                    ":prefix": self._serializer.serialize("SCENARIO#"),
                },
                ScanIndexForward=False,
                Limit=bounded_limit,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED",
                "Failed to retrieve judge scenario history.",
            ) from exc
        entries = [
            self._deserialize_item(item)
            for item in response.get("Items", [])
            if item.get("entity_type", {}).get("S") == "JUDGE_SCENARIO_INDEX"
        ]
        return entries[:bounded_limit]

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
                    "event_id": event_id,
                    "occurred_at": occurred_at,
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
                    "record_manifest.expected_partition_items = :exp_count, "
                    "record_manifest.partition_sort_keys = :exp_sks, "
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
                            ":exp_count": 7,
                            ":exp_sks": [
                                "META",
                                "ENGINE#FOGCAST",
                                "ENGINE#FOGBRIDGE",
                                "ENGINE#PLATFORMFLOW",
                                "ENGINE#JOURNEYGUARD",
                                "ENGINE#ALERT_GATE",
                                "RESULT#SUMMARY",
                            ],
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
        dlq_origin: str = "SQS_WORKER_REDRIVE",
        eventbridge_failure: Mapping[str, str] | None = None,
        expected_input_hash: str | None = None,
    ) -> None:
        """Archive dead-letter exhaustion for operator visibility and finalize correlated FAILED state."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        can_correlate = bool(scenario_id and event_id and expected_input_hash)
        record_suffix = scenario_id if can_correlate else f"RAW#{message_id}"
        eb_meta = (
            {str(k): str(v) for k, v in eventbridge_failure.items() if str(v).strip()}
            if eventbridge_failure
            else None
        )
        dlq_item = {
            **dlq_index_key(clean_now, record_suffix),
            "entity_type": "DLQ_ARCHIVE",
            "scenario_id": scenario_id or "UNKNOWN",
            "event_id": event_id or "UNKNOWN",
            "message_id": message_id,
            "receive_count": receive_count,
            "reason_code": reason_code,
            "dlq_origin": dlq_origin,
            "correlated": can_correlate,
            "archived_at": clean_now,
            "expires_at": ttl_epoch,
        }
        if eb_meta:
            dlq_item["eventbridge_failure"] = eb_meta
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

        if not can_correlate:
            return

        assert scenario_id is not None and expected_input_hash is not None
        archived_stage: dict[str, Any] = {
            "stage": PipelineStage.SQS_DLQ_ARCHIVED.value,
            "timestamp": clean_now,
            "status": "FAILED",
            "event_id": event_id,
            "message_id": message_id,
            "receive_count": receive_count,
            "dlq_origin": dlq_origin,
            "failure_reason_code": reason_code,
        }
        if eb_meta:
            archived_stage["eventbridge_failure"] = eb_meta

        dlq_stages = [
            archived_stage,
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
                ConditionExpression=(
                    "attribute_exists(PK) AND #state <> :complete "
                    "AND event_id = :eid AND input_hash = :ihash"
                ),
                UpdateExpression=(
                    "SET #state = :failed, #updated_at = :now, failure_reason_code = :reason, "
                    "dlq_archived = :dlq_true, dlq_archived_at = :now, dlq_message_id = :msg_id, "
                    "dlq_origin = :dlq_origin, retry_count = :rcv, "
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
                            ":dlq_origin": dlq_origin,
                            ":rcv": receive_count,
                            ":eid": event_id,
                            ":ihash": expected_input_hash,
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

    def record_simulation_cycle_dlq_failure(
        self,
        *,
        run_id: str,
        cycle_event_id: str,
        cycle_index: int,
        message_id: str,
        receive_count: int,
        reason_code: str,
        now_utc: str,
        state_version: int | None = None,
        occurred_at: str | None = None,
    ) -> dict[str, Any]:
        """Archive a dead-lettered simulation-cycle SQS message and transition matching RUNNING runs to RECOVERY_REQUIRED."""
        from railfrost.domain.constants import SimulationRunState
        from railfrost.repositories.dynamo_keys import sim_index_key, sim_run_meta_key

        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        record_suffix = f"SIM#{run_id}#C{cycle_index:02d}#{message_id}"
        dlq_key = dlq_index_key(clean_now, record_suffix)
        item: dict[str, Any] = {
            **dlq_key,
            "entity_type": "SIMULATION_CYCLE_DLQ",
            "dlq_classification": "SIMULATION_CYCLE_DLQ",
            "dlq_origin": "SIMULATION_CYCLE_SQS_REDRIVE",
            "run_id": run_id,
            "cycle_event_id": cycle_event_id,
            "cycle_index": cycle_index,
            "message_id": message_id,
            "receive_count": receive_count,
            "reason_code": reason_code,
            "archived_at": clean_now,
            "auto_restarted": False,
            "expires_at": ttl_epoch,
        }
        if state_version is not None:
            item["state_version"] = state_version
        if occurred_at:
            item["occurred_at"] = normalize_utc_iso8601(occurred_at)

        # Inspect authoritative SIM_RUN_META to verify run_id, cycle_index, cycle_event_id, and state_version match
        run_meta: dict[str, Any] | None = None
        try:
            meta_resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_run_meta_key(run_id)),
                ConsistentRead=True,
            )
            if meta_resp.get("Item") is not None:
                run_meta = self._deserialize_item({k: v for k, v in meta_resp["Item"].items()})
        except (ClientError, BotoCoreError):
            run_meta = None

        matches_authoritative = False
        if run_meta is not None and run_meta.get("state") == SimulationRunState.RUNNING.value and not bool(run_meta.get("stop_requested")):
            auth_cycle = int(run_meta.get("current_cycle", 0))
            auth_sv = int(run_meta.get("state_version", 1))
            pending = run_meta.get("pending_next_dispatch")
            pending_eid = pending.get("cycle_event_id") if isinstance(pending, Mapping) else run_meta.get("first_cycle_event_id")
            pending_cyc = int(pending.get("cycle_index", auth_cycle + 1)) if isinstance(pending, Mapping) else auth_cycle + 1
            pending_sv = int(pending.get("stateVersion", auth_sv)) if isinstance(pending, Mapping) else auth_sv
            event_matches = (
                cycle_index == auth_cycle + 1
                and cycle_index == pending_cyc
                and (pending_eid is None or str(pending_eid) == cycle_event_id)
                and (state_version is None or state_version in {auth_sv, pending_sv})
            )
            matches_authoritative = event_matches

        if matches_authoritative and run_meta is not None:
            auth_cycle = int(run_meta.get("current_cycle", 0))
            auth_sv = int(run_meta.get("state_version", 1))
            item["correlated"] = True
            item["recovery_status"] = "PENDING_OPERATOR_ACTION"
            item["manual_recovery_required"] = True
            try:
                self.client.transact_write_items(
                    TransactItems=[
                        {
                            "Put": {
                                "TableName": self.table_name,
                                "Item": self._serialize_item(item),
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.table_name,
                                "Key": self._serialize_key(sim_run_meta_key(run_id)),
                                "ConditionExpression": (
                                    "attribute_exists(PK) AND #state = :running "
                                    "AND (attribute_not_exists(state_version) OR state_version = :expected_sv) "
                                    "AND (attribute_not_exists(current_cycle) OR current_cycle = :expected_prev)"
                                ),
                                "UpdateExpression": (
                                    "SET #state = :rec_req, updated_at = :now, persisted_at = :now, "
                                    "state_version = if_not_exists(state_version, :zero) + :one, "
                                    "recovery_required_dlq_sk = :dlq_sk, failed_cycle_event_id = :failed_eid, "
                                    "failed_cycle_index = :failed_cyc, pending_next_dispatch = :null_disp"
                                ),
                                "ExpressionAttributeNames": {"#state": "state"},
                                "ExpressionAttributeValues": {
                                    k: self._serializer.serialize(v)
                                    for k, v in _to_dynamo_python(
                                        {
                                            ":running": SimulationRunState.RUNNING.value,
                                            ":rec_req": SimulationRunState.RECOVERY_REQUIRED.value,
                                            ":expected_sv": auth_sv,
                                            ":expected_prev": auth_cycle,
                                            ":zero": 0,
                                            ":one": 1,
                                            ":now": clean_now,
                                            ":dlq_sk": dlq_key["SK"],
                                            ":failed_eid": cycle_event_id,
                                            ":failed_cyc": cycle_index,
                                            ":null_disp": None,
                                        }
                                    ).items()
                                },
                            }
                        },
                        {
                            "Update": {
                                "TableName": self.table_name,
                                "Key": self._serialize_key(sim_index_key(str(run_meta["started_at"]), run_id)),
                                "UpdateExpression": (
                                    "SET #state = :rec_req, updated_at = :now, persisted_at = :now, "
                                    "state_version = if_not_exists(state_version, :zero) + :one"
                                ),
                                "ExpressionAttributeNames": {"#state": "state"},
                                "ExpressionAttributeValues": {
                                    ":rec_req": {"S": SimulationRunState.RECOVERY_REQUIRED.value},
                                    ":now": {"S": clean_now},
                                    ":zero": {"N": "0"},
                                    ":one": {"N": "1"},
                                },
                            }
                        },
                    ]
                )
                return item
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code not in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                    raise PersistenceError(
                        "DYNAMODB_SIM_DLQ_ARCHIVE_FAILED",
                        "Failed to persist atomic SIMULATION_CYCLE_DLQ and RECOVERY_REQUIRED transition.",
                    ) from exc
            except BotoCoreError as exc:
                raise PersistenceError(
                    "DYNAMODB_SIM_DLQ_ARCHIVE_FAILED",
                    "Failed to persist SIMULATION_CYCLE_DLQ diagnostic record.",
                ) from exc

        # Stale or mismatched simulation DLQ message: archive distinctly without mutating run state
        item["correlated"] = False
        item["stale_or_mismatched"] = True
        item["recovery_status"] = "STALE_OR_MISMATCHED_IGNORED"
        item["manual_recovery_required"] = False
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_SIM_DLQ_ARCHIVE_FAILED",
                "Failed to persist SIMULATION_CYCLE_DLQ diagnostic record.",
            ) from exc
        return item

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
