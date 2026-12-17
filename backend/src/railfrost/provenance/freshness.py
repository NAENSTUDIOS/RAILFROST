"""Single explicit freshness policy and UTC ISO-8601 timestamp validator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Sequence

from railfrost.domain.constants import (
    DEFAULT_MAX_FUTURE_SKEW_SECONDS,
    DEFAULT_MAX_SOURCE_AGE_SECONDS,
    UNKNOWN_VALUE,
    FreshnessStatus,
)
from railfrost.domain.exceptions import (
    ContractValidationError,
    FutureSkewError,
    TimestampValidationError,
)


def parse_utc_iso8601(value: str) -> datetime:
    """Parse and strictly validate a UTC ISO-8601 timestamp string."""
    if not isinstance(value, str) or not value.strip():
        raise TimestampValidationError(
            "INVALID_TIMESTAMP",
            "Timestamp must be a non-empty UTC ISO-8601 string.",
        )

    raw = value.strip()
    if "T" not in raw and "t" not in raw:
        raise TimestampValidationError(
            "INVALID_TIMESTAMP",
            "Timestamp must include both date and time separated by 'T'.",
        )

    normalized = f"{raw[:-1]}+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise TimestampValidationError(
            "INVALID_TIMESTAMP",
            "Timestamp is not a valid ISO-8601 datetime.",
        ) from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TimestampValidationError(
            "MISSING_UTC_OFFSET",
            "Timestamp must explicitly specify UTC ('Z' or '+00:00').",
        )

    if parsed.utcoffset() != timedelta(0):
        raise TimestampValidationError(
            "NON_UTC_TIMESTAMP",
            "Internal and API timestamps must use UTC ('Z' or '+00:00').",
        )

    return parsed.astimezone(timezone.utc)


def format_utc_iso8601(dt: datetime) -> str:
    """Normalize an aware UTC datetime into canonical '...Z' ISO-8601 format."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise TimestampValidationError(
            "MISSING_UTC_OFFSET",
            "Cannot format naive datetime without UTC offset.",
        )
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.isoformat().replace("+00:00", "Z")


def normalize_utc_iso8601(value: str) -> str:
    """Validate and normalize a UTC ISO-8601 timestamp string."""
    return format_utc_iso8601(parse_utc_iso8601(value))


def _resolve_reference_utc(reference_time: str | datetime) -> datetime:
    """Strictly resolve a string or aware UTC datetime to timezone.utc."""
    if isinstance(reference_time, str):
        return parse_utc_iso8601(reference_time)
    if not isinstance(reference_time, datetime):
        raise TimestampValidationError(
            "INVALID_TIMESTAMP",
            "reference_time must be a UTC ISO-8601 string or UTC datetime.",
        )
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise TimestampValidationError(
            "MISSING_UTC_OFFSET",
            "reference_time datetime must explicitly specify UTC offset.",
        )
    if reference_time.utcoffset() != timedelta(0):
        raise TimestampValidationError(
            "NON_UTC_TIMESTAMP",
            "reference_time datetime must use UTC offset (+00:00).",
        )
    return reference_time.astimezone(timezone.utc)


def validate_not_future_skewed(
    candidate_timestamp: str,
    reference_timestamp: str | datetime,
    max_future_skew_seconds: int = DEFAULT_MAX_FUTURE_SKEW_SECONDS,
) -> datetime:
    """Validate that candidate_timestamp does not exceed future-skew tolerance."""
    if isinstance(max_future_skew_seconds, bool) or not isinstance(
        max_future_skew_seconds, int
    ) or max_future_skew_seconds < 0:
        raise ContractValidationError(
            "INVALID_FRESHNESS_POLICY",
            "max_future_skew_seconds must be a non-negative integer.",
        )

    candidate_dt = parse_utc_iso8601(candidate_timestamp)
    reference_dt = _resolve_reference_utc(reference_timestamp)
    skew_seconds = (candidate_dt - reference_dt).total_seconds()
    if skew_seconds > max_future_skew_seconds:
        raise FutureSkewError(
            "FUTURE_SKEWED_TIMESTAMP",
            (
                f"Timestamp skew ({skew_seconds:.1f}s) exceeds allowed tolerance "
                f"({max_future_skew_seconds}s)."
            ),
        )
    return candidate_dt


@dataclass(frozen=True, slots=True)
class FreshnessPolicy:
    """Explicit freshness evaluation thresholds applied uniformly across engines."""

    max_source_age_seconds: int = DEFAULT_MAX_SOURCE_AGE_SECONDS
    max_future_skew_seconds: int = DEFAULT_MAX_FUTURE_SKEW_SECONDS

    def __post_init__(self) -> None:
        if isinstance(self.max_source_age_seconds, bool) or not isinstance(
            self.max_source_age_seconds, int
        ) or self.max_source_age_seconds < 0:
            raise ContractValidationError(
                "INVALID_FRESHNESS_POLICY",
                "max_source_age_seconds must be a non-negative integer.",
            )
        if isinstance(self.max_future_skew_seconds, bool) or not isinstance(
            self.max_future_skew_seconds, int
        ) or self.max_future_skew_seconds < 0:
            raise ContractValidationError(
                "INVALID_FRESHNESS_POLICY",
                "max_future_skew_seconds must be a non-negative integer.",
            )


@dataclass(frozen=True, slots=True)
class FreshnessEvaluation:
    """Deterministic freshness classification result for a single data source."""

    source_id: str
    source_timestamp: str | None
    freshness_status: FreshnessStatus
    age_seconds: float | None
    reason_code: str


def evaluate_source_freshness(
    source_id: str | None,
    source_timestamp: str | None,
    reference_time: str | datetime,
    policy: FreshnessPolicy | None = None,
) -> FreshnessEvaluation:
    """Evaluate FRESH, STALE, or UNKNOWN for a single source against reference_time."""
    active_policy = policy or FreshnessPolicy()

    clean_source_id = source_id.strip() if isinstance(source_id, str) else ""
    if not clean_source_id or clean_source_id.upper() == UNKNOWN_VALUE:
        return FreshnessEvaluation(
            source_id=UNKNOWN_VALUE,
            source_timestamp=None,
            freshness_status=FreshnessStatus.UNKNOWN,
            age_seconds=None,
            reason_code="MISSING_SOURCE_ID",
        )

    clean_ts = source_timestamp.strip() if isinstance(source_timestamp, str) else ""
    if not clean_ts or clean_ts.upper() == UNKNOWN_VALUE:
        return FreshnessEvaluation(
            source_id=clean_source_id,
            source_timestamp=None,
            freshness_status=FreshnessStatus.UNKNOWN,
            age_seconds=None,
            reason_code="MISSING_SOURCE_TIMESTAMP",
        )

    ref_dt = _resolve_reference_utc(reference_time)
    src_dt = validate_not_future_skewed(
        clean_ts,
        ref_dt,
        max_future_skew_seconds=active_policy.max_future_skew_seconds,
    )
    normalized_src_ts = format_utc_iso8601(src_dt)

    raw_age = (ref_dt - src_dt).total_seconds()
    age_seconds = max(0.0, raw_age)
    if age_seconds > active_policy.max_source_age_seconds:
        return FreshnessEvaluation(
            source_id=clean_source_id,
            source_timestamp=normalized_src_ts,
            freshness_status=FreshnessStatus.STALE,
            age_seconds=round(age_seconds, 3),
            reason_code="EXCEEDED_MAX_SOURCE_AGE",
        )

    return FreshnessEvaluation(
        source_id=clean_source_id,
        source_timestamp=normalized_src_ts,
        freshness_status=FreshnessStatus.FRESH,
        age_seconds=round(age_seconds, 3),
        reason_code="WITHIN_MAX_SOURCE_AGE",
    )


def aggregate_freshness(statuses: Sequence[FreshnessStatus]) -> FreshnessStatus:
    """Aggregate source freshness using conservative worst-case precedence."""
    if not statuses:
        return FreshnessStatus.UNKNOWN
    if FreshnessStatus.STALE in statuses:
        return FreshnessStatus.STALE
    if FreshnessStatus.UNKNOWN in statuses:
        return FreshnessStatus.UNKNOWN
    return FreshnessStatus.FRESH
