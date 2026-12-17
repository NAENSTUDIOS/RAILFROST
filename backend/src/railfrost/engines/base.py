"""Pure-function engine interface boundaries for Phase 2 implementation.

No AWS SDK, filesystem, network, random, or wall-clock access is allowed
inside any module under railfrost.engines.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from railfrost.domain.constants import ENGINE_BUNDLE_VERSION, EngineName
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import ScenarioContext

EXECUTION_ORDER: tuple[EngineName, ...] = (
    EngineName.FOGCAST,
    EngineName.FOGBRIDGE,
    EngineName.PLATFORMFLOW,
    EngineName.JOURNEYGUARD,
    EngineName.ALERT_GATE,
)


@dataclass(frozen=True, slots=True)
class EngineDescriptor:
    """Declarative metadata for a deterministic RAILFROST module."""

    engine_name: EngineName
    engine_version: str
    rule_id: str
    implemented: bool


class FogcastEngine(Protocol):
    """Step 1: Pure deterministic corridor delay propagation contract."""

    descriptor: EngineDescriptor

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        propagation_factor: float = 0.85,
        recovery_allowance_minutes: float = 4.0,
        hard_delay_cap_minutes: float = 240.0,
        min_dwell_minutes: int = 2,
        generated_at: str | None = None,
    ) -> EngineResult: ...


class FogbridgeEngine(Protocol):
    """Step 2: Pure deterministic transfer connection risk contract."""

    descriptor: EngineDescriptor

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        generated_at: str | None = None,
    ) -> EngineResult: ...


class PlatformflowEngine(Protocol):
    """Step 3: Pure deterministic station-zone pressure contract."""

    descriptor: EngineDescriptor

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        window_minutes: int = 15,
        window_start_utc: str | None = None,
        generated_at: str | None = None,
    ) -> EngineResult: ...


class JourneyguardEngine(Protocol):
    """Step 4: Pure deterministic accessibility-aware station routing contract."""

    descriptor: EngineDescriptor

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        station_graph: Mapping[str, Any],
        platformflow_result: EngineResult,
        origin_node_id: str,
        destination_node_id: str,
        generated_at: str | None = None,
    ) -> EngineResult: ...


class AlertGateEvaluator(Protocol):
    """Step 5: Pure deterministic passenger-information eligibility policy contract."""

    descriptor: EngineDescriptor

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        fogbridge_result: EngineResult,
        platformflow_result: EngineResult,
        journeyguard_result: EngineResult,
        sns_transport_enabled: bool = False,
        generated_at: str | None = None,
    ) -> EngineResult: ...


def build_engine_descriptor(
    engine_name: EngineName, rule_id: str, *, implemented: bool = True
) -> EngineDescriptor:
    """Construct a descriptor recording locked bundle metadata and implementation state."""
    return EngineDescriptor(
        engine_name=engine_name,
        engine_version=ENGINE_BUNDLE_VERSION,
        rule_id=rule_id,
        implemented=implemented,
    )


def build_phase2_pending_descriptor(
    engine_name: EngineName, rule_id: str
) -> EngineDescriptor:
    """Backwards-compatible helper for pending descriptors."""
    return build_engine_descriptor(engine_name, rule_id, implemented=False)
