"""EventBridge ScenarioRequested contract and idempotency key helpers."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any

from railfrost.domain.constants import (
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    SCHEMA_VERSION,
    DataMode,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.provenance.freshness import normalize_utc_iso8601
from railfrost.provenance.hashing import canonical_json_dumps
from railfrost.schemas.scenario import DisruptionSpec, ScenarioContext, validate_opaque_id

EVENT_TYPE_SCENARIO_REQUESTED = "ScenarioRequested"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_sha256_hex(value: str, field_name: str = "input_hash") -> str:
    clean = value.strip().lower() if isinstance(value, str) else ""
    if not _SHA256_RE.fullmatch(clean):
        raise ContractValidationError(
            "INVALID_INPUT_HASH",
            f"{field_name} must be a 64-character lowercase SHA-256 hex digest.",
        )
    return clean


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(
            "MISSING_REQUIRED_FIELD",
            f"Field '{field_name}' must be a non-empty string.",
        )
    return value.strip()


def build_idempotency_key(
    *,
    scenario_id: str,
    input_hash: str,
    dataset_version: str = DATASET_VERSION,
    engine_bundle_version: str = ENGINE_BUNDLE_VERSION,
) -> str:
    """Derive a stable deterministic idempotency key for Powertools / DynamoDB."""
    clean_scenario_id = validate_opaque_id(scenario_id, "scenario_id")
    payload = {
        "scenario_id": clean_scenario_id,
        "input_hash": _validate_sha256_hex(input_hash),
        "dataset_version": _require_non_empty(dataset_version, "dataset_version"),
        "engine_bundle_version": _require_non_empty(
            engine_bundle_version, "engine_bundle_version"
        ),
    }
    digest = hashlib.sha256(canonical_json_dumps(payload).encode("utf-8")).hexdigest()
    return f"idem_{digest[:32]}"


@dataclass(frozen=True, slots=True)
class ScenarioRequestedEvent:
    """EventBridge custom-bus payload contract for ScenarioRequested."""

    event_id: str
    event_type: str
    schema_version: str
    scenario_id: str
    occurred_at: str
    data_mode: DataMode
    corridor_id: str
    disruption: DisruptionSpec
    dataset_version: str
    engine_bundle_version: str
    input_hash: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "event_id", validate_opaque_id(self.event_id, "event_id")
        )
        if self.event_type != EVENT_TYPE_SCENARIO_REQUESTED:
            raise ContractValidationError(
                "INVALID_EVENT_TYPE",
                f"event_type must equal '{EVENT_TYPE_SCENARIO_REQUESTED}'.",
            )
        object.__setattr__(
            self, "schema_version", _require_non_empty(self.schema_version, "schema_version")
        )
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        object.__setattr__(self, "occurred_at", normalize_utc_iso8601(self.occurred_at))
        if not isinstance(self.data_mode, DataMode):
            object.__setattr__(self, "data_mode", DataMode(self.data_mode))
        object.__setattr__(
            self, "corridor_id", validate_opaque_id(self.corridor_id, "corridor_id")
        )
        if not isinstance(self.disruption, DisruptionSpec):
            raise ContractValidationError(
                "INVALID_DISRUPTION",
                "disruption must be a DisruptionSpec instance.",
            )
        object.__setattr__(
            self, "dataset_version", _require_non_empty(self.dataset_version, "dataset_version")
        )
        object.__setattr__(
            self,
            "engine_bundle_version",
            _require_non_empty(self.engine_bundle_version, "engine_bundle_version"),
        )
        object.__setattr__(
            self, "input_hash", _validate_sha256_hex(self.input_hash)
        )

    @classmethod
    def from_scenario_context(
        cls,
        context: ScenarioContext,
        *,
        event_id: str,
        schema_version: str = SCHEMA_VERSION,
    ) -> ScenarioRequestedEvent:
        """Build ScenarioRequestedEvent from a validated ScenarioContext."""
        return cls(
            event_id=event_id,
            event_type=EVENT_TYPE_SCENARIO_REQUESTED,
            schema_version=schema_version,
            scenario_id=context.scenario_id,
            occurred_at=context.occurred_at,
            data_mode=context.data_mode,
            corridor_id=context.corridor_id,
            disruption=context.disruption,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            input_hash=context.input_hash,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize EventBridge detail payload."""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "schema_version": self.schema_version,
            "scenario_id": self.scenario_id,
            "occurred_at": self.occurred_at,
            "data_mode": self.data_mode.value,
            "corridor_id": self.corridor_id,
            "disruption": self.disruption.to_dict(),
            "dataset_version": self.dataset_version,
            "engine_bundle_version": self.engine_bundle_version,
            "input_hash": self.input_hash,
        }
