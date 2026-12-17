"""DynamoDB single-table key pattern builders and TTL epoch helpers."""

from __future__ import annotations

from datetime import timedelta

from railfrost.domain.constants import DYNAMODB_TTL_DAYS, EngineName
from railfrost.domain.exceptions import ContractValidationError
from railfrost.provenance.freshness import normalize_utc_iso8601, parse_utc_iso8601
from railfrost.schemas.scenario import validate_opaque_id

POWERTOOLS_IDEMPOTENCY_PK = "EVENT#IDEMPOTENCY"
SCENARIO_INDEX_PK = "INDEX#SCENARIOS"
DLQ_INDEX_PK = "INDEX#DLQ"


def scenario_meta_key(scenario_id: str) -> dict[str, str]:
    """Return PK/SK key for Scenario metadata item."""
    clean_id = validate_opaque_id(scenario_id, "scenario_id")
    return {"PK": f"SCENARIO#{clean_id}", "SK": "META"}


def scenario_summary_key(scenario_id: str) -> dict[str, str]:
    """Return PK/SK key for Scenario summary & Alert Gate item."""
    clean_id = validate_opaque_id(scenario_id, "scenario_id")
    return {"PK": f"SCENARIO#{clean_id}", "SK": "RESULT#SUMMARY"}


def engine_result_key(scenario_id: str, engine_name: EngineName) -> dict[str, str]:
    """Return PK/SK key for an individual deterministic engine output item."""
    clean_id = validate_opaque_id(scenario_id, "scenario_id")
    engine = engine_name if isinstance(engine_name, EngineName) else EngineName(engine_name)
    return {"PK": f"SCENARIO#{clean_id}", "SK": f"ENGINE#{engine.value}"}


def event_idempotency_key(event_id: str) -> dict[str, str]:
    """Return logical PK/SK key for an EventBridge/SQS event idempotency record."""
    clean_event = validate_opaque_id(event_id, "event_id")
    return {"PK": f"EVENT#{clean_event}", "SK": "IDEMPOTENCY"}


def powertools_idempotency_key(sort_key_value: str) -> dict[str, str]:
    """Return composite PK/SK key matching Powertools DynamoDBPersistenceLayer layout."""
    if not isinstance(sort_key_value, str) or not sort_key_value.strip():
        raise ContractValidationError(
            "INVALID_IDENTIFIER",
            "Powertools idempotency sort key must be non-empty.",
        )
    return {"PK": POWERTOOLS_IDEMPOTENCY_PK, "SK": sort_key_value.strip()}


def scenario_index_key(occurred_at: str, scenario_id: str) -> dict[str, str]:
    """Return PK/SK key for zero-scan chronological operator overview queries."""
    clean_ts = normalize_utc_iso8601(occurred_at)
    clean_id = validate_opaque_id(scenario_id, "scenario_id")
    return {"PK": SCENARIO_INDEX_PK, "SK": f"{clean_ts}#{clean_id}"}


def dlq_index_key(archived_at: str, record_id: str) -> dict[str, str]:
    """Return PK/SK key for zero-scan dead-letter exhaustion audit queries."""
    clean_ts = normalize_utc_iso8601(archived_at)
    clean_record = record_id.strip()
    if not clean_record:
        raise ContractValidationError(
            "INVALID_IDENTIFIER",
            "DLQ archive record identifier must be non-empty.",
        )
    return {"PK": DLQ_INDEX_PK, "SK": f"{clean_ts}#{clean_record}"}


def api_idempotency_key(client_key: str) -> dict[str, str]:
    """Return PK/SK key for HTTP POST /v1/scenarios Idempotency-Key deduplication."""
    clean_key = validate_opaque_id(client_key, "Idempotency-Key")
    return {"PK": f"IDEMPOTENCY#API#{clean_key}", "SK": "REQUEST"}


def compute_ttl_epoch(
    reference_utc: str, ttl_days: int = DYNAMODB_TTL_DAYS
) -> int:
    """Compute Unix epoch seconds for DynamoDB expires_at asynchronous TTL attribute."""
    if isinstance(ttl_days, bool) or not isinstance(ttl_days, int) or ttl_days <= 0:
        raise ContractValidationError(
            "INVALID_TTL_DAYS",
            "ttl_days must be a positive integer.",
        )
    ref_dt = parse_utc_iso8601(reference_utc)
    expiry_dt = ref_dt + timedelta(days=ttl_days)
    return int(expiry_dt.timestamp())
