"""Offline Phase 1 validation runner using Python 3.12 standard library only."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
BACKEND_TESTS = REPO_ROOT / "backend" / "tests"
DATASET_DIR = REPO_ROOT / "datasets" / "demo-corridor-v1"

if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from railfrost.domain.constants import DATASET_VERSION, ENGINE_BUNDLE_VERSION, FORBIDDEN_PII_KEYS  # noqa: E402
from railfrost.schemas.scenario import assert_no_forbidden_pii  # noqa: E402


def verify_python_runtime() -> None:
    """Confirm execution on locked Python 3.12 runtime."""
    if sys.version_info[:2] != (3, 12):
        raise SystemExit(
            f"ERROR: RAILFROST requires Python 3.12; detected {sys.version.split()[0]}"
        )
    print(f"[OK] Python runtime verified: {sys.version.split()[0]}")


def verify_dataset_files() -> None:
    """Parse and validate demo-corridor-v1 JSON fixtures offline."""
    required_files = [
        "dataset_metadata.json",
        "stations.json",
        "services.json",
        "station_graphs.json",
        "baseline_counts.json",
        "README.md",
    ]
    for filename in required_files:
        target = DATASET_DIR / filename
        if not target.is_file():
            raise SystemExit(f"ERROR: Missing dataset artifact: {target}")
        if filename.endswith(".json"):
            payload = json.loads(target.read_text(encoding="utf-8"))
            if payload.get("dataset_version") != DATASET_VERSION:
                raise SystemExit(f"ERROR: Wrong dataset_version in {filename}")
            if payload.get("data_mode") != "DEMO_DATA":
                raise SystemExit(f"ERROR: Expected DEMO_DATA mode in {filename}")
            if not payload.get("limitations"):
                raise SystemExit(f"ERROR: Missing limitations in {filename}")
            assert_no_forbidden_pii(payload, filename)
    print(
        f"[OK] Dataset {DATASET_VERSION} verified (bundle {ENGINE_BUNDLE_VERSION}, "
        f"{len(FORBIDDEN_PII_KEYS)} PII keys guarded)."
    )


def run_unittest_suite() -> int:
    """Run all Python stdlib unittest cases under backend/tests."""
    loader = unittest.TestLoader()
    suite = loader.discover(start_dir=str(BACKEND_TESTS), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    verify_python_runtime()
    verify_dataset_files()
    raise SystemExit(run_unittest_suite())
