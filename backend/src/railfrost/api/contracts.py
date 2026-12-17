"""HTTP API response and request contract envelopes carrying mandatory provenance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from railfrost.domain.constants import ScenarioLifecycleState
from railfrost.domain.exceptions import ContractValidationError
from railfrost.provenance.envelope import ProvenanceEnvelope
from railfrost.provenance.freshness import normalize_utc_iso8601
from railfrost.schemas.results import ScenarioBundleResult
from railfrost.schemas.scenario import validate_opaque_id


def _with_provenance(payload: dict[str, Any], provenance: ProvenanceEnvelope) -> dict[str, Any]:
    """Attach both flat provenance fields and nested provenance envelope to API payloads."""
    prov_dict = provenance.to_dict()
    return {
        **payload,
        **prov_dict,
        "provenance": prov_dict,
    }


@dataclass(frozen=True, slots=True)
class CreateScenarioResponse:
    """Response returned by POST /v1/scenarios."""

    scenario_id: str
    state: ScenarioLifecycleState
    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        if not isinstance(self.state, ScenarioLifecycleState):
            object.__setattr__(self, "state", ScenarioLifecycleState(self.state))

    def to_dict(self) -> dict[str, Any]:
        return _with_provenance(
            {
                "scenario_id": self.scenario_id,
                "state": self.state.value,
            },
            self.provenance,
        )


@dataclass(frozen=True, slots=True)
class ScenarioStatusResponse:
    """Response returned by GET /v1/scenarios/{scenarioId}."""

    scenario_id: str
    state: ScenarioLifecycleState
    provenance: ProvenanceEnvelope
    bundle: ScenarioBundleResult | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        if not isinstance(self.state, ScenarioLifecycleState):
            object.__setattr__(self, "state", ScenarioLifecycleState(self.state))

    def to_dict(self) -> dict[str, Any]:
        if self.bundle is not None:
            return self.bundle.to_dict()
        return _with_provenance(
            {
                "scenario_id": self.scenario_id,
                "state": self.state.value,
                "engines": None,
                "alert_gate": None,
            },
            self.provenance,
        )


@dataclass(frozen=True, slots=True)
class OperatorAcknowledgeResponse:
    """Response returned by POST /v1/operator/scenarios/{id}/acknowledge."""

    scenario_id: str
    acknowledged: bool
    acknowledged_at: str
    acknowledged_by_role: str
    note: str
    provenance: ProvenanceEnvelope

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "scenario_id", validate_opaque_id(self.scenario_id, "scenario_id")
        )
        object.__setattr__(
            self, "acknowledged_at", normalize_utc_iso8601(self.acknowledged_at)
        )
        if not isinstance(self.acknowledged_by_role, str) or not self.acknowledged_by_role.strip():
            raise ContractValidationError(
                "MISSING_REQUIRED_FIELD",
                "acknowledged_by_role must be a non-empty string.",
            )

    def to_dict(self) -> dict[str, Any]:
        return _with_provenance(
            {
                "scenario_id": self.scenario_id,
                "acknowledged": self.acknowledged,
                "acknowledged_at": self.acknowledged_at,
                "acknowledged_by_role": self.acknowledged_by_role.strip(),
                "note": self.note.strip(),
            },
            self.provenance,
        )


@dataclass(frozen=True, slots=True)
class PublicErrorResponse:
    """Safe public error payload exposing zero stack traces, secrets, or internal ARNs."""

    error_code: str
    message: str
    provenance: ProvenanceEnvelope | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {
                "code": self.error_code,
                "message": self.message,
            }
        }
        if self.provenance is not None:
            return _with_provenance(payload, self.provenance)
        return payload
