"""Canonical provenance envelope and per-output attribution contracts."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from railfrost.domain.constants import (
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    SCHEMA_VERSION,
    UNKNOWN_VALUE,
    DataMode,
    FreshnessStatus,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.provenance.freshness import normalize_utc_iso8601

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _require_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(
            "MISSING_REQUIRED_FIELD",
            f"Field '{field_name}' must be a non-empty string.",
        )
    return value.strip()


@dataclass(frozen=True, slots=True)
class ProvenanceEnvelope:
    """Standard provenance envelope required on every API response and engine result."""

    data_mode: DataMode
    dataset_version: str
    engine_bundle_version: str
    generated_at: str
    input_hash: str
    freshness_status: FreshnessStatus
    limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.data_mode, DataMode):
            object.__setattr__(self, "data_mode", DataMode(self.data_mode))
        if not isinstance(self.freshness_status, FreshnessStatus):
            object.__setattr__(
                self, "freshness_status", FreshnessStatus(self.freshness_status)
            )

        object.__setattr__(
            self,
            "dataset_version",
            _require_non_empty(self.dataset_version, "dataset_version"),
        )
        object.__setattr__(
            self,
            "engine_bundle_version",
            _require_non_empty(self.engine_bundle_version, "engine_bundle_version"),
        )
        object.__setattr__(
            self,
            "generated_at",
            normalize_utc_iso8601(self.generated_at),
        )

        clean_hash = _require_non_empty(self.input_hash, "input_hash").lower()
        if not _SHA256_RE.fullmatch(clean_hash):
            raise ContractValidationError(
                "INVALID_INPUT_HASH",
                "input_hash must be a 64-character lowercase SHA-256 hex digest.",
            )
        object.__setattr__(self, "input_hash", clean_hash)

        if not isinstance(self.limitations, tuple):
            object.__setattr__(self, "limitations", tuple(self.limitations))
        if not self.limitations:
            raise ContractValidationError(
                "MISSING_LIMITATIONS",
                "limitations must explicitly declare at least one limitation.",
            )
        cleaned_limits = tuple(
            _require_non_empty(item, "limitations[]") for item in self.limitations
        )
        object.__setattr__(self, "limitations", cleaned_limits)

    @classmethod
    def build(
        cls,
        *,
        data_mode: DataMode,
        generated_at: str,
        input_hash: str,
        freshness_status: FreshnessStatus,
        limitations: tuple[str, ...] | list[str],
        dataset_version: str = DATASET_VERSION,
        engine_bundle_version: str = ENGINE_BUNDLE_VERSION,
    ) -> ProvenanceEnvelope:
        """Construct a validated ProvenanceEnvelope with default locked versions."""
        return cls(
            data_mode=data_mode,
            dataset_version=dataset_version,
            engine_bundle_version=engine_bundle_version,
            generated_at=generated_at,
            input_hash=input_hash,
            freshness_status=freshness_status,
            limitations=tuple(limitations),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize into canonical JSON-compatible dictionary."""
        return {
            "data_mode": self.data_mode.value,
            "dataset_version": self.dataset_version,
            "engine_bundle_version": self.engine_bundle_version,
            "generated_at": self.generated_at,
            "input_hash": self.input_hash,
            "freshness_status": self.freshness_status.value,
            "limitations": list(self.limitations),
        }


@dataclass(frozen=True, slots=True)
class OutputAttribution:
    """Per-output source, schema, engine, and rule traceability metadata."""

    source_id: str
    source_timestamp: str | None
    schema_version: str
    engine_version: str
    rule_id: str

    def __post_init__(self) -> None:
        clean_source_id = (
            self.source_id.strip() if isinstance(self.source_id, str) else ""
        )
        object.__setattr__(
            self, "source_id", clean_source_id if clean_source_id else UNKNOWN_VALUE
        )
        if self.source_timestamp is not None:
            ts_str = self.source_timestamp.strip()
            if not ts_str or ts_str.upper() == UNKNOWN_VALUE:
                object.__setattr__(self, "source_timestamp", None)
            else:
                object.__setattr__(
                    self, "source_timestamp", normalize_utc_iso8601(ts_str)
                )
        object.__setattr__(
            self,
            "schema_version",
            _require_non_empty(self.schema_version, "schema_version"),
        )
        object.__setattr__(
            self,
            "engine_version",
            _require_non_empty(self.engine_version, "engine_version"),
        )
        object.__setattr__(
            self, "rule_id", _require_non_empty(self.rule_id, "rule_id")
        )

    @classmethod
    def default(
        cls,
        *,
        source_id: str,
        source_timestamp: str | None,
        rule_id: str,
        engine_version: str = ENGINE_BUNDLE_VERSION,
        schema_version: str = SCHEMA_VERSION,
    ) -> OutputAttribution:
        """Create OutputAttribution using locked bundle/schema defaults."""
        return cls(
            source_id=source_id,
            source_timestamp=source_timestamp,
            schema_version=schema_version,
            engine_version=engine_version,
            rule_id=rule_id,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize attribution metadata."""
        return {
            "source_id": self.source_id,
            "source_timestamp": self.source_timestamp,
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "rule_id": self.rule_id,
        }
