"""FOGCAST — Corridor delay propagation engine."""

from railfrost.engines.fogcast.engine import (
    ENGINE_DESCRIPTOR,
    FOGCAST_RULE_ID,
    FogcastCorridorEngine,
    evaluate,
)

__all__ = [
    "ENGINE_DESCRIPTOR",
    "FOGCAST_RULE_ID",
    "FogcastCorridorEngine",
    "evaluate",
]
