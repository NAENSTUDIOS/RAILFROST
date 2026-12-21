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
SIMULATION_INDEX_PK = "INDEX#SIMULATIONS"
VALIDATED_PLAYBOOK_PK = "PLAYBOOK#VALIDATED"
ACTIVE_SIM_LOCK_PK = "SIM#ACTIVE_LOCK"
OPERATOR_CODE_PK_PREFIX = "OP_AUTH#CODE#"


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


def sim_active_lock_key() -> dict[str, str]:
    """Return PK/SK key preventing overlapping autonomous simulation runs."""
    return {"PK": ACTIVE_SIM_LOCK_PK, "SK": "CURRENT"}


def sim_run_meta_key(run_id: str) -> dict[str, str]:
    """Return PK/SK key for an autonomous RAILFROST 3.0 simulation run META item."""
    clean_id = validate_opaque_id(run_id, "run_id")
    return {"PK": f"RUN#{clean_id}", "SK": "META"}


def sim_cycle_artifact_key(run_id: str, cycle_index: int, artifact_suffix: str) -> dict[str, str]:
    """Return PK/SK key for a cycle-scoped output item under RUN#<run_id>."""
    clean_id = validate_opaque_id(run_id, "run_id")
    if isinstance(cycle_index, bool) or not isinstance(cycle_index, int) or cycle_index < 1 or cycle_index > 99:
        raise ContractValidationError("INVALID_CYCLE_INDEX", "cycle_index must be 1..99.")
    clean_suffix = artifact_suffix.strip()
    if not clean_suffix:
        raise ContractValidationError("INVALID_IDENTIFIER", "artifact_suffix must be non-empty.")
    return {"PK": f"RUN#{clean_id}", "SK": f"CYCLE#{cycle_index:02d}#{clean_suffix}"}


def sim_index_key(started_at: str, run_id: str) -> dict[str, str]:
    """Return PK/SK key for chronological operator listing of simulation runs."""
    clean_ts = normalize_utc_iso8601(started_at)
    clean_id = validate_opaque_id(run_id, "run_id")
    return {"PK": SIMULATION_INDEX_PK, "SK": f"{clean_ts}#{clean_id}"}


def incident_fingerprint_key(fingerprint: str) -> dict[str, str]:
    """Return PK/SK key for deduplicated multi-incident signature evidence."""
    clean_fp = validate_opaque_id(fingerprint, "incident_fingerprint")
    return {"PK": f"FINGERPRINT#{clean_fp}", "SK": "META"}


def validated_playbook_key(playbook_id: str) -> dict[str, str]:
    """Return PK/SK key for validated historical simulation-only improvement playbooks."""
    clean_pb = validate_opaque_id(playbook_id, "playbook_id")
    return {"PK": VALIDATED_PLAYBOOK_PK, "SK": clean_pb}


def passenger_journey_key(passenger_sub: str, journey_id: str) -> dict[str, str]:
    """Return isolated per-passenger PK/SK key strictly scoped by Cognito sub."""
    clean_sub = passenger_sub.strip() if isinstance(passenger_sub, str) else ""
    if not clean_sub or "#" in clean_sub or len(clean_sub) > 128:
        raise ContractValidationError("INVALID_PASSENGER_SUB", "Invalid Cognito passenger subject.")
    clean_journey = validate_opaque_id(journey_id, "journey_id")
    return {"PK": f"PASSENGER#{clean_sub}", "SK": f"JOURNEY#{clean_journey}"}


def passenger_journey_leg_key(
    passenger_sub: str, journey_id: str, leg_order: int
) -> dict[str, str]:
    """Return a passenger-scoped key for one ordered journey leg."""
    base = passenger_journey_key(passenger_sub, journey_id)
    if isinstance(leg_order, bool) or not isinstance(leg_order, int) or not 1 <= leg_order <= 25:
        raise ContractValidationError("INVALID_LEG_ORDER", "leg_order must be 1..25.")
    return {
        "PK": base["PK"],
        "SK": f"JOURNEY#{validate_opaque_id(journey_id, 'journey_id')}#LEG#{leg_order:02d}",
    }


def passenger_journey_connection_key(
    passenger_sub: str, journey_id: str, connection_order: int
) -> dict[str, str]:
    """Return a passenger-scoped key for one ordered journey connection."""
    base = passenger_journey_key(passenger_sub, journey_id)
    if (
        isinstance(connection_order, bool)
        or not isinstance(connection_order, int)
        or not 1 <= connection_order <= 24
    ):
        raise ContractValidationError(
            "INVALID_CONNECTION_ORDER", "connection_order must be 1..24."
        )
    return {
        "PK": base["PK"],
        "SK": (
            f"JOURNEY#{validate_opaque_id(journey_id, 'journey_id')}"
            f"#CONNECTION#{connection_order:02d}"
        ),
    }


def operator_code_challenge_key(challenge_id: str = "CURRENT") -> dict[str, str]:
    """Return PK/SK key for hashed single-use 128-bit Command Center access code."""
    clean_id = validate_opaque_id(challenge_id, "challenge_id")
    return {"PK": f"{OPERATOR_CODE_PK_PREFIX}{clean_id}", "SK": "ACTIVE"}


def daily_quota_key(utc_date: str) -> dict[str, str]:
    """Return PK/SK key for cumulative daily run/cycle/AI cap enforcement (YYYY-MM-DD)."""
    clean_date = utc_date.strip() if isinstance(utc_date, str) else ""
    if len(clean_date) != 10 or clean_date[4] != "-" or clean_date[7] != "-":
        raise ContractValidationError("INVALID_QUOTA_DATE", "utc_date must be YYYY-MM-DD.")
    return {"PK": f"QUOTA#DAILY#{clean_date}", "SK": "LIMITS"}


def monthly_quota_key(utc_month: str) -> dict[str, str]:
    """Return PK/SK key for cumulative monthly cycle/AI cap enforcement (YYYY-MM)."""
    clean_month = utc_month.strip() if isinstance(utc_month, str) else ""
    if len(clean_month) != 7 or clean_month[4] != "-":
        raise ContractValidationError("INVALID_QUOTA_MONTH", "utc_month must be YYYY-MM.")
    return {"PK": f"QUOTA#MONTHLY#{clean_month}", "SK": "LIMITS"}


def passenger_notification_key(passenger_sub: str, dedupe_digest: str) -> dict[str, str]:
    base = passenger_journey_key(passenger_sub, "query")
    clean_digest = validate_opaque_id(dedupe_digest, "dedupe_digest")
    return {"PK": base["PK"], "SK": f"NOTIFICATION#{clean_digest}"}


def judge_partition_key(judge_sub: str) -> dict[str, str]:
    """Return a judge-owned partition key derived only from a validated Cognito subject."""
    clean_sub = validate_opaque_id(judge_sub, "judge_sub")
    return {"PK": f"JUDGE#{clean_sub}"}


def judge_scenario_index_key(
    judge_sub: str, occurred_at: str, scenario_id: str
) -> dict[str, str]:
    """Return a judge-scoped chronological history item key."""
    base = judge_partition_key(judge_sub)
    clean_ts = normalize_utc_iso8601(occurred_at)
    clean_id = validate_opaque_id(scenario_id, "scenario_id")
    return {"PK": base["PK"], "SK": f"SCENARIO#{clean_ts}#{clean_id}"}


def judge_api_idempotency_key(judge_sub: str, client_key: str) -> dict[str, str]:
    """Return an idempotency key scoped to one judge identity."""
    base = judge_partition_key(judge_sub)
    clean_key = validate_opaque_id(client_key, "Idempotency-Key")
    return {"PK": base["PK"], "SK": f"IDEMPOTENCY#{clean_key}"}


def judge_daily_quota_key(judge_sub: str, utc_date: str) -> dict[str, str]:
    """Return a judge-scoped daily quota item key."""
    base = judge_partition_key(judge_sub)
    clean_date = utc_date.strip() if isinstance(utc_date, str) else ""
    if len(clean_date) != 10 or clean_date[4] != "-" or clean_date[7] != "-":
        raise ContractValidationError("INVALID_QUOTA_DATE", "utc_date must be YYYY-MM-DD.")
    return {"PK": base["PK"], "SK": f"QUOTA#DAILY#{clean_date}"}


def judge_active_quota_key(judge_sub: str) -> dict[str, str]:
    """Return the judge-scoped active execution counter key."""
    base = judge_partition_key(judge_sub)
    return {"PK": base["PK"], "SK": "QUOTA#ACTIVE"}


def global_judge_daily_quota_key(utc_date: str) -> dict[str, str]:
    """Return the global daily judge execution quota key."""
    clean_date = utc_date.strip() if isinstance(utc_date, str) else ""
    if len(clean_date) != 10 or clean_date[4] != "-" or clean_date[7] != "-":
        raise ContractValidationError("INVALID_QUOTA_DATE", "utc_date must be YYYY-MM-DD.")
    return {"PK": "JUDGE#GLOBAL", "SK": f"QUOTA#DAILY#{clean_date}"}


def passenger_journey_index_key() -> dict[str, str]:
    """Return server-side index item key readable by Worker via GetItem."""
    return {"PK": "PASSENGER_JOURNEY_INDEX", "SK": "ACTIVE"}

