"""Common EngineResult and ScenarioBundleResult output contracts."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from railfrost.domain.constants import (
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    SCHEMA_VERSION,
    DataMode,
    EngineName,
    EngineStatus,
    FreshnessStatus,
    ScenarioLifecycleState,
)
from railfrost.domain.exceptions import ContractValidationError, IntegrityMismatchError
from railfrost.provenance.envelope import OutputAttribution, ProvenanceEnvelope
from railfrost.provenance.freshness import normalize_utc_iso8601
from railfrost.schemas.scenario import validate_opaque_id


@dataclass(frozen=True, slots=True)
class EngineResult:
    """Common deterministic output contract emitted by every RAILFROST engine and Alert Gate."""

    engine_name: EngineName
    engine_version: str
    status: EngineStatus
    result: dict[str, Any]
    explanation: str
    warnings: tuple[str, ...]
    limitations: tuple[str, ...]
    generated_at: str
    provenance: ProvenanceEnvelope
    attribution: OutputAttribution

    def __post_init__(self) -> None:
        if not isinstance(self.engine_name, EngineName):
            object.__setattr__(self, "engine_name", EngineName(self.engine_name))
        if not isinstance(self.status, EngineStatus):
            object.__setattr__(self, "status", EngineStatus(self.status))
        if not isinstance(self.engine_version, str) or not self.engine_version.strip():
            raise ContractValidationError(
                "INVALID_VERSION_METADATA",
                "engine_version must be a non-empty string.",
            )
        object.__setattr__(self, "engine_version", self.engine_version.strip())

        if not isinstance(self.result, Mapping):
            raise ContractValidationError(
                "INVALID_ENGINE_RESULT",
                "result must be a JSON-serializable mapping.",
            )
        object.__setattr__(self, "result", deepcopy(dict(self.result)))

        if not isinstance(self.explanation, str) or not self.explanation.strip():
            raise ContractValidationError(
                "MISSING_EXPLANATION",
                "EngineResult must include a non-empty human-readable explanation.",
            )
        object.__setattr__(self, "explanation", self.explanation.strip())

        object.__setattr__(self, "warnings", tuple(str(w).strip() for w in self.warnings if str(w).strip()))
        cleaned_limits = tuple(
            str(item).strip() for item in self.limitations if str(item).strip()
        )
        if not cleaned_limits:
            raise ContractValidationError(
                "MISSING_LIMITATIONS",
                "EngineResult must declare at least one limitation.",
            )
        object.__setattr__(self, "limitations", cleaned_limits)

        normalized_generated = normalize_utc_iso8601(self.generated_at)
        object.__setattr__(self, "generated_at", normalized_generated)

        if self.provenance.generated_at != normalized_generated:
            raise ContractValidationError(
                "PROVENANCE_TIMESTAMP_MISMATCH",
                "EngineResult.generated_at must match ProvenanceEnvelope.generated_at.",
            )
        if self.provenance.limitations != cleaned_limits:
            raise ContractValidationError(
                "PROVENANCE_LIMITATIONS_MISMATCH",
                "EngineResult.limitations must match ProvenanceEnvelope.limitations.",
            )
        if self.attribution.engine_version != self.engine_version:
            raise ContractValidationError(
                "ATTRIBUTION_VERSION_MISMATCH",
                "OutputAttribution.engine_version must match EngineResult.engine_version.",
            )

    @classmethod
    def build(
        cls,
        *,
        engine_name: EngineName,
        status: EngineStatus,
        result: dict[str, Any],
        explanation: str,
        generated_at: str,
        input_hash: str,
        freshness_status: FreshnessStatus,
        limitations: tuple[str, ...] | list[str],
        source_id: str,
        source_timestamp: str | None,
        rule_id: str,
        warnings: tuple[str, ...] | list[str] = (),
        data_mode: DataMode = DataMode.ESTIMATED_SIMULATION,
        dataset_version: str = DATASET_VERSION,
        engine_bundle_version: str = ENGINE_BUNDLE_VERSION,
        engine_version: str = ENGINE_BUNDLE_VERSION,
        schema_version: str = SCHEMA_VERSION,
    ) -> EngineResult:
        """Construct a validated EngineResult with synchronized provenance and attribution."""
        limits_tuple = tuple(limitations)
        provenance = ProvenanceEnvelope.build(
            data_mode=data_mode,
            dataset_version=dataset_version,
            engine_bundle_version=engine_bundle_version,
            generated_at=generated_at,
            input_hash=input_hash,
            freshness_status=freshness_status,
            limitations=limits_tuple,
        )
        attribution = OutputAttribution.default(
            source_id=source_id,
            source_timestamp=source_timestamp,
            rule_id=rule_id,
            engine_version=engine_version,
            schema_version=schema_version,
        )
        return cls(
            engine_name=engine_name,
            engine_version=engine_version,
            status=status,
            result=result,
            explanation=explanation,
            warnings=tuple(warnings),
            limitations=limits_tuple,
            generated_at=provenance.generated_at,
            provenance=provenance,
            attribution=attribution,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize EngineResult exposing both top-level provenance keys and nested envelope."""
        prov = self.provenance.to_dict()
        attr = self.attribution.to_dict()
        return {
            "engine_name": self.engine_name.value,
            "engine_version": self.engine_version,
            "status": self.status.value,
            "result": deepcopy(self.result),
            "explanation": self.explanation,
            "warnings": list(self.warnings),
            "limitations": list(self.limitations),
            "generated_at": self.generated_at,
            "data_mode": prov["data_mode"],
            "dataset_version": prov["dataset_version"],
            "engine_bundle_version": prov["engine_bundle_version"],
            "input_hash": prov["input_hash"],
            "freshness_status": prov["freshness_status"],
            "source_id": attr["source_id"],
            "source_timestamp": attr["source_timestamp"],
            "schema_version": attr["schema_version"],
            "rule_id": attr["rule_id"],
            "provenance": prov,
            "attribution": attr,
        }


@dataclass(frozen=True, slots=True)
class ScenarioBundleResult:
    """Complete result bundle produced by a single worker execution."""

    scenario_id: str
    state: ScenarioLifecycleState
    fogcast: EngineResult
    fogbridge: EngineResult
    platformflow: EngineResult
    journeyguard: EngineResult
    alert_gate: EngineResult
    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        if not isinstance(self.state, ScenarioLifecycleState):
            object.__setattr__(self, "state", ScenarioLifecycleState(self.state))
        if not isinstance(self.provenance, ProvenanceEnvelope):
            raise ContractValidationError(
                "INVALID_PROVENANCE",
                "ScenarioBundleResult.provenance must be a ProvenanceEnvelope.",
            )

        expected_slots: tuple[tuple[str, EngineResult, EngineName], ...] = (
            ("fogcast", self.fogcast, EngineName.FOGCAST),
            ("fogbridge", self.fogbridge, EngineName.FOGBRIDGE),
            ("platformflow", self.platformflow, EngineName.PLATFORMFLOW),
            ("journeyguard", self.journeyguard, EngineName.JOURNEYGUARD),
            ("alert_gate", self.alert_gate, EngineName.ALERT_GATE),
        )
        for slot_name, engine_result, expected_engine in expected_slots:
            if not isinstance(engine_result, EngineResult):
                raise ContractValidationError(
                    "INVALID_ENGINE_RESULT",
                    f"Slot '{slot_name}' must be an EngineResult.",
                )
            if engine_result.engine_name != expected_engine:
                raise ContractValidationError(
                    "ENGINE_SLOT_MISMATCH",
                    f"Slot '{slot_name}' expected {expected_engine.value}, got {engine_result.engine_name.value}.",
                )
            if engine_result.provenance.input_hash != self.provenance.input_hash:
                raise IntegrityMismatchError(
                    "BUNDLE_INPUT_HASH_MISMATCH",
                    f"Slot '{slot_name}' input_hash differs from bundle provenance.",
                )
            if engine_result.provenance.dataset_version != self.provenance.dataset_version:
                raise ContractValidationError(
                    "BUNDLE_VERSION_MISMATCH",
                    f"Slot '{slot_name}' dataset_version differs from bundle provenance.",
                )
            if (
                engine_result.provenance.engine_bundle_version
                != self.provenance.engine_bundle_version
            ):
                raise ContractValidationError(
                    "BUNDLE_VERSION_MISMATCH",
                    f"Slot '{slot_name}' engine_bundle_version differs from bundle provenance.",
                )

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete scenario bundle with top-level provenance fields."""
        prov = self.provenance.to_dict()
        return {
            "scenario_id": self.scenario_id,
            "state": self.state.value,
            "engines": {
                "fogcast": self.fogcast.to_dict(),
                "fogbridge": self.fogbridge.to_dict(),
                "platformflow": self.platformflow.to_dict(),
                "journeyguard": self.journeyguard.to_dict(),
            },
            "alert_gate": self.alert_gate.to_dict(),
            **prov,
            "provenance": prov,
        }
