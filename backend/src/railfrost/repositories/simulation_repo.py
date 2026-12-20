"""DynamoDB single-table repository extensions for RAILFROST 3.0 simulations, playbooks, passenger isolation & single-use operator codes."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
import hashlib
import hmac
import secrets
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import (
    DYNAMODB_QUOTA_MONTHLY_TTL_DAYS,
    DYNAMODB_TTL_DAYS,
    MAX_DAILY_AI_CALLS,
    MAX_DAILY_SIMULATION_CYCLES,
    MAX_DAILY_SIMULATION_RUNS,
    MAX_MONTHLY_AI_CALLS,
    MAX_MONTHLY_SIMULATION_CYCLES,
    OPERATOR_CODE_EXPIRY_SECONDS,
    OPERATOR_CODE_MAX_ATTEMPTS,
    SimulationRunState,
)
from railfrost.domain.exceptions import (
    IdempotencyConflictError,
    PersistenceError,
    QuotaExceededError,
    ResourceNotFoundError,
)
from railfrost.provenance.freshness import normalize_utc_iso8601, parse_utc_iso8601
from railfrost.repositories.dynamo_keys import (
    SIMULATION_INDEX_PK,
    VALIDATED_PLAYBOOK_PK,
    compute_ttl_epoch,
    daily_quota_key,
    incident_fingerprint_key,
    monthly_quota_key,
    operator_code_challenge_key,
    passenger_journey_key,
    passenger_journey_leg_key,
    passenger_journey_connection_key,
    sim_active_lock_key,
    sim_cycle_artifact_key,
    sim_index_key,
    sim_run_meta_key,
    validated_playbook_key,
)
from railfrost.repositories.dynamo_repo import _from_dynamo_python, _to_dynamo_python
from railfrost.schemas.scenario import validate_opaque_id


def normalize_access_code(raw_code: str) -> str:
    """Normalize entered access code consistently without leaking plaintext."""
    if not isinstance(raw_code, str):
        return ""
    return "".join(ch for ch in raw_code.strip().upper() if ch.isalnum())


def hash_access_code(normalized_code: str, salt: str) -> str:
    """Compute salted SHA-256 hex digest over normalized access code."""
    return hashlib.sha256(f"{salt}:{normalized_code}".encode("utf-8")).hexdigest()


def generate_one_time_operator_code() -> str:
    """Generate a >= 128-bit cryptographically random single-use Command Center access code."""
    raw = secrets.token_bytes(16)
    hex_str = raw.hex().upper()
    return "-".join(hex_str[i : i + 4] for i in range(0, 32, 4))


class SimulationRepository:
    """Single-table DynamoDB repository for RAILFROST 3.0 atomic cycles, playbooks, passengers & auth codes."""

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

    def _serialize_item(self, item: Mapping[str, Any]) -> dict[str, Any]:
        converted = _to_dynamo_python(dict(item))
        return {k: self._serializer.serialize(v) for k, v in converted.items()}

    def _serialize_key(self, key: Mapping[str, str]) -> dict[str, Any]:
        return {k: self._serializer.serialize(v) for k, v in key.items()}

    def _deserialize_item(self, raw_item: Mapping[str, Any]) -> dict[str, Any]:
        plain = {k: self._deserializer.deserialize(v) for k, v in raw_item.items()}
        return _from_dynamo_python(plain)

    # ------------------------------------------------------------------
    # Command Center 128-bit single-use access code (HASH-ONLY storage)
    # ------------------------------------------------------------------
    def issue_operator_access_code(
        self,
        *,
        operator_username: str,
        now_utc: str,
        expiry_seconds: int = OPERATOR_CODE_EXPIRY_SECONDS,
        max_attempts: int = OPERATOR_CODE_MAX_ATTEMPTS,
    ) -> dict[str, Any]:
        """Generate a 128-bit one-time code, store ONLY salted SHA-256 hash, and return plaintext once."""
        clean_now = normalize_utc_iso8601(now_utc)
        now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
        exp_epoch = now_epoch + max(60, min(3600, int(expiry_seconds)))
        plaintext_code = generate_one_time_operator_code()
        salt = secrets.token_hex(16)
        code_digest = hash_access_code(normalize_access_code(plaintext_code), salt)

        item = {
            **operator_code_challenge_key("CURRENT"),
            "entity_type": "OPERATOR_CODE_CHALLENGE",
            "operator_username": operator_username.strip(),
            "code_hash": code_digest,
            "salt": salt,
            "hash_algorithm": "sha256-salted-v1",
            "entropy_bits": 128,
            "attempts": 0,
            "max_attempts": max_attempts,
            "redeemed": False,
            "revoked": False,
            "issued_at": clean_now,
            "expires_at": exp_epoch,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "OPERATOR_CODE_ISSUE_FAILED",
                "Failed to persist hashed Command Center challenge record.",
            ) from exc

        return {
            "access_code": plaintext_code,
            "operator_username": operator_username.strip(),
            "issued_at": clean_now,
            "expires_epoch": exp_epoch,
            "max_attempts": max_attempts,
        }

    def verify_and_consume_operator_code(
        self,
        *,
        candidate_code: str,
        operator_username: str,
        now_utc: str,
    ) -> tuple[bool, str]:
        """Verify hashed single-use 128-bit code with 10m expiry and max 5 attempts."""
        clean_now = normalize_utc_iso8601(now_utc)
        now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
        key = operator_code_challenge_key("CURRENT")

        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError):
            return False, "CHALLENGE_STORE_UNAVAILABLE"

        raw = resp.get("Item")
        if not raw:
            return False, "NO_ACTIVE_ACCESS_CODE"
        record = self._deserialize_item(raw)

        expected_user = str(record.get("operator_username", "")).strip()
        if expected_user and operator_username.strip() != expected_user:
            return False, "DESIGNATED_OPERATOR_MISMATCH"
        if bool(record.get("redeemed")):
            return False, "ACCESS_CODE_ALREADY_REDEEMED"
        if bool(record.get("revoked")):
            return False, "ACCESS_CODE_REVOKED"
        if now_epoch > int(record.get("expires_at", 0)):
            return False, "ACCESS_CODE_EXPIRED"

        attempts = int(record.get("attempts", 0))
        max_attempts = int(record.get("max_attempts", OPERATOR_CODE_MAX_ATTEMPTS))
        if attempts >= max_attempts:
            return False, "ACCESS_CODE_MAX_ATTEMPTS_EXCEEDED"

        norm_candidate = normalize_access_code(candidate_code)
        if len(norm_candidate) < 32:
            self._increment_failed_code_attempt(key=key, now_utc=clean_now, max_attempts=max_attempts)
            return False, "INVALID_ACCESS_CODE"

        computed = hash_access_code(norm_candidate, str(record.get("salt", "")))
        stored_hash = str(record.get("code_hash", ""))
        matched = hmac.compare_digest(computed, stored_hash)

        if not matched:
            self._increment_failed_code_attempt(key=key, now_utc=clean_now, max_attempts=max_attempts)
            return False, "INVALID_ACCESS_CODE"

        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConditionExpression=(
                    "attribute_exists(PK) AND redeemed = :false AND revoked = :false "
                    "AND attempts < :max_att AND expires_at >= :now_ep"
                ),
                UpdateExpression="SET redeemed = :true, redeemed_at = :now",
                ExpressionAttributeValues={
                    ":false": {"BOOL": False},
                    ":true": {"BOOL": True},
                    ":max_att": {"N": str(max_attempts)},
                    ":now_ep": {"N": str(now_epoch)},
                    ":now": {"S": clean_now},
                },
            )
            return True, "REDEEMED"
        except (ClientError, BotoCoreError):
            return False, "ACCESS_CODE_REDEMPTION_CONFLICT"

    def _increment_failed_code_attempt(
        self, *, key: dict[str, str], now_utc: str, max_attempts: int
    ) -> None:
        try:
            resp = self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConditionExpression="attribute_exists(PK) AND attempts < :max_att",
                UpdateExpression="SET attempts = attempts + :one, last_failed_at = :now",
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":max_att": {"N": str(max_attempts)},
                    ":now": {"S": now_utc},
                },
            )
            _ = resp
        except (ClientError, BotoCoreError):
            return

    def revoke_operator_access_code(self, *, now_utc: str) -> dict[str, Any]:
        """Immediately revoke any active Command Center 128-bit single-use access code."""
        clean_now = normalize_utc_iso8601(now_utc)
        key = operator_code_challenge_key("CURRENT")
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConditionExpression="attribute_exists(PK)",
                UpdateExpression="SET revoked = :true, revoked_at = :now",
                ExpressionAttributeValues={
                    ":true": {"BOOL": True},
                    ":now": {"S": clean_now},
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ResourceNotFoundError(
                    "OPERATOR_CODE_NOT_FOUND",
                    "No active Command Center access code record exists to revoke.",
                ) from exc
            raise PersistenceError(
                "OPERATOR_CODE_REVOKE_FAILED",
                "Failed to revoke active Command Center access code.",
            ) from exc
        return {"revoked": True, "revoked_at": clean_now}

    # ------------------------------------------------------------------
    # Simulation Run Lifecycle, Lock, Quotas, Cycles & Historical Playbooks
    # ------------------------------------------------------------------
    def get_quota_snapshot(self, *, now_utc: str) -> dict[str, Any]:
        """Read current daily and monthly cumulative simulation & AI usage counters."""
        clean_now = normalize_utc_iso8601(now_utc)
        utc_date = clean_now[:10]
        utc_month = clean_now[:7]
        daily = {"runs_started": 0, "cycles_executed": 0, "ai_calls_used": 0}
        monthly = {"runs_started": 0, "cycles_executed": 0, "ai_calls_used": 0}
        try:
            d_resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(daily_quota_key(utc_date)),
                ConsistentRead=True,
            )
            if d_resp.get("Item"):
                d_item = self._deserialize_item(d_resp["Item"])
                daily = {
                    "runs_started": int(d_item.get("runs_started", 0)),
                    "cycles_executed": int(d_item.get("cycles_executed", 0)),
                    "ai_calls_used": int(d_item.get("ai_calls_used", 0)),
                }
            m_resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(monthly_quota_key(utc_month)),
                ConsistentRead=True,
            )
            if m_resp.get("Item"):
                m_item = self._deserialize_item(m_resp["Item"])
                monthly = {
                    "runs_started": int(m_item.get("runs_started", 0)),
                    "cycles_executed": int(m_item.get("cycles_executed", 0)),
                    "ai_calls_used": int(m_item.get("ai_calls_used", 0)),
                }
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("QUOTA_READ_FAILED", "Failed to read cumulative quota counters.") from exc
        return {
            "utc_date": utc_date,
            "utc_month": utc_month,
            "daily": daily,
            "monthly": monthly,
        }

    def create_simulation_run(
        self,
        *,
        run_id: str,
        corridor_id: str,
        started_at: str,
        max_cycles: int,
        interval_seconds: int,
        initial_plan: Mapping[str, Any],
        first_cycle_event_id: str | None = None,
        max_daily_runs: int = MAX_DAILY_SIMULATION_RUNS,
        max_daily_cycles: int = MAX_DAILY_SIMULATION_CYCLES,
        max_daily_ai_calls: int = MAX_DAILY_AI_CALLS,
        max_monthly_cycles: int = MAX_MONTHLY_SIMULATION_CYCLES,
        max_monthly_ai_calls: int = MAX_MONTHLY_AI_CALLS,
    ) -> None:
        clean_now = normalize_utc_iso8601(started_at)
        now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        monthly_ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_QUOTA_MONTHLY_TTL_DAYS)
        utc_date = clean_now[:10]
        utc_month = clean_now[:7]
        """Atomically acquire active simulation lock and persist run metadata and quota counters."""
        clean_now = normalize_utc_iso8601(started_at)
        now_epoch = int(parse_utc_iso8601(clean_now).timestamp())
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)

        lock_item = {
            **sim_active_lock_key(),
            "entity_type": "SIM_LOCK",
            "run_id": run_id,
            "locked": True,
            "started_at": clean_now,
            "expires_at": ttl_epoch,
        }
        run_meta = {
            **sim_run_meta_key(run_id),
            "entity_type": "SIM_RUN_META",
            "run_id": run_id,
            "corridor_id": corridor_id,
            "state": SimulationRunState.RUNNING.value,
            "stop_requested": False,
            "current_cycle": 0,
            "max_cycles": max_cycles,
            "interval_seconds": interval_seconds,
            "started_at": clean_now,
            "updated_at": clean_now,
            "persisted_at": clean_now,
            "state_version": 1,
            "schema_version": "3.1.0",
            "covered_template_ids": [],
            "pending_next_plan": dict(initial_plan),
            "first_cycle_event_id": first_cycle_event_id,
            "record_manifest": {
                "partition_pk": f"RUN#{run_id}",
                "items_per_completed_cycle": 10,
                "cycle_sort_key_suffixes": [
                    "META",
                    "STATE",
                    "ENGINE#FOGCAST",
                    "ENGINE#FOGBRIDGE",
                    "ENGINE#PLATFORMFLOW",
                    "ENGINE#JOURNEYGUARD",
                    "ENGINE#ALERT_GATE",
                    "ML#SAGEMAKER",
                    "AI#BEDROCK",
                    "IMPROVEMENT#COMPARISON",
                ],
            },
            "expires_at": ttl_epoch,
        }
        index_item = {
            **sim_index_key(clean_now, run_id),
            "entity_type": "SIM_RUN_INDEX",
            "run_id": run_id,
            "corridor_id": corridor_id,
            "state": SimulationRunState.RUNNING.value,
            "current_cycle": 0,
            "max_cycles": max_cycles,
            "interval_seconds": interval_seconds,
            "started_at": clean_now,
            "updated_at": clean_now,
            "persisted_at": clean_now,
            "state_version": 1,
            "schema_version": "3.1.0",
            "expires_at": ttl_epoch,
        }
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": self._serialize_item(lock_item),
                            "ConditionExpression": (
                                "attribute_not_exists(PK) OR locked = :false OR expires_at < :now"
                            ),
                            "ExpressionAttributeValues": {
                                ":false": {"BOOL": False},
                                ":now": {"N": str(now_epoch)},
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": self._serialize_item(run_meta),
                            "ConditionExpression": "attribute_not_exists(PK)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": self._serialize_item(index_item),
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(daily_quota_key(utc_date)),
                            "ConditionExpression": (
                                "attribute_not_exists(runs_started) OR "
                                "(runs_started < :max_d_runs AND cycles_executed < :max_d_cyc AND ai_calls_used < :max_d_ai)"
                            ),
                            "UpdateExpression": (
                                "SET entity_type = :d_etype, quota_date = :qdate, updated_at = :now_iso, "
                                "expires_at = :d_ttl, runs_started = if_not_exists(runs_started, :zero) + :one, "
                                "cycles_executed = if_not_exists(cycles_executed, :zero), "
                                "ai_calls_used = if_not_exists(ai_calls_used, :zero)"
                            ),
                            "ExpressionAttributeValues": {
                                ":d_etype": {"S": "SIM_DAILY_QUOTA"},
                                ":qdate": {"S": utc_date},
                                ":now_iso": {"S": clean_now},
                                ":d_ttl": {"N": str(ttl_epoch)},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                                ":max_d_runs": {"N": str(max(1, int(max_daily_runs)))},
                                ":max_d_cyc": {"N": str(max(1, int(max_daily_cycles)))},
                                ":max_d_ai": {"N": str(max(1, int(max_daily_ai_calls)))},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(monthly_quota_key(utc_month)),
                            "ConditionExpression": (
                                "attribute_not_exists(cycles_executed) OR "
                                "(cycles_executed < :max_m_cyc AND ai_calls_used < :max_m_ai)"
                            ),
                            "UpdateExpression": (
                                "SET entity_type = :m_etype, quota_month = :qmonth, updated_at = :now_iso, "
                                "expires_at = :m_ttl, runs_started = if_not_exists(runs_started, :zero) + :one, "
                                "cycles_executed = if_not_exists(cycles_executed, :zero), "
                                "ai_calls_used = if_not_exists(ai_calls_used, :zero)"
                            ),
                            "ExpressionAttributeValues": {
                                ":m_etype": {"S": "SIM_MONTHLY_QUOTA"},
                                ":qmonth": {"S": utc_month},
                                ":now_iso": {"S": clean_now},
                                ":m_ttl": {"N": str(monthly_ttl_epoch)},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                                ":max_m_cyc": {"N": str(max(1, int(max_monthly_cycles)))},
                                ":max_m_ai": {"N": str(max(1, int(max_monthly_ai_calls)))},
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                try:
                    lock_resp = self.client.get_item(
                        TableName=self.table_name,
                        Key=self._serialize_key(sim_active_lock_key()),
                        ConsistentRead=True,
                    )
                    lock_raw = lock_resp.get("Item")
                    if lock_raw:
                        lock_data = self._deserialize_item(lock_raw)
                        if bool(lock_data.get("locked")) and int(lock_data.get("expires_at", 0)) >= now_epoch:
                            raise IdempotencyConflictError(
                                "SIMULATION_RUN_ALREADY_ACTIVE",
                                "An autonomous simulation run is already active. Stop it before starting a new run.",
                            ) from exc
                except IdempotencyConflictError:
                    raise
                except (ClientError, BotoCoreError, RailfrostError):
                    pass
                try:
                    snap = self.get_quota_snapshot(now_utc=clean_now)
                    d = snap["daily"]
                    m = snap["monthly"]
                    if (
                        d["runs_started"] >= max(1, int(max_daily_runs))
                        or d["cycles_executed"] >= max(1, int(max_daily_cycles))
                        or d["ai_calls_used"] >= max(1, int(max_daily_ai_calls))
                        or m["cycles_executed"] >= max(1, int(max_monthly_cycles))
                        or m["ai_calls_used"] >= max(1, int(max_monthly_ai_calls))
                    ):
                        raise QuotaExceededError(
                            "CUMULATIVE_SIMULATION_QUOTA_EXCEEDED",
                            "Cumulative daily or monthly simulation/AI execution limit reached.",
                        ) from exc
                except QuotaExceededError:
                    raise
                except (ClientError, BotoCoreError, PersistenceError):
                    pass
                raise IdempotencyConflictError(
                    "SIMULATION_RUN_ALREADY_ACTIVE",
                    "An autonomous simulation run is already active or blocked by lock state.",
                ) from exc
            raise PersistenceError(
                "SIMULATION_CREATE_FAILED",
                "Failed to initialize autonomous simulation run.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "DYNAMODB_TRANSPORT_ERROR",
                "DynamoDB connection error creating simulation run.",
            ) from exc

    def reserve_cycle_and_ai_quota(
        self,
        *,
        now_utc: str,
        max_daily_cycles: int = MAX_DAILY_SIMULATION_CYCLES,
        max_daily_ai_calls: int = MAX_DAILY_AI_CALLS,
        max_monthly_cycles: int = MAX_MONTHLY_SIMULATION_CYCLES,
        max_monthly_ai_calls: int = MAX_MONTHLY_AI_CALLS,
    ) -> dict[str, Any]:
        """Atomically reserve one cycle + AI invocation budget unit across daily & monthly counters."""
        clean_now = normalize_utc_iso8601(now_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        monthly_ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_QUOTA_MONTHLY_TTL_DAYS)
        utc_date = clean_now[:10]
        utc_month = clean_now[:7]
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(daily_quota_key(utc_date)),
                            "ConditionExpression": (
                                "attribute_not_exists(cycles_executed) OR "
                                "(cycles_executed < :max_d_cyc AND ai_calls_used < :max_d_ai)"
                            ),
                            "UpdateExpression": (
                                "SET entity_type = :d_etype, quota_date = :qdate, updated_at = :now_iso, "
                                "expires_at = :d_ttl, runs_started = if_not_exists(runs_started, :zero), "
                                "cycles_executed = if_not_exists(cycles_executed, :zero) + :one, "
                                "ai_calls_used = if_not_exists(ai_calls_used, :zero) + :one"
                            ),
                            "ExpressionAttributeValues": {
                                ":d_etype": {"S": "SIM_DAILY_QUOTA"},
                                ":qdate": {"S": utc_date},
                                ":now_iso": {"S": clean_now},
                                ":d_ttl": {"N": str(ttl_epoch)},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                                ":max_d_cyc": {"N": str(max(1, int(max_daily_cycles)))},
                                ":max_d_ai": {"N": str(max(1, int(max_daily_ai_calls)))},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(monthly_quota_key(utc_month)),
                            "ConditionExpression": (
                                "attribute_not_exists(cycles_executed) OR "
                                "(cycles_executed < :max_m_cyc AND ai_calls_used < :max_m_ai)"
                            ),
                            "UpdateExpression": (
                                "SET entity_type = :m_etype, quota_month = :qmonth, updated_at = :now_iso, "
                                "expires_at = :m_ttl, runs_started = if_not_exists(runs_started, :zero), "
                                "cycles_executed = if_not_exists(cycles_executed, :zero) + :one, "
                                "ai_calls_used = if_not_exists(ai_calls_used, :zero) + :one"
                            ),
                            "ExpressionAttributeValues": {
                                ":m_etype": {"S": "SIM_MONTHLY_QUOTA"},
                                ":qmonth": {"S": utc_month},
                                ":now_iso": {"S": clean_now},
                                ":m_ttl": {"N": str(monthly_ttl_epoch)},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                                ":max_m_cyc": {"N": str(max(1, int(max_monthly_cycles)))},
                                ":max_m_ai": {"N": str(max(1, int(max_monthly_ai_calls)))},
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                raise QuotaExceededError(
                    "CUMULATIVE_AI_QUOTA_EXCEEDED",
                    "Configured daily or monthly cumulative cycle/AI limit reached; stopping execution safely.",
                ) from exc
            raise PersistenceError("QUOTA_RESERVE_FAILED", "Failed to reserve cumulative cycle quota.") from exc
        except BotoCoreError as exc:
            raise PersistenceError("DYNAMODB_TRANSPORT_ERROR", "DynamoDB error reserving cycle quota.") from exc
        return self.get_quota_snapshot(now_utc=clean_now)

    def halt_simulation_on_quota(
        self,
        *,
        run_id: str,
        started_at: str,
        reason_code: str,
        now_utc: str,
    ) -> None:
        """Safely terminate active run and release SIM_LOCK when cumulative AI limits are reached."""
        clean_now = normalize_utc_iso8601(now_utc)
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_run_meta_key(run_id)),
                            "ConditionExpression": "attribute_exists(PK)",
                            "UpdateExpression": (
                                "SET stop_requested = :true, #state = :aborted, "
                                "halt_reason_code = :reason, updated_at = :now, persisted_at = :now, "
                                "state_version = if_not_exists(state_version, :zero) + :one"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                ":true": {"BOOL": True},
                                ":aborted": {"S": SimulationRunState.ABORTED.value},
                                ":reason": {"S": reason_code},
                                ":now": {"S": clean_now},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_index_key(started_at, run_id)),
                            "UpdateExpression": "SET #state = :aborted, updated_at = :now",
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                ":aborted": {"S": SimulationRunState.ABORTED.value},
                                ":now": {"S": clean_now},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_active_lock_key()),
                            "UpdateExpression": "SET locked = :false, released_at = :now",
                            "ExpressionAttributeValues": {
                                ":false": {"BOOL": False},
                                ":now": {"S": clean_now},
                            },
                        }
                    },
                ]
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("SIMULATION_QUOTA_HALT_FAILED", "Failed halting simulation on quota.") from exc

    def atomic_persist_cycle_results(
        self,
        *,
        run_id: str,
        cycle_index: int,
        started_at: str,
        occurred_at: str,
        plan: Mapping[str, Any],
        baseline: Mapping[str, Any],
        sagemaker_forecast: Mapping[str, Any],
        candidate_comparison: Mapping[str, Any],
        bedrock_analysis: Mapping[str, Any],
        passenger_projection: Mapping[str, Any],
        covered_template_ids: list[str],
        finished_run: bool,
        final_state: SimulationRunState,
        playbook_entry: Mapping[str, Any] | None = None,
        expected_state_version: int = 1,
        expected_lifecycle_state: SimulationRunState = SimulationRunState.RUNNING,
        expected_stop_requested: bool = False,
        pending_next_dispatch: Mapping[str, Any] | None = None,
    ) -> None:
        """Atomically persist all 10 cycle items + fingerprint + optional playbook + outbox dispatch."""
        clean_ts = normalize_utc_iso8601(occurred_at)
        ttl_epoch = compute_ttl_epoch(clean_ts, DYNAMODB_TTL_DAYS)
        fp = str(plan["incident_fingerprint"])

        cycle_meta = {
            **sim_cycle_artifact_key(run_id, cycle_index, "META"),
            "entity_type": "SIM_CYCLE_META",
            "run_id": run_id,
            "cycle_index": cycle_index,
            "state_version": expected_state_version + 1,
            "occurred_at": clean_ts,
            "persisted_at": clean_ts,
            "template_id": plan["template_id"],
            "incident_fingerprint": fp,
            "alert_gate_decision": baseline["engines"]["alert_gate"]["result"]["decision"],
            "sagemaker_status": sagemaker_forecast.get("status"),
            "bedrock_director_source": bedrock_analysis.get("director_source"),
            "improvement_validated": bool(candidate_comparison.get("improvement_validated")),
            "passenger_safe_view": dict(passenger_projection),
            "pending_next_dispatch": dict(pending_next_dispatch) if pending_next_dispatch is not None else None,
            "expires_at": ttl_epoch,
        }
        state_item = {
            **sim_cycle_artifact_key(run_id, cycle_index, "STATE"),
            "entity_type": "SIM_CYCLE_STATE",
            "run_id": run_id,
            "cycle_index": cycle_index,
            "occurred_at": clean_ts,
            "plan": dict(plan),
            "trains": list(baseline["trains"]),
            "platforms": list(baseline["platforms"]),
            "passenger_summary": dict(baseline["passenger_summary"]),
            "cohort_outcomes": list(baseline["cohort_outcomes"]),
            "expires_at": ttl_epoch,
        }

        transact_items: list[dict[str, Any]] = [
            {"Put": {"TableName": self.table_name, "Item": self._serialize_item(cycle_meta)}},
            {"Put": {"TableName": self.table_name, "Item": self._serialize_item(state_item)}},
        ]

        for eng_key in ("fogcast", "fogbridge", "platformflow", "journeyguard", "alert_gate"):
            eng_payload = dict(baseline["engines"][eng_key])
            eng_item = {
                **sim_cycle_artifact_key(run_id, cycle_index, f"ENGINE#{eng_key.upper()}"),
                "entity_type": "SIM_CYCLE_ENGINE",
                "run_id": run_id,
                "cycle_index": cycle_index,
                "occurred_at": clean_ts,
                **eng_payload,
                "expires_at": ttl_epoch,
            }
            transact_items.append({"Put": {"TableName": self.table_name, "Item": self._serialize_item(eng_item)}})

        ml_item = {
            **sim_cycle_artifact_key(run_id, cycle_index, "ML#SAGEMAKER"),
            "entity_type": "SIM_CYCLE_ML",
            "run_id": run_id,
            "cycle_index": cycle_index,
            "occurred_at": clean_ts,
            **dict(sagemaker_forecast),
            "expires_at": ttl_epoch,
        }
        ai_item = {
            **sim_cycle_artifact_key(run_id, cycle_index, "AI#BEDROCK"),
            "entity_type": "SIM_CYCLE_AI",
            "run_id": run_id,
            "cycle_index": cycle_index,
            "occurred_at": clean_ts,
            **dict(bedrock_analysis),
            "expires_at": ttl_epoch,
        }
        comp_item = {
            **sim_cycle_artifact_key(run_id, cycle_index, "IMPROVEMENT#COMPARISON"),
            "entity_type": "SIM_CYCLE_COMPARISON",
            "run_id": run_id,
            "cycle_index": cycle_index,
            "occurred_at": clean_ts,
            **dict(candidate_comparison),
            "expires_at": ttl_epoch,
        }
        fp_item = {
            **incident_fingerprint_key(fp),
            "entity_type": "INCIDENT_FINGERPRINT",
            "incident_fingerprint": fp,
            "template_id": plan["template_id"],
            "last_run_id": run_id,
            "last_cycle_index": cycle_index,
            "last_observed_at": clean_ts,
            "expires_at": ttl_epoch,
        }
        transact_items.extend(
            [
                {"Put": {"TableName": self.table_name, "Item": self._serialize_item(ml_item)}},
                {"Put": {"TableName": self.table_name, "Item": self._serialize_item(ai_item)}},
                {"Put": {"TableName": self.table_name, "Item": self._serialize_item(comp_item)}},
                {"Put": {"TableName": self.table_name, "Item": self._serialize_item(fp_item)}},
            ]
        )

        if playbook_entry is not None:
            pb_item = {
                **validated_playbook_key(str(playbook_entry["playbook_id"])),
                "entity_type": "VALIDATED_PLAYBOOK",
                **dict(playbook_entry),
                "expires_at": ttl_epoch,
            }
            transact_items.append({"Put": {"TableName": self.table_name, "Item": self._serialize_item(pb_item)}})

        next_plan = bedrock_analysis.get("next_cycle_plan")
        transact_items.append(
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": self._serialize_key(sim_run_meta_key(run_id)),
                    "ConditionExpression": (
                        "attribute_exists(PK) AND (attribute_not_exists(current_cycle) OR current_cycle = :expected_prev) "
                        "AND (attribute_not_exists(state_version) OR state_version = :expected_sv) "
                        "AND #state = :expected_state "
                        "AND (attribute_not_exists(stop_requested) OR stop_requested = :expected_stop)"
                    ),
                    "UpdateExpression": (
                        "SET #state = :st, current_cycle = :cyc, updated_at = :now, persisted_at = :now, "
                        "state_version = if_not_exists(state_version, :zero) + :one, "
                        "covered_template_ids = :cov, pending_next_plan = :nxt, "
                        "latest_passenger_view = :pax_view, pending_next_dispatch = :pending_disp"
                    ),
                    "ExpressionAttributeNames": {"#state": "state"},
                    "ExpressionAttributeValues": {
                        k: self._serializer.serialize(v)
                        for k, v in _to_dynamo_python(
                            {
                                ":st": final_state.value,
                                ":cyc": cycle_index,
                                ":expected_prev": cycle_index - 1,
                                ":expected_sv": expected_state_version,
                                ":expected_state": expected_lifecycle_state.value,
                                ":expected_stop": expected_stop_requested,
                                ":zero": 0,
                                ":one": 1,
                                ":now": clean_ts,
                                ":cov": covered_template_ids,
                                ":nxt": next_plan,
                                ":pax_view": dict(passenger_projection),
                                ":pending_disp": dict(pending_next_dispatch) if pending_next_dispatch is not None else None,
                            }
                        ).items()
                    },
                }
            }
        )
        transact_items.append(
            {
                "Update": {
                    "TableName": self.table_name,
                    "Key": self._serialize_key(sim_index_key(started_at, run_id)),
                    "UpdateExpression": (
                        "SET #state = :st, current_cycle = :cyc, updated_at = :now, persisted_at = :now, "
                        "state_version = if_not_exists(state_version, :zero) + :one"
                    ),
                    "ExpressionAttributeNames": {"#state": "state"},
                    "ExpressionAttributeValues": {
                        ":st": self._serializer.serialize(final_state.value),
                        ":cyc": self._serializer.serialize(cycle_index),
                        ":now": self._serializer.serialize(clean_ts),
                        ":zero": {"N": "0"},
                        ":one": {"N": "1"},
                    },
                }
            }
        )

        if finished_run:
            transact_items.append(
                {
                    "Update": {
                        "TableName": self.table_name,
                        "Key": self._serialize_key(sim_active_lock_key()),
                        "UpdateExpression": "SET locked = :false, released_at = :now",
                        "ExpressionAttributeValues": {
                            ":false": {"BOOL": False},
                            ":now": {"S": clean_ts},
                        },
                    }
                }
            )

        try:
            self.client.transact_write_items(TransactItems=transact_items)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                raise IdempotencyConflictError(
                    "OUT_OF_ORDER_OR_STALE_CYCLE",
                    f"Cycle {cycle_index} rejected because run state already progressed.",
                ) from exc
            raise PersistenceError(
                "SIMULATION_CYCLE_PERSIST_FAILED",
                "Failed atomic cycle persistence transaction.",
            ) from exc
        except BotoCoreError as exc:
            raise PersistenceError(
                "SIMULATION_CYCLE_PERSIST_FAILED",
                "Failed atomic cycle persistence transaction.",
            ) from exc

    def update_next_cycle_dispatch_status(
        self,
        *,
        run_id: str,
        expected_state_version: int,
        pending_dispatch: Mapping[str, Any],
        dispatch_status: str,
        now_utc: str,
    ) -> None:
        """Persist outbox dispatch completion/cancellation conditioned on state_version and event identity."""
        clean_now = normalize_utc_iso8601(now_utc)
        expected_eid = str(pending_dispatch.get("cycle_event_id") or "")
        updated_dispatch = {
            **dict(pending_dispatch),
            "dispatch_status": dispatch_status,
            "dispatched_at": clean_now,
        }
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_run_meta_key(run_id)),
                ConditionExpression=(
                    "attribute_exists(PK) AND state_version = :expected_sv "
                    "AND pending_next_dispatch.cycle_event_id = :expected_eid"
                ),
                UpdateExpression="SET pending_next_dispatch = :disp, persisted_at = :now",
                ExpressionAttributeValues={
                    k: self._serializer.serialize(v)
                    for k, v in _to_dynamo_python(
                        {
                            ":expected_sv": expected_state_version,
                            ":expected_eid": expected_eid,
                            ":disp": updated_dispatch,
                            ":now": clean_now,
                        }
                    ).items()
                },
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException":
                raise IdempotencyConflictError(
                    "DISPATCH_STATE_CONFLICT",
                    "Pending dispatch identity or state_version changed before dispatch status update.",
                ) from exc
            raise PersistenceError("SIMULATION_DISPATCH_UPDATE_FAILED", "Failed to update dispatch status.") from exc
        except BotoCoreError as exc:
            raise PersistenceError("SIMULATION_DISPATCH_UPDATE_FAILED", "DynamoDB error updating dispatch status.") from exc

    def request_stop_simulation(self, *, run_id: str, now_utc: str) -> dict[str, Any]:
        clean_now = normalize_utc_iso8601(now_utc)
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_run_meta_key(run_id)),
                ConditionExpression="attribute_exists(PK)",
                UpdateExpression=(
                    "SET stop_requested = :true, #state = :aborted, updated_at = :now, persisted_at = :now, "
                    "state_version = if_not_exists(state_version, :zero) + :one, "
                    "pending_next_dispatch = :null_disp"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":true": {"BOOL": True},
                    ":aborted": {"S": SimulationRunState.ABORTED.value},
                    ":now": {"S": clean_now},
                    ":zero": {"N": "0"},
                    ":one": {"N": "1"},
                    ":null_disp": {"NULL": True},
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_active_lock_key()),
                UpdateExpression="SET locked = :false, released_at = :now",
                ExpressionAttributeValues={":false": {"BOOL": False}, ":now": {"S": clean_now}},
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ResourceNotFoundError("SIMULATION_NOT_FOUND", f"Run '{run_id}' does not exist.") from exc
            raise PersistenceError("SIMULATION_STOP_FAILED", "Failed to stop simulation run.") from exc
        return self.get_simulation_run_meta(run_id)

    def pause_simulation_run(self, *, run_id: str, now_utc: str) -> dict[str, Any]:
        """Pause a RUNNING simulation without releasing SIM_LOCK or losing current_cycle."""
        clean_now = normalize_utc_iso8601(now_utc)
        meta = self.get_simulation_run_meta(run_id)
        if meta.get("state") != SimulationRunState.RUNNING.value:
            raise IdempotencyConflictError(
                "SIMULATION_NOT_RUNNING",
                f"Cannot pause simulation in state '{meta.get('state')}'.",
            )
        try:
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_run_meta_key(run_id)),
                ConditionExpression="attribute_exists(PK) AND #state = :running",
                UpdateExpression=(
                    "SET #state = :paused, paused_at = :now, updated_at = :now, persisted_at = :now, "
                    "state_version = if_not_exists(state_version, :zero) + :one"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":running": {"S": SimulationRunState.RUNNING.value},
                    ":paused": {"S": SimulationRunState.PAUSED.value},
                    ":now": {"S": clean_now},
                    ":zero": {"N": "0"},
                    ":one": {"N": "1"},
                },
            )
            self.client.update_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_index_key(str(meta["started_at"]), run_id)),
                UpdateExpression="SET #state = :paused, updated_at = :now",
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":paused": {"S": SimulationRunState.PAUSED.value},
                    ":now": {"S": clean_now},
                },
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise IdempotencyConflictError(
                    "SIMULATION_NOT_RUNNING",
                    "Simulation state changed before pause could be committed.",
                ) from exc
            raise PersistenceError("SIMULATION_PAUSE_FAILED", "Failed to pause simulation run.") from exc
        return self.get_simulation_run_meta(run_id)

    def resume_simulation_run(self, *, run_id: str, now_utc: str) -> dict[str, Any]:
        """Atomically transition PAUSED -> RUNNING and persist durable pending outbox dispatch."""
        clean_now = normalize_utc_iso8601(now_utc)
        meta = self.get_simulation_run_meta(run_id)
        current_state = str(meta.get("state") or "")
        if current_state == SimulationRunState.RUNNING.value:
            pending = meta.get("pending_next_dispatch")
            if (
                isinstance(pending, Mapping)
                and pending.get("dispatch_status") == "PENDING"
                and not bool(meta.get("stop_requested"))
            ):
                return meta
        if current_state != SimulationRunState.PAUSED.value:
            raise IdempotencyConflictError(
                "SIMULATION_NOT_PAUSED",
                f"Cannot resume simulation in state '{meta.get('state')}'.",
            )
        current_cycle = int(meta.get("current_cycle", 0))
        max_cycles = int(meta.get("max_cycles", 6))
        if current_cycle >= max_cycles:
            raise IdempotencyConflictError(
                "SIMULATION_MAX_CYCLES_REACHED",
                "Simulation already completed its maximum configured cycles.",
            )
        current_sv = int(meta.get("state_version", 1))
        next_sv = current_sv + 1
        next_cycle = current_cycle + 1
        digest = hashlib.sha256(
            f"{run_id}:resume:{next_cycle}:{next_sv}".encode("utf-8")
        ).hexdigest()[:16]
        next_event_id = f"cyc_{digest}"
        pending_dispatch = {
            "cycle_event_id": next_event_id,
            "eventId": next_event_id,
            "run_id": run_id,
            "runId": run_id,
            "cycle_index": next_cycle,
            "cycleNumber": next_cycle,
            "stateVersion": next_sv,
            "expected_state_version": next_sv,
            "delay_seconds": 0,
            "eventType": "SimulationRunResumed",
            "schemaVersion": "3.1.0",
            "occurredAt": clean_now,
            "dispatch_status": "PENDING",
        }
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_run_meta_key(run_id)),
                            "ConditionExpression": (
                                "attribute_exists(PK) AND #state = :paused "
                                "AND (attribute_not_exists(state_version) OR state_version = :expected_sv)"
                            ),
                            "UpdateExpression": (
                                "SET #state = :running, resumed_at = :now, updated_at = :now, "
                                "persisted_at = :now, state_version = if_not_exists(state_version, :zero) + :one, "
                                "pending_next_dispatch = :disp"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                k: self._serializer.serialize(v)
                                for k, v in _to_dynamo_python(
                                    {
                                        ":paused": SimulationRunState.PAUSED.value,
                                        ":running": SimulationRunState.RUNNING.value,
                                        ":expected_sv": current_sv,
                                        ":now": clean_now,
                                        ":zero": 0,
                                        ":one": 1,
                                        ":disp": pending_dispatch,
                                    }
                                ).items()
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_index_key(str(meta["started_at"]), run_id)),
                            "UpdateExpression": (
                                "SET #state = :running, updated_at = :now, persisted_at = :now, "
                                "state_version = if_not_exists(state_version, :zero) + :one"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                ":running": {"S": SimulationRunState.RUNNING.value},
                                ":now": {"S": clean_now},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                raise IdempotencyConflictError(
                    "SIMULATION_NOT_PAUSED",
                    "Simulation state changed before resume could be committed.",
                ) from exc
            raise PersistenceError("SIMULATION_RESUME_FAILED", "Failed to resume simulation run.") from exc
        except BotoCoreError as exc:
            raise PersistenceError("SIMULATION_RESUME_FAILED", "DynamoDB error resuming simulation run.") from exc
        return self.get_simulation_run_meta(run_id)

    def recover_simulation_dlq_run(
        self,
        *,
        run_id: str,
        dlq_sk: str,
        note: str,
        recovered_by_role: str,
        now_utc: str,
    ) -> dict[str, Any]:
        """Atomically recover a RECOVERY_REQUIRED simulation run from a specific verified SIMULATION_CYCLE_DLQ item."""
        from railfrost.repositories.dynamo_keys import DLQ_INDEX_PK

        clean_now = normalize_utc_iso8601(now_utc)
        clean_sk = dlq_sk.strip()
        if not clean_sk:
            raise ContractValidationError("MISSING_DLQ_SK", "Explicit dlq_sk is required for simulation DLQ recovery.")

        meta = self.get_simulation_run_meta(run_id)
        try:
            dlq_resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key({"PK": DLQ_INDEX_PK, "SK": clean_sk}),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("DYNAMODB_READ_FAILED", "Failed to read DLQ record.") from exc
        raw_dlq = dlq_resp.get("Item")
        if raw_dlq is None:
            raise ResourceNotFoundError("DLQ_RECORD_NOT_FOUND", f"DLQ record '{clean_sk}' does not exist.")
        dlq_item = self._deserialize_item(raw_dlq)
        if dlq_item.get("entity_type") != "SIMULATION_CYCLE_DLQ" or dlq_item.get("run_id") != run_id:
            raise IdempotencyConflictError(
                "DLQ_RECORD_RUN_MISMATCH",
                "Specified DLQ record does not belong to the requested simulation run.",
            )

        current_state = str(meta.get("state") or "")
        pending = meta.get("pending_next_dispatch")
        # Idempotent replay of an interrupted SQS send for this exact dlq_sk
        if (
            current_state == SimulationRunState.RUNNING.value
            and isinstance(pending, Mapping)
            and pending.get("dispatch_status") == "PENDING"
            and pending.get("recovered_from_dlq_sk") == clean_sk
            and not bool(meta.get("stop_requested"))
        ):
            return meta

        if dlq_item.get("recovery_status") != "PENDING_OPERATOR_ACTION":
            raise IdempotencyConflictError(
                "DLQ_ALREADY_RESOLVED",
                f"DLQ record '{clean_sk}' is already in status '{dlq_item.get('recovery_status')}'.",
            )
        if current_state != SimulationRunState.RECOVERY_REQUIRED.value or bool(meta.get("stop_requested")):
            raise IdempotencyConflictError(
                "SIMULATION_NOT_RECOVERY_REQUIRED",
                f"Simulation run must be in RECOVERY_REQUIRED state for DLQ recovery (current='{current_state}').",
            )
        current_cycle = int(meta.get("current_cycle", 0))
        max_cycles = int(meta.get("max_cycles", 6))
        dlq_cycle = int(dlq_item.get("cycle_index", 0))
        if dlq_cycle != current_cycle + 1 or current_cycle >= max_cycles:
            raise IdempotencyConflictError(
                "DLQ_CYCLE_MISMATCH",
                f"DLQ cycle {dlq_cycle} does not match expected next cycle {current_cycle + 1}.",
            )

        current_sv = int(meta.get("state_version", 1))
        next_sv = current_sv + 1
        next_cycle = current_cycle + 1
        failed_eid = str(dlq_item.get("cycle_event_id") or "")
        digest = hashlib.sha256(
            f"{run_id}:dlq_recover:{next_cycle}:{next_sv}:{clean_sk}".encode("utf-8")
        ).hexdigest()[:16]
        next_event_id = f"cyc_{digest}"
        pending_dispatch = {
            "cycle_event_id": next_event_id,
            "eventId": next_event_id,
            "run_id": run_id,
            "runId": run_id,
            "cycle_index": next_cycle,
            "cycleNumber": next_cycle,
            "stateVersion": next_sv,
            "expected_state_version": next_sv,
            "delay_seconds": 0,
            "eventType": "SimulationCycleDlqRecovered",
            "schemaVersion": "3.1.0",
            "occurredAt": clean_now,
            "dispatch_status": "PENDING",
            "recovered_from_dlq_sk": clean_sk,
            "recovered_from_event_id": failed_eid,
            "recovered_from_cycle": dlq_cycle,
        }
        try:
            self.client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_run_meta_key(run_id)),
                            "ConditionExpression": (
                                "attribute_exists(PK) AND #state = :rec_req "
                                "AND (attribute_not_exists(state_version) OR state_version = :expected_sv)"
                            ),
                            "UpdateExpression": (
                                "SET #state = :running, recovered_at = :now, updated_at = :now, "
                                "persisted_at = :now, state_version = if_not_exists(state_version, :zero) + :one, "
                                "pending_next_dispatch = :disp, recovered_from_event_id = :failed_eid, "
                                "recovered_from_cycle = :failed_cyc, recovered_by_role = :role, "
                                "recovery_note = :note"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                k: self._serializer.serialize(v)
                                for k, v in _to_dynamo_python(
                                    {
                                        ":rec_req": SimulationRunState.RECOVERY_REQUIRED.value,
                                        ":running": SimulationRunState.RUNNING.value,
                                        ":expected_sv": current_sv,
                                        ":now": clean_now,
                                        ":zero": 0,
                                        ":one": 1,
                                        ":disp": pending_dispatch,
                                        ":failed_eid": failed_eid,
                                        ":failed_cyc": dlq_cycle,
                                        ":role": recovered_by_role,
                                        ":note": note[:500],
                                    }
                                ).items()
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key(sim_index_key(str(meta["started_at"]), run_id)),
                            "UpdateExpression": (
                                "SET #state = :running, updated_at = :now, persisted_at = :now, "
                                "state_version = if_not_exists(state_version, :zero) + :one"
                            ),
                            "ExpressionAttributeNames": {"#state": "state"},
                            "ExpressionAttributeValues": {
                                ":running": {"S": SimulationRunState.RUNNING.value},
                                ":now": {"S": clean_now},
                                ":zero": {"N": "0"},
                                ":one": {"N": "1"},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self.table_name,
                            "Key": self._serialize_key({"PK": DLQ_INDEX_PK, "SK": clean_sk}),
                            "ConditionExpression": "attribute_exists(PK) AND recovery_status = :pending_act",
                            "UpdateExpression": (
                                "SET recovery_status = :rst, manual_recovery_required = :false, "
                                "recovered_at = :now, recovered_by_role = :role, recovery_note = :note, "
                                "recovery_event_id = :rec_eid"
                            ),
                            "ExpressionAttributeValues": {
                                ":pending_act": {"S": "PENDING_OPERATOR_ACTION"},
                                ":rst": {"S": "RECOVERED_RESUMED"},
                                ":false": {"BOOL": False},
                                ":now": {"S": clean_now},
                                ":role": {"S": recovered_by_role},
                                ":note": {"S": note[:500]},
                                ":rec_eid": {"S": next_event_id},
                            },
                        }
                    },
                ]
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"ConditionalCheckFailedException", "TransactionCanceledException"}:
                raise IdempotencyConflictError(
                    "SIMULATION_STATE_CONFLICT",
                    "Simulation or DLQ record state changed before recovery could be committed.",
                ) from exc
            raise PersistenceError("SIMULATION_DLQ_RECOVERY_FAILED", "Failed to recover simulation run from DLQ.") from exc
        except BotoCoreError as exc:
            raise PersistenceError("SIMULATION_DLQ_RECOVERY_FAILED", "DynamoDB error recovering simulation from DLQ.") from exc

        return self.get_simulation_run_meta(run_id)

    def mark_simulation_dlq_records_resolved(
        self,
        *,
        run_id: str,
        recovery_status: str,
        note: str,
        recovered_by_role: str,
        now_utc: str,
        dlq_sk: str | None = None,
    ) -> int:
        """Audit-mark matching SIMULATION_CYCLE_DLQ archive entries for a simulation run."""
        from railfrost.repositories.dynamo_keys import DLQ_INDEX_PK

        clean_now = normalize_utc_iso8601(now_utc)
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": DLQ_INDEX_PK}},
                ScanIndexForward=False,
                Limit=50,
            )
        except (ClientError, BotoCoreError):
            return 0
        updated_count = 0
        for raw_item in resp.get("Items", []):
            item = self._deserialize_item(raw_item)
            if item.get("entity_type") != "SIMULATION_CYCLE_DLQ" or item.get("run_id") != run_id:
                continue
            if dlq_sk and item.get("SK") != dlq_sk:
                continue
            try:
                self.client.update_item(
                    TableName=self.table_name,
                    Key=self._serialize_key({"PK": DLQ_INDEX_PK, "SK": str(item["SK"])}),
                    ConditionExpression="attribute_exists(PK)",
                    UpdateExpression=(
                        "SET recovery_status = :rst, manual_recovery_required = :false, "
                        "recovered_at = :now, recovered_by_role = :role, recovery_note = :note"
                    ),
                    ExpressionAttributeValues={
                        ":rst": {"S": recovery_status},
                        ":false": {"BOOL": False},
                        ":now": {"S": clean_now},
                        ":role": {"S": recovered_by_role},
                        ":note": {"S": note[:500]},
                    },
                )
                updated_count += 1
            except (ClientError, BotoCoreError):
                continue
        return updated_count

    def get_simulation_run_meta(self, run_id: str) -> dict[str, Any]:
        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(sim_run_meta_key(run_id)),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("DYNAMODB_READ_FAILED", "Failed to read simulation META.") from exc
        raw = resp.get("Item")
        if raw is None:
            raise ResourceNotFoundError("SIMULATION_NOT_FOUND", f"Simulation run '{run_id}' not found.")
        return self._deserialize_item(raw)

    def get_simulation_run_bundle(self, run_id: str) -> dict[str, Any]:
        pk = sim_run_meta_key(run_id)["PK"]
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": pk}},
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("DYNAMODB_QUERY_FAILED", "Failed to query simulation bundle.") from exc
        items = [self._deserialize_item(it) for it in resp.get("Items", [])]
        if not items:
            raise ResourceNotFoundError("SIMULATION_NOT_FOUND", f"Simulation run '{run_id}' not found.")
        meta = next((it for it in items if it.get("SK") == "META"), None)
        if meta is None:
            raise ResourceNotFoundError("SIMULATION_NOT_FOUND", f"Simulation run '{run_id}' lacks META.")
        cycles: dict[int, dict[str, Any]] = {}
        for it in items:
            sk = str(it.get("SK", ""))
            if not sk.startswith("CYCLE#"):
                continue
            parts = sk.split("#", 2)
            cyc_num = int(parts[1])
            suffix = parts[2]
            cycles.setdefault(cyc_num, {})[suffix] = it
        ordered_cycles = [
            {"cycle_index": num, "artifacts": cycles[num]} for num in sorted(cycles.keys())
        ]
        return {"meta": meta, "cycles": ordered_cycles}

    def list_simulation_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": SIMULATION_INDEX_PK}},
                ScanIndexForward=False,
                Limit=max(1, min(limit, 50)),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError("DYNAMODB_QUERY_FAILED", "Failed to list simulations.") from exc
        return [self._deserialize_item(it) for it in resp.get("Items", [])]

    def list_validated_playbooks(self, *, limit: int = 25) -> list[dict[str, Any]]:
        try:
            resp = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": VALIDATED_PLAYBOOK_PK}},
                ScanIndexForward=False,
                Limit=max(1, min(limit, 50)),
            )
        except (ClientError, BotoCoreError):
            return []
        return [self._deserialize_item(it) for it in resp.get("Items", [])]

    # ------------------------------------------------------------------
    # Passenger Identity Isolation
    # ------------------------------------------------------------------
    def save_passenger_journey_selection(
        self,
        *,
        passenger_sub: str,
        journey_id: str,
        trip_instance_id: str,
        service_id: str,
        service_date: str,
        source_id: str,
        board_stop_id: str,
        board_stop_sequence: int,
        alight_stop_id: str,
        alight_stop_sequence: int,
        selected_at_utc: str,
    ) -> dict[str, Any]:
        """Persist one selected scheduled trip leg in the authenticated passenger partition."""
        clean_now = normalize_utc_iso8601(selected_at_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)
        item = {
            **passenger_journey_key(passenger_sub, journey_id),
            "entity_type": "PASSENGER_JOURNEY",
            "journey_id": journey_id,
            "passenger_sub": passenger_sub.strip(),
            "trip_instance_id": trip_instance_id,
            "service_id": service_id,
            "service_date": service_date,
            "board_stop_id": board_stop_id,
            "board_stop_sequence": board_stop_sequence,
            "alight_stop_id": alight_stop_id,
            "alight_stop_sequence": alight_stop_sequence,
            "schedule_status": "SCHEDULED",
            "realtime_status": "UNAVAILABLE",
            "selected_at_utc": clean_now,
            "expires_at": ttl_epoch,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_WRITE_FAILED", "Failed to save passenger journey selection."
            ) from exc
        self._upsert_passenger_journey_index(
            passenger_sub=item["passenger_sub"],
            journey_id=item["journey_id"],
            legs=[
                {
                    "leg_order": 1,
                    "service_id": item["service_id"],
                    "trip_instance_id": item["trip_instance_id"],
                    "board_stop_id": item["board_stop_id"],
                    "alight_stop_id": item["alight_stop_id"],
                }
            ],
            connections=[],
            updated_at=clean_now,
        )
        return item

    def save_passenger_journey_itinerary(
        self,
        *,
        passenger_sub: str,
        journey_id: str,
        legs: list[Mapping[str, Any]],
        connections: list[Mapping[str, Any]],
        selected_at_utc: str,
    ) -> dict[str, Any]:
        """Atomically save passenger-owned journey metadata, legs and connections."""
        if not isinstance(legs, list) or not 1 <= len(legs) <= 25:
            raise ValueError("A journey must contain between 1 and 25 legs.")
        if not isinstance(connections, list) or len(connections) != len(legs) - 1:
            raise ValueError("A journey needs exactly one connection between adjacent legs.")

        clean_journey_id = validate_opaque_id(journey_id, "journey_id")
        journey_key = passenger_journey_key(passenger_sub, clean_journey_id)
        clean_sub = passenger_sub.strip()
        clean_now = normalize_utc_iso8601(selected_at_utc)
        ttl_epoch = compute_ttl_epoch(clean_now, DYNAMODB_TTL_DAYS)

        normalized_legs: list[dict[str, Any]] = []
        seen_leg_ids: set[str] = set()

        required_fields = (
            "leg_id", "trip_instance_id", "service_id", "service_date",
            "source_id", "board_stop_id", "board_stop_sequence",
            "alight_stop_id", "alight_stop_sequence",
        )

        for order, raw in enumerate(legs, 1):
            if not isinstance(raw, Mapping):
                raise ValueError("Each journey leg must be an object.")

            missing = [field for field in required_fields if field not in raw]
            if missing:
                raise ValueError(f"Journey leg {order} is missing fields: {missing}")

            leg_id = validate_opaque_id(str(raw["leg_id"]), "leg_id")
            if leg_id in seen_leg_ids:
                raise ValueError("Journey leg IDs must be unique.")
            seen_leg_ids.add(leg_id)

            service_date = str(raw["service_date"])
            if date.fromisoformat(service_date).isoformat() != service_date:
                raise ValueError("service_date must use YYYY-MM-DD.")

            board_seq = raw["board_stop_sequence"]
            alight_seq = raw["alight_stop_sequence"]
            if (
                isinstance(board_seq, bool) or not isinstance(board_seq, int)
                or board_seq < 1
                or isinstance(alight_seq, bool) or not isinstance(alight_seq, int)
                or alight_seq <= board_seq
            ):
                raise ValueError("Journey leg stop sequences must be positive and ordered.")

            board_stop = validate_opaque_id(str(raw["board_stop_id"]), "board_stop_id")
            alight_stop = validate_opaque_id(str(raw["alight_stop_id"]), "alight_stop_id")
            if board_stop == alight_stop:
                raise ValueError("Boarding and alighting stops must differ.")

            normalized_legs.append({
                "leg_id": leg_id,
                "journey_id": clean_journey_id,
                "leg_order": order,
                "trip_instance_id": validate_opaque_id(
                    str(raw["trip_instance_id"]), "trip_instance_id"
                ),
                "service_id": validate_opaque_id(str(raw["service_id"]), "service_id"),
                "service_date": service_date,
                "source_id": validate_opaque_id(str(raw["source_id"]), "source_id"),
                "board_stop_id": board_stop,
                "board_stop_sequence": board_seq,
                "alight_stop_id": alight_stop,
                "alight_stop_sequence": alight_seq,
                "schedule_status": "SCHEDULED",
                "realtime_status": "UNAVAILABLE",
                "selected_at_utc": clean_now,
                "expires_at": ttl_epoch,
            })

        normalized_connections: list[dict[str, Any]] = []
        seen_connection_ids: set[str] = set()

        for order, raw in enumerate(connections, 1):
            if not isinstance(raw, Mapping):
                raise ValueError("Each journey connection must be an object.")

            expected_from = normalized_legs[order - 1]["leg_id"]
            expected_to = normalized_legs[order]["leg_id"]

            connection_id = validate_opaque_id(
                str(raw.get("connection_id", "")), "connection_id"
            )
            if connection_id in seen_connection_ids:
                raise ValueError("Journey connection IDs must be unique.")
            seen_connection_ids.add(connection_id)

            if (
                raw.get("from_leg_id") != expected_from
                or raw.get("to_leg_id") != expected_to
            ):
                raise ValueError("A connection must link adjacent ordered legs.")

            minimum = raw.get("minimum_transfer_minutes", "UNKNOWN")
            available = raw.get("available_transfer_minutes")
            minimum_is_valid = minimum == "UNKNOWN" or (
                not isinstance(minimum, bool)
                and isinstance(minimum, int)
                and minimum >= 0
            )
            available_is_valid = available is None or (
                not isinstance(available, bool)
                and isinstance(available, int)
                and available >= 0
            )
            if not minimum_is_valid or not available_is_valid:
                raise ValueError("Transfer minutes must be non-negative integers or UNKNOWN.")

            status = str(raw.get("status") or "UNKNOWN")
            if status not in {
                "VERIFIED", "UNVERIFIED", "UNKNOWN", "STALE",
                "UNAVAILABLE", "REVIEW_REQUIRED", "NOT_APPLICABLE",
            }:
                raise ValueError("Unsupported journey connection status.")

            policy_status = str(raw.get("policy_status") or "UNKNOWN")
            if policy_status not in {
                "VERIFIED", "UNVERIFIED", "UNKNOWN", "STALE",
                "UNAVAILABLE", "REVIEW_REQUIRED", "NOT_APPLICABLE",
                "SCHEDULED",
            }:
                raise ValueError("Unsupported transfer policy status.")

            connecting_departure = raw.get("connecting_departure_utc")
            policy_source_id = raw.get("policy_source_id")
            policy_source_timestamp = raw.get("policy_source_timestamp")
            reason_codes = raw.get("reason_codes", [])

            if connecting_departure is not None and not isinstance(connecting_departure, str):
                raise ValueError("Connecting departure must be a timestamp string or unknown.")
            if policy_source_id is not None and not isinstance(policy_source_id, str):
                raise ValueError("Transfer policy source ID must be a string.")
            if policy_source_timestamp is not None and not isinstance(policy_source_timestamp, str):
                raise ValueError("Transfer policy source timestamp must be a string.")
            if not isinstance(reason_codes, list) or any(
                not isinstance(code, str) for code in reason_codes
            ):
                raise ValueError("Transfer reason codes must be a list of strings.")

            normalized_connections.append({
                "connection_id": connection_id,
                "journey_id": clean_journey_id,
                "connection_order": order,
                "from_leg_id": expected_from,
                "to_leg_id": expected_to,
                "minimum_transfer_minutes": minimum,
                "available_transfer_minutes": available,
                "status": status,
                "policy_status": policy_status,
                "connecting_departure_utc": connecting_departure,
                "policy_source_id": policy_source_id,
                "policy_source_timestamp": policy_source_timestamp,
                "reason_codes": reason_codes,
                "expires_at": ttl_epoch,
            })

        first = normalized_legs[0]
        header = {
            **journey_key,
            "entity_type": "PASSENGER_JOURNEY",
            "journey_schema_version": 2,
            "journey_id": clean_journey_id,
            "passenger_sub": clean_sub,
            "status": "SELECTED",
            "created_at_utc": clean_now,
            "selected_at_utc": clean_now,
            "schedule_version": str(
                legs[0].get("schedule_version") or first["source_id"]
            ),
            "trip_instance_id": first["trip_instance_id"],
            "service_id": first["service_id"],
            "service_date": first["service_date"],
            "source_id": first["source_id"],
            "board_stop_id": first["board_stop_id"],
            "board_stop_sequence": first["board_stop_sequence"],
            "alight_stop_id": first["alight_stop_id"],
            "alight_stop_sequence": first["alight_stop_sequence"],
            "schedule_status": "SCHEDULED",
            "realtime_status": "UNAVAILABLE",
            "leg_count": len(normalized_legs),
            "connection_count": len(normalized_connections),
            "trip_instance_ids": [
                leg["trip_instance_id"] for leg in normalized_legs
            ],
            "expires_at": ttl_epoch,
        }

        leg_items = [
            {
                **passenger_journey_leg_key(
                    clean_sub, clean_journey_id, leg["leg_order"]
                ),
                "entity_type": "PASSENGER_JOURNEY_LEG",
                **leg,
            }
            for leg in normalized_legs
        ]

        connection_items = [
            {
                **passenger_journey_connection_key(
                    clean_sub, clean_journey_id, item["connection_order"]
                ),
                "entity_type": "PASSENGER_JOURNEY_CONNECTION",
                **item,
            }
            for item in normalized_connections
        ]

        records = [header, *leg_items, *connection_items]
        if len(records) > 100:
            raise ValueError("Journey exceeds the DynamoDB transaction item limit.")

        transaction = [
            {
                "Put": {
                    "TableName": self.table_name,
                    "Item": self._serialize_item(item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            }
            for item in records
        ]

        try:
            self.client.transact_write_items(TransactItems=transaction)
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "PASSENGER_JOURNEY_TRANSACTION_FAILED",
                "Could not atomically persist the passenger journey.",
            ) from exc

        self._upsert_passenger_journey_index(
            passenger_sub=clean_sub,
            journey_id=clean_journey_id,
            legs=normalized_legs,
            connections=normalized_connections,
            updated_at=clean_now,
        )
        return self._assemble_passenger_journey(header, records)

    def _upsert_passenger_journey_index(
        self,
        *,
        passenger_sub: str,
        journey_id: str,
        legs: list[Mapping[str, Any]],
        connections: list[Mapping[str, Any]],
        updated_at: str,
    ) -> None:
        """Maintain a GetItem-readable server-side index of saved journeys (no Scan/Query)."""
        from railfrost.repositories.dynamo_keys import passenger_journey_index_key

        idx_key = passenger_journey_index_key()
        existing_entries: dict[str, Any] = {}
        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(idx_key),
                ConsistentRead=True,
            )
            raw = resp.get("Item")
            if raw:
                deser = self._deserialize_item(raw)
                if isinstance(deser.get("entries"), dict):
                    existing_entries = dict(deser["entries"])
        except (ClientError, BotoCoreError):
            existing_entries = {}

        service_ids = sorted(
            {str(leg.get("service_id") or "").strip() for leg in legs if leg.get("service_id")}
        )
        stop_ids = sorted(
            {
                str(s).strip()
                for leg in legs
                for s in (leg.get("board_stop_id"), leg.get("alight_stop_id"))
                if s
            }
            | {
                str(c.get("transfer_station_id") or "").strip()
                for c in connections
                if c.get("transfer_station_id")
            }
        )
        compact_legs = [
            {
                "leg_order": int(leg.get("leg_order", idx + 1)),
                "service_id": str(leg.get("service_id") or ""),
                "trip_instance_id": str(leg.get("trip_instance_id") or ""),
                "board_stop_id": str(leg.get("board_stop_id") or ""),
                "alight_stop_id": str(leg.get("alight_stop_id") or ""),
            }
            for idx, leg in enumerate(legs)
        ]
        existing_entries[f"{passenger_sub}#{journey_id}"] = {
            "passenger_sub": passenger_sub,
            "journey_id": journey_id,
            "service_ids": service_ids,
            "stop_ids": stop_ids,
            "legs": compact_legs,
            "updated_at": updated_at,
        }
        index_item = {
            **idx_key,
            "entity_type": "PASSENGER_JOURNEY_INDEX",
            "updated_at": updated_at,
            "entries": existing_entries,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(index_item),
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_WRITE_FAILED",
                "Failed to update passenger journey index.",
            ) from exc

    def list_indexed_passenger_journeys(self) -> list[dict[str, Any]]:
        """Read the server-side saved journey index via GetItem (Worker IAM compliant)."""
        from railfrost.repositories.dynamo_keys import passenger_journey_index_key

        idx_key = passenger_journey_index_key()
        try:
            resp = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(idx_key),
                ConsistentRead=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_READ_FAILED",
                "Failed to read passenger journey index.",
            ) from exc
        raw = resp.get("Item")
        if not raw:
            return []
        deser = self._deserialize_item(raw)
        entries = deser.get("entries")
        if not isinstance(entries, dict):
            return []
        return [
            dict(v)
            for v in entries.values()
            if isinstance(v, dict) and v.get("passenger_sub") and v.get("journey_id")
        ]

    def list_passenger_notifications(self, *, passenger_sub: str) -> list[dict[str, Any]]:
        """List persisted PASSENGER_NOTIFICATION items strictly in passenger_sub partition."""
        key = passenger_journey_key(passenger_sub, "query")
        try:
            response = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": key["PK"]}},
                ScanIndexForward=False,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED", "Failed to load passenger notifications."
            ) from exc

        items = [self._deserialize_item(raw) for raw in response.get("Items", [])]
        return [
            item
            for item in items
            if item.get("entity_type") == "PASSENGER_NOTIFICATION"
            and item.get("passenger_sub") == passenger_sub.strip()
        ]

    @staticmethod
    def _assemble_passenger_journey(
        header: dict[str, Any], partition_items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Reconstruct ordered legs and connections within one passenger partition."""
        journey_id = header.get("journey_id")

        legs = sorted(
            (
                item for item in partition_items
                if item.get("entity_type") == "PASSENGER_JOURNEY_LEG"
                and item.get("journey_id") == journey_id
            ),
            key=lambda item: int(item.get("leg_order", 0)),
        )
        connections = sorted(
            (
                item for item in partition_items
                if item.get("entity_type") == "PASSENGER_JOURNEY_CONNECTION"
                and item.get("journey_id") == journey_id
            ),
            key=lambda item: int(item.get("connection_order", 0)),
        )

        # Keep existing single-leg records readable without migrating or deleting them.
        if not legs and header.get("trip_instance_id"):
            fields = (
                "trip_instance_id", "service_id", "service_date", "source_id",
                "board_stop_id", "board_stop_sequence", "alight_stop_id",
                "alight_stop_sequence", "schedule_status", "realtime_status",
            )
            legacy_leg = {field: header[field] for field in fields if field in header}
            legacy_leg.update({"leg_order": 1, "legacy_record": True})
            legs = [legacy_leg]

        result = dict(header)
        result["legs"] = legs
        result["connections"] = connections
        return result


    def persist_passenger_notifications_idempotent(
        self,
        *,
        passenger_sub: str,
        journey_id: str,
        scenario_id: str,
        cycle_id: str,
        decision: str,
        occurred_at: str,
        affected_legs: list[dict[str, object]],
        reason: str = "",
        message: str = "",
        evidence_refs: list[str] | None = None,
    ) -> dict[str, object]:
        if decision == "SUPPRESS":
            return {"persisted": False, "status": "SUPPRESSED", "reason": "SUPPRESS_POLICY"}
        import hashlib
        from botocore.exceptions import ClientError
        from railfrost.repositories.dynamo_keys import passenger_notification_key

        digest = hashlib.sha256(
            f"{passenger_sub}|{journey_id}|{scenario_id}|{cycle_id}|{decision}".encode("utf-8")
        ).hexdigest()[:32]
        key = passenger_notification_key(passenger_sub, digest)
        item = {
            **key,
            "entity_type": "PASSENGER_NOTIFICATION",
            "notification_id": f"notif-{digest[:16]}",
            "passenger_sub": passenger_sub,
            "journey_id": journey_id,
            "scenario_id": scenario_id,
            "cycle_id": cycle_id,
            "decision": decision,
            "reason": reason,
            "message": message,
            "evidence_refs": list(evidence_refs or []),
            "affected_legs": affected_legs,
            "status": "AVAILABLE_IN_PORTAL",
            "delivery_channel": "IN_APP_ONLY",
            "created_at": occurred_at,
            "updated_at": occurred_at,
        }
        try:
            self.client.put_item(
                TableName=self.table_name,
                Item=self._serialize_item(item),
                ConditionExpression="attribute_not_exists(PK)",
            )
            return {"persisted": True, "duplicate": False, "notification_id": item["notification_id"], "status": "AVAILABLE_IN_PORTAL"}
        except ClientError as exc:
            code = (exc.response or {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException":
                return {"persisted": False, "duplicate": True, "notification_id": item["notification_id"], "status": "AVAILABLE_IN_PORTAL"}
            raise

    def list_passenger_journeys(self, *, passenger_sub: str) -> list[dict[str, Any]]:
        """List and reconstruct journeys in only the authenticated passenger partition."""
        key = passenger_journey_key(passenger_sub, "query")
        try:
            response = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": key["PK"]}},
                ScanIndexForward=False,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_QUERY_FAILED", "Failed to load passenger journeys."
            ) from exc

        items = [
            self._deserialize_item(raw)
            for raw in response.get("Items", [])
        ]
        return [
            self._assemble_passenger_journey(item, items)
            for item in items
            if item.get("entity_type") == "PASSENGER_JOURNEY"
            and item.get("journey_id")
            and item.get("trip_instance_id")
        ]


    def get_passenger_journey(
        self, *, passenger_sub: str, journey_id: str
    ) -> dict[str, Any] | None:
        """Read and reconstruct a journey from the verified passenger partition."""
        key = passenger_journey_key(passenger_sub, journey_id)
        try:
            response = self.client.get_item(
                TableName=self.table_name,
                Key=self._serialize_key(key),
                ConsistentRead=True,
            )
            raw = response.get("Item")
            if raw is None:
                return None

            header = self._deserialize_item(raw)
            if (
                header.get("entity_type") != "PASSENGER_JOURNEY"
                or not header.get("trip_instance_id")
            ):
                return None

            partition = self.client.query(
                TableName=self.table_name,
                KeyConditionExpression="PK = :pk",
                ExpressionAttributeValues={":pk": {"S": key["PK"]}},
                ScanIndexForward=True,
            )
        except (ClientError, BotoCoreError) as exc:
            raise PersistenceError(
                "DYNAMODB_READ_FAILED", "Failed to load passenger journey."
            ) from exc

        items = [
            self._deserialize_item(item)
            for item in partition.get("Items", [])
        ]
        return self._assemble_passenger_journey(header, items)
