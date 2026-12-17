"""Unit tests for canonical JSON serialization and SHA-256 input_hash determinism."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

BACKEND_SRC = Path(__file__).resolve().parents[3] / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.domain.exceptions import ContractValidationError  # noqa: E402
from railfrost.provenance.hashing import compute_scenario_input_hash  # noqa: E402


class HashingDeterminismTests(unittest.TestCase):
    def test_input_hash_is_order_invariant_and_version_sensitive(self) -> None:
        inputs_a = {"b": 2, "a": {"y": 10, "x": 5}, "arr": [1, 2.0]}
        inputs_b = {"a": {"x": 5, "y": 10}, "arr": [1, 2], "b": 2}

        hash_a = compute_scenario_input_hash(inputs_a, "demo-corridor-v1", "2.0.0")
        hash_b = compute_scenario_input_hash(inputs_b, "demo-corridor-v1", "2.0.0")
        self.assertEqual(hash_a, hash_b)
        self.assertEqual(len(hash_a), 64)

        hash_diff_bundle = compute_scenario_input_hash(inputs_a, "demo-corridor-v1", "2.0.1")
        hash_diff_dataset = compute_scenario_input_hash(inputs_a, "demo-corridor-v2", "2.0.0")
        self.assertNotEqual(hash_a, hash_diff_bundle)
        self.assertNotEqual(hash_a, hash_diff_dataset)

    def test_rejects_non_finite_float_values(self) -> None:
        with self.assertRaises(ContractValidationError):
            compute_scenario_input_hash({"delay": float("nan")}, "demo-corridor-v1", "2.0.0")


if __name__ == "__main__":
    unittest.main()
