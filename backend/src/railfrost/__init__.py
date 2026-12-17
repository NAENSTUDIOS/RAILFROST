"""RAILFROST v2.0 core package."""

from railfrost.domain.constants import (
    DATASET_VERSION,
    ENGINE_BUNDLE_VERSION,
    SCHEMA_VERSION,
)

__all__ = [
    "DATASET_VERSION",
    "ENGINE_BUNDLE_VERSION",
    "SCHEMA_VERSION",
]
__version__ = ENGINE_BUNDLE_VERSION
