from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any

from railfrost.network.models import InterchangeConnection


def _unresolved(
    status: str,
    reason: str,
    interchange: InterchangeConnection | None,
    timing_evidence_ref: str | None,
) -> dict[str, Any]:
    return {
        "status": status,
        "risk_band": "UNKNOWN",
        "available_transfer_minutes": None,
        "conservative_transfer_minutes": None,
        "minimum_transfer_minutes": (
            interchange.minimum_transfer_minutes
            if interchange is not None else None
        ),
        "transfer_margin_minutes": None,
        "walking_path_status": (
            interchange.walking_path_status
            if interchange is not None else "UNAVAILABLE"
        ),
        "interchange_evidence_ref": (
            interchange.evidence_ref if interchange is not None else None
        ),
        "timing_evidence_ref": timing_evidence_ref,
        "reason_codes": [reason],
    }


def _parse_aware_utc(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None

    try:
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None

    return parsed.astimezone(timezone.utc)


def _valid_uncertainty(value: int | float | None) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
        and value >= 0
    )


def assess_interchange_connection(
    interchange: InterchangeConnection | None,
    *,
    predicted_arrival_utc: str | None,
    connecting_departure_utc: str | None,
    arrival_uncertainty_minutes: int | float | None,
    departure_uncertainty_minutes: int | float | None,
    timing_status: str = "UNKNOWN",
    freshness_status: str = "UNKNOWN",
    timing_evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Assess a connection conservatively using verified path and timing evidence.

    A VERIFIED result means the required evidence is present and current.
    The separate risk_band describes the calculated transfer margin; VERIFIED
    does not itself mean that a connection is SAFE.
    """
    if interchange is None:
        return _unresolved(
            "UNAVAILABLE", "INTERCHANGE_NOT_FOUND", None, timing_evidence_ref
        )

    if interchange.walking_path_status != "VERIFIED":
        path_status = interchange.walking_path_status
        mapped_status = (
            path_status
            if path_status in {
                "UNVERIFIED", "UNKNOWN", "STALE", "UNAVAILABLE",
                "REVIEW_REQUIRED", "NOT_APPLICABLE",
            }
            else "UNKNOWN"
        )
        return _unresolved(
            mapped_status,
            "WALKING_PATH_NOT_VERIFIED",
            interchange,
            timing_evidence_ref,
        )

    if timing_status != "VERIFIED":
        mapped_status = (
            timing_status
            if timing_status in {
                "UNVERIFIED", "UNKNOWN", "STALE", "UNAVAILABLE",
                "REVIEW_REQUIRED", "NOT_APPLICABLE",
            }
            else "UNKNOWN"
        )
        return _unresolved(
            mapped_status,
            "TIMING_NOT_VERIFIED",
            interchange,
            timing_evidence_ref,
        )

    if freshness_status != "FRESH":
        mapped_status = (
            freshness_status
            if freshness_status in {"STALE", "UNAVAILABLE", "REVIEW_REQUIRED"}
            else "UNKNOWN"
        )
        return _unresolved(
            mapped_status,
            "TIMING_NOT_FRESH",
            interchange,
            timing_evidence_ref,
        )

    if not isinstance(timing_evidence_ref, str) or not timing_evidence_ref.strip():
        return _unresolved(
            "UNKNOWN",
            "TIMING_EVIDENCE_MISSING",
            interchange,
            timing_evidence_ref,
        )

    arrival = _parse_aware_utc(predicted_arrival_utc)
    departure = _parse_aware_utc(connecting_departure_utc)
    if arrival is None or departure is None:
        return _unresolved(
            "UNKNOWN",
            "MISSING_OR_INVALID_TIME",
            interchange,
            timing_evidence_ref,
        )

    if not _valid_uncertainty(arrival_uncertainty_minutes) or not _valid_uncertainty(
        departure_uncertainty_minutes
    ):
        return _unresolved(
            "UNKNOWN",
            "TIMING_UNCERTAINTY_MISSING_OR_INVALID",
            interchange,
            timing_evidence_ref,
        )

    available_minutes = (
        departure - arrival
    ).total_seconds() / 60.0

    conservative_minutes = (
        available_minutes
        - float(arrival_uncertainty_minutes)
        - float(departure_uncertainty_minutes)
    )

    margin_minutes = (
        conservative_minutes - interchange.minimum_transfer_minutes
    )

    available_minutes = round(available_minutes, 2)
    conservative_minutes = round(conservative_minutes, 2)
    margin_minutes = round(margin_minutes, 2)

    if margin_minutes >= 15:
        risk_band = "SAFE"
    elif margin_minutes >= 0:
        risk_band = "TIGHT"
    else:
        risk_band = "AT_RISK"

    return {
        "status": "VERIFIED",
        "risk_band": risk_band,
        "available_transfer_minutes": available_minutes,
        "conservative_transfer_minutes": conservative_minutes,
        "minimum_transfer_minutes": interchange.minimum_transfer_minutes,
        "transfer_margin_minutes": margin_minutes,
        "arrival_uncertainty_minutes": float(arrival_uncertainty_minutes),
        "departure_uncertainty_minutes": float(departure_uncertainty_minutes),
        "walking_path_status": interchange.walking_path_status,
        "walking_distance_meters": interchange.walking_distance_meters,
        "interchange_evidence_ref": interchange.evidence_ref,
        "timing_evidence_ref": timing_evidence_ref.strip(),
        "reason_codes": [],
    }


def resolve_synthetic_transfer_policy(
    services_document: dict[str, Any],
    *,
    from_service_id: str,
    to_service_id: str,
    transfer_station_id: str,
    service_date: str | None = None,
) -> dict[str, Any]:
    """Resolve only the exact server-owned synthetic default transfer policy.

    This returns SCHEDULED policy evidence, never a VERIFIED feasibility claim.
    """
    policy = services_document.get("default_transfer_policy")
    if not isinstance(policy, dict):
        return {
            "status": "UNKNOWN",
            "reason_codes": ["SYNTHETIC_TRANSFER_POLICY_MISSING"],
        }

    if services_document.get("data_mode") not in {"DEMO_DATA", "SYNTHETIC"}:
        return {
            "status": "UNAVAILABLE",
            "reason_codes": ["NON_SYNTHETIC_TRANSFER_POLICY_FORBIDDEN"],
        }

    expected = (
        policy.get("from_service_id"),
        policy.get("to_service_id"),
        policy.get("transfer_station_id"),
    )
    requested = (
        from_service_id,
        to_service_id,
        transfer_station_id,
    )
    if expected != requested:
        return {
            "status": "UNKNOWN",
            "reason_codes": ["NO_MATCHING_SYNTHETIC_TRANSFER_POLICY"],
        }

    minimum = policy.get("minimum_transfer_minutes")
    departure = policy.get("connecting_departure_utc")
    source_id = policy.get("source_id") or services_document.get("source_id")
    source_timestamp = (
        policy.get("source_timestamp")
        or services_document.get("source_timestamp")
    )

    departure_dt = _parse_aware_utc(departure)
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, int)
        or minimum < 0
        or departure_dt is None
        or not isinstance(source_id, str)
        or not source_id.strip()
        or not source_id.upper().startswith(("SYNTHETIC_", "DEMO-"))
        or _parse_aware_utc(source_timestamp) is None
    ):
        return {
            "status": "UNKNOWN",
            "reason_codes": ["SYNTHETIC_TRANSFER_POLICY_INVALID"],
        }

    if service_date is not None and (
        not isinstance(service_date, str)
        or departure_dt.date().isoformat() != service_date
    ):
        return {
            "status": "UNKNOWN",
            "reason_codes": ["TRANSFER_POLICY_SERVICE_DATE_MISMATCH"],
        }

    return {
        "status": "SCHEDULED",
        "policy_status": "SCHEDULED",
        "minimum_transfer_minutes": minimum,
        "connecting_departure_utc": departure,
        "source_id": source_id,
        "source_timestamp": source_timestamp,
        "data_mode": "SYNTHETIC",
        "feasibility_status": "UNKNOWN",
        "reason_codes": ["PREDICTED_ARRIVAL_NOT_AVAILABLE"],
    }
