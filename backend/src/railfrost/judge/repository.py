"""DynamoDB repository for the dedicated Judge stack."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError


class JudgeRepository:
    def __init__(self, table_name: str, region_name: str = "ap-south-1", dynamodb_client: Any | None = None):
        self.table_name = table_name
        self.client = dynamodb_client or boto3.client("dynamodb", region_name=region_name)
        self.serializer = TypeSerializer()
        self.deserializer = TypeDeserializer()

    def _item(self, value: Mapping[str, Any]) -> dict[str, Any]:
        return {key: self.serializer.serialize(val) for key, val in value.items()}

    def _plain(self, value: Mapping[str, Any]) -> dict[str, Any]:
        return {key: self.deserializer.deserialize(val) for key, val in value.items()}

    @staticmethod
    def partition(sub: str) -> dict[str, str]:
        clean = sub.strip()
        if not clean:
            raise ValueError("Judge subject is required.")
        return {"PK": f"JUDGE#{clean}", "SK": "ROOT"}

    @staticmethod
    def ttl(now: datetime, days: int = 7) -> int:
        return int((now + timedelta(days=days)).timestamp())

    def create_scenario(
        self,
        *,
        owner_sub: str,
        scenario_id: str,
        event_id: str,
        idem_key: str,
        input_hash: str,
        context: Mapping[str, Any],
        route: Mapping[str, str],
        now: datetime,
        daily_limit: int = 5,
        concurrent_limit: int = 2,
        global_limit: int = 50,
    ) -> dict[str, Any]:
        pk = f"JUDGE#{owner_sub}"
        utc_date = now.strftime("%Y-%m-%d")
        expires = self.ttl(now)
        meta = {
            "PK": pk,
            "SK": f"SCENARIO#{scenario_id}",
            "entity_type": "JUDGE_SCENARIO",
            "owner_sub": owner_sub,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "idempotency_key": idem_key,
            "input_hash": input_hash,
            "corridor_id": context["corridor_id"],
            "occurred_at": context["occurred_at"],
            "dataset_version": context["dataset_version"],
            "engine_bundle_version": context["engine_bundle_version"],
            "scenario_context": dict(context),
            "route_query": dict(route),
            "state": "ACCEPTED",
            "judge_active": True,
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "expires_at": expires,
        }
        idem = {
            "PK": pk,
            "SK": f"IDEMPOTENCY#{idem_key}",
            "entity_type": "JUDGE_IDEMPOTENCY",
            "input_hash": input_hash,
            "scenario_id": scenario_id,
            "event_id": event_id,
            "expires_at": expires,
        }
        zero, one = 0, 1
        now_epoch = int(now.timestamp())
        tx = [
            {"Put": {"TableName": self.table_name, "Item": self._item(meta), "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Put": {"TableName": self.table_name, "Item": self._item(idem), "ConditionExpression": "attribute_not_exists(PK)"}},
            {"Update": {
                "TableName": self.table_name,
                "Key": self._item({"PK": pk, "SK": f"QUOTA#DAILY#{utc_date}"}),
                "UpdateExpression": "SET scenarios_today = if_not_exists(scenarios_today, :zero) + :one, expires_at = :ttl",
                "ConditionExpression": "attribute_not_exists(scenarios_today) OR scenarios_today < :limit",
                "ExpressionAttributeValues": self._item({
                    ":zero": zero, ":one": one, ":ttl": expires + 86400,
                    ":limit": daily_limit,
                }),
            }},
            {"Update": {
                "TableName": self.table_name,
                "Key": self._item({"PK": pk, "SK": "QUOTA#ACTIVE"}),
                "UpdateExpression": "SET active_executions = if_not_exists(active_executions, :zero) + :one, expires_at = :ttl",
                "ConditionExpression": "attribute_not_exists(active_executions) OR active_executions < :limit",
                "ExpressionAttributeValues": self._item({
                    ":zero": zero, ":one": one, ":ttl": expires + 86400,
                    ":limit": concurrent_limit,
                }),
            }},
            {"Update": {
                "TableName": self.table_name,
                "Key": self._item({"PK": "GLOBAL", "SK": f"JUDGE#QUOTA#{utc_date}"}),
                "UpdateExpression": "SET scenarios_today = if_not_exists(scenarios_today, :zero) + :one, expires_at = :ttl",
                "ConditionExpression": "attribute_not_exists(scenarios_today) OR scenarios_today < :limit",
                "ExpressionAttributeValues": self._item({
                    ":zero": zero, ":one": one, ":ttl": expires + 86400,
                    ":limit": global_limit,
                }),
            }},
        ]
        try:
            self.client.transact_write_items(TransactItems=tx)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "TransactionCanceledException":
                prior = self.get_idempotency(owner_sub, idem_key)
                if prior:
                    if prior.get("input_hash") != input_hash:
                        raise ValueError("JUDGE_IDEMPOTENCY_KEY_CONFLICT")
                    raise ValueError("JUDGE_IDEMPOTENT_REPLAY")
                raise ValueError("JUDGE_SCENARIO_QUOTA_EXCEEDED")
            raise
        except BotoCoreError:
            raise
        return meta

    def get_idempotency(self, owner_sub: str, idem_key: str) -> dict[str, Any] | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key=self._item({"PK": f"JUDGE#{owner_sub}", "SK": f"IDEMPOTENCY#{idem_key}"}),
            ConsistentRead=True,
        )
        return self._plain(response["Item"]) if response.get("Item") else None

    def get_scenario(self, owner_sub: str, scenario_id: str) -> dict[str, Any] | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key=self._item({"PK": f"JUDGE#{owner_sub}", "SK": f"SCENARIO#{scenario_id}"}),
            ConsistentRead=True,
        )
        return self._plain(response["Item"]) if response.get("Item") else None

    def list_scenarios(self, owner_sub: str, limit: int = 25) -> list[dict[str, Any]]:
        response = self.client.query(
            TableName=self.table_name,
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=self._item({":pk": f"JUDGE#{owner_sub}", ":prefix": "SCENARIO#"}),
            ScanIndexForward=False,
            Limit=max(1, min(limit, 50)),
            ConsistentRead=True,
        )
        return [self._plain(item) for item in response.get("Items", [])]

    def get_quota(self, owner_sub: str, now: datetime) -> dict[str, int]:
        utc_date = now.strftime("%Y-%m-%d")
        keys = [
            {"PK": f"JUDGE#{owner_sub}", "SK": f"QUOTA#DAILY#{utc_date}"},
            {"PK": f"JUDGE#{owner_sub}", "SK": "QUOTA#ACTIVE"},
            {"PK": "GLOBAL", "SK": f"JUDGE#QUOTA#{utc_date}"},
        ]
        values = []
        for key in keys:
            response = self.client.get_item(TableName=self.table_name, Key=self._item(key), ConsistentRead=True)
            values.append(self._plain(response["Item"]) if response.get("Item") else {})
        return {
            "scenarios_today": int(values[0].get("scenarios_today", 0)),
            "active_executions": int(values[1].get("active_executions", 0)),
            "global_scenarios_today": int(values[2].get("scenarios_today", 0)),
        }

    def persist_results(self, owner_sub: str, scenario_id: str, bundle: Mapping[str, Any], now: datetime) -> None:
        expires = self.ttl(now)
        sk_meta = f"SCENARIO#{scenario_id}"
        meta_update = {
            "Update": {
                "TableName": self.table_name,
                "Key": self._item({"PK": f"JUDGE#{owner_sub}", "SK": sk_meta}),
                "UpdateExpression": "SET #state = :complete, judge_active = :false, updated_at = :updated, expires_at = :ttl",
                "ConditionExpression": "owner_sub = :owner",
                "ExpressionAttributeNames": {"#state": "state"},
                "ExpressionAttributeValues": self._item({
                    ":complete": "COMPLETE", ":false": False, ":updated": now.isoformat(),
                    ":ttl": expires, ":owner": owner_sub,
                }),
            }
        }
        result = {
            "PK": f"JUDGE#{owner_sub}",
            "SK": f"RESULT#{scenario_id}",
            "entity_type": "JUDGE_RESULT",
            "scenario_id": scenario_id,
            "owner_sub": owner_sub,
            "bundle": dict(bundle),
            "created_at": now.isoformat(),
            "expires_at": expires,
        }
        result_put = {
            "Put": {
                "TableName": self.table_name,
                "Item": self._item(result),
                "ConditionExpression": "attribute_not_exists(PK)",
            }
        }
        active_key = {"PK": f"JUDGE#{owner_sub}", "SK": "QUOTA#ACTIVE"}
        release_active = {
            "Update": {
                "TableName": self.table_name,
                "Key": self._item(active_key),
                "UpdateExpression": "SET active_executions = active_executions - :one, expires_at = :ttl",
                "ConditionExpression": "active_executions >= :one",
                "ExpressionAttributeValues": self._item({":one": 1, ":ttl": expires}),
            }
        }
        self.client.transact_write_items(TransactItems=[meta_update, result_put, release_active])

    def get_results(self, owner_sub: str, scenario_id: str) -> dict[str, Any] | None:
        response = self.client.get_item(
            TableName=self.table_name,
            Key=self._item({"PK": f"JUDGE#{owner_sub}", "SK": f"RESULT#{scenario_id}"}),
            ConsistentRead=True,
        )
        return self._plain(response["Item"]) if response.get("Item") else None

    def fail_scenario(self, owner_sub: str, scenario_id: str, now: datetime) -> None:
        """Mark a Judge execution terminally failed and release its concurrency slot once."""
        expires = self.ttl(now)
        try:
            self.client.transact_write_items(TransactItems=[
                {
                    "Update": {
                        "TableName": self.table_name,
                        "Key": self._item({"PK": f"JUDGE#{owner_sub}", "SK": f"SCENARIO#{scenario_id}"}),
                        "UpdateExpression": "SET #state = :failed, judge_active = :false, updated_at = :updated, expires_at = :ttl",
                        "ConditionExpression": "owner_sub = :owner AND judge_active = :true",
                        "ExpressionAttributeNames": {"#state": "state"},
                        "ExpressionAttributeValues": self._item({
                            ":failed": "FAILED",
                            ":false": False,
                            ":true": True,
                            ":updated": now.isoformat(),
                            ":ttl": expires,
                            ":owner": owner_sub,
                        }),
                    }
                },
                {
                    "Update": {
                        "TableName": self.table_name,
                        "Key": self._item({"PK": f"JUDGE#{owner_sub}", "SK": "QUOTA#ACTIVE"}),
                        "UpdateExpression": "SET active_executions = active_executions - :one, expires_at = :ttl",
                        "ConditionExpression": "active_executions >= :one",
                        "ExpressionAttributeValues": self._item({":one": 1, ":ttl": expires}),
                    }
                },
            ])
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "TransactionCanceledException":
                meta = self.get_scenario(owner_sub, scenario_id)
                if meta and meta.get("judge_active") is False:
                    return
            raise
