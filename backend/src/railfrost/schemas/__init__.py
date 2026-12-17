"""Schema contract definitions for ScenarioContext and EngineResult."""

from railfrost.schemas.results import EngineResult, ScenarioBundleResult
from railfrost.schemas.scenario import (
    DisruptionSpec,
    PassengerRoutingPreferences,
    ScenarioContext,
    ServiceLegSnapshot,
    SourceFreshnessRecord,
    StationGraphReference,
    TransferRequirement,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
    assert_no_forbidden_pii,
    validate_opaque_id,
)

__all__ = [
    "DisruptionSpec",
    "EngineResult",
    "PassengerRoutingPreferences",
    "ScenarioBundleResult",
    "ScenarioContext",
    "ServiceLegSnapshot",
    "SourceFreshnessRecord",
    "StationGraphReference",
    "TransferRequirement",
    "ZoneBaselineSnapshot",
    "ZoneCapacityMetadata",
    "assert_no_forbidden_pii",
    "validate_opaque_id",
]
