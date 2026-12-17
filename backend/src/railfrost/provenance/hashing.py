"""Canonical JSON normalization and deterministic SHA-256 input_hash computation."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any

from railfrost.domain.exceptions import ContractValidationError


def normalize_for_canonical_json(value: Any) -> Any:
    """Recursively normalize Python values for deterministic JSON hashing."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ContractValidationError(
                "NON_FINITE_NUMBER",
                "Numeric fields in canonical input cannot be NaN or Infinity.",
            )
        return int(value) if value.is_integer() else value
    if isinstance(value, Mapping):
        return {
            str(k): normalize_for_canonical_json(v)
            for k, v in sorted(value.items(), key=lambda item: str(item[0]))
        }
    if isinstance(value, (list, tuple)) or (
        isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray))
    ):
        return [normalize_for_canonical_json(item) for item in value]
    raise ContractValidationError(
        "UNSERIALIZABLE_INPUT",
        f"Unsupported type '{type(value).__name__}' in canonical input.",
    )


def canonical_json_dumps(payload: Mapping[str, Any]) -> str:
    """Serialize a mapping into canonical UTF-8 JSON with sorted keys and no whitespace."""
    normalized = normalize_for_canonical_json(payload)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def compute_scenario_input_hash(
    normalized_inputs: Mapping[str, Any],
    dataset_version: str,
    engine_bundle_version: str,
) -> str:
    """Compute SHA-256 hex digest from normalized scenario inputs and locked versions."""
    if not dataset_version.strip() or not engine_bundle_version.strip():
        raise ContractValidationError(
            "INVALID_VERSION_METADATA",
            "dataset_version and engine_bundle_version must be non-empty.",
        )

    canonical_payload = {
        "dataset_version": dataset_version.strip(),
        "engine_bundle_version": engine_bundle_version.strip(),
        "inputs": normalized_inputs,
    }
    encoded = canonical_json_dumps(canonical_payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
