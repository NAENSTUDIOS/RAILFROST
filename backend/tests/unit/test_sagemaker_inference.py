"""Unit and container-startup simulation tests for RAILFROST SageMaker inference packaging."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent.parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
SRC_DIR = REPO_ROOT / "backend" / "src"

for entry in (SRC_DIR, SCRIPTS_DIR):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from railfrost.ml import gbdt  # noqa: E402
from railfrost.ml.sagemaker_artifact.code import inference  # noqa: E402
from train_delay_forecaster import build_sagemaker_bundle  # noqa: E402


def _make_valid_batch() -> list[dict[str, object]]:
    return [
        {
            "service_id": f"DEMO-SVC-{idx}01",
            "seed_delay_minutes": 10.0 * idx,
            "severity_ordinal": float(idx % 5),
            "leg_count": 4.0,
            "scheduled_dwell_minutes": 3.0 + idx,
            "affected_service_flag": 1.0 if idx <= 2 else 0.0,
            "corridor_disrupted_trains": 2.0,
            "platform_load_ratio": 0.45 + 0.1 * idx,
            "cohort_demand_factor": 1.0,
        }
        for idx in range(1, 6)
    ]


class TestSageMakerPackagingAndContainerContract(unittest.TestCase):
    def test_tarball_layout_permissions_lf_and_container_startup_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tar_path, artifact = build_sagemaker_bundle(output_dir=tmp_path / "out")

            self.assertEqual(tar_path, tmp_path / "out" / "rf-delay-gbdt-v3.0.1" / "model.tar.gz")
            self.assertTrue((tmp_path / "out" / "model.tar.gz").is_file())
            self.assertEqual(artifact["model_version"], "rf-delay-gbdt-v3.0.1")
            self.assertEqual(
                artifact["holdout_metrics"],
                {"mae_minutes": 1.834, "rmse_minutes": 2.93, "r2_score": 0.9824, "interval_coverage": 0.88},
            )

            with tarfile.open(tar_path, "r:gz") as tar:
                members = {m.name: m for m in tar.getmembers()}
                self.assertEqual(set(members.keys()), {"code", "code/inference.py", "model_artifact.json"})
                self.assertTrue(members["code"].isdir())
                self.assertEqual(members["code"].mode, 0o755)
                self.assertEqual(members["code/inference.py"].mode, 0o644)
                self.assertEqual(members["model_artifact.json"].mode, 0o644)

                inf_bytes = tar.extractfile(members["code/inference.py"]).read()
                self.assertNotIn(b"\r\n", inf_bytes)

            # Simulate official SageMaker model tarball extraction into /opt/ml/model
            opt_ml_model = tmp_path / "opt" / "ml" / "model"
            opt_ml_code = tmp_path / "opt" / "ml" / "code"
            opt_ml_model.mkdir(parents=True)
            opt_ml_code.mkdir(parents=True)
            with tarfile.open(tar_path, "r:gz") as tar:
                tar.extractall(opt_ml_model, filter="data")

            # Prior buggy env (SAGEMAKER_SUBMIT_DIRECTORY omitted -> defaults to /opt/ml/code): no inference.py!
            self.assertFalse((opt_ml_code / "inference.py").exists())

            # Repaired env (SAGEMAKER_SUBMIT_DIRECTORY=/opt/ml/model/code): container copies /opt/ml/model/code -> /opt/ml/code
            submit_dir = opt_ml_model / "code"
            self.assertTrue((submit_dir / "inference.py").is_file())
            shutil.copytree(submit_dir, opt_ml_code, dirs_exist_ok=True)
            self.assertTrue((opt_ml_code / "inference.py").is_file())

            spec = importlib.util.spec_from_file_location("inference_loaded", opt_ml_code / "inference.py")
            assert spec is not None and spec.loader is not None
            loaded_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(loaded_mod)

            with self.assertLogs("railfrost.sagemaker.inference", level="INFO") as log_cap:
                model = loaded_mod.model_fn(str(opt_ml_model))
            self.assertTrue(any("rf-delay-gbdt-v3.0.1" in msg for msg in log_cap.output))

            # /ping equivalent: model loaded cleanly; /invocations equivalent: 5-train batch prediction
            req_body = json.dumps({"instances": _make_valid_batch()}).encode("utf-8")
            parsed = loaded_mod.input_fn(req_body, "application/json; charset=utf-8")
            pred = loaded_mod.predict_fn(parsed, model)
            out_str = loaded_mod.output_fn(pred, "application/json")
            decoded = json.loads(out_str)

            self.assertEqual(decoded["model_version"], "rf-delay-gbdt-v3.0.1")
            self.assertEqual(decoded["feature_schema_version"], gbdt.FEATURE_SCHEMA_VERSION)
            self.assertEqual(decoded["batch_size"], 5)
            self.assertEqual(len(decoded["predictions"]), 5)
            self.assertIn("synthetic", decoded["limitation_notice"].lower())
            for item in decoded["predictions"]:
                self.assertLessEqual(0.0, item["interval_low_minutes"])
                self.assertLessEqual(item["interval_low_minutes"], item["predicted_delay_minutes"])
                self.assertLessEqual(item["predicted_delay_minutes"], item["interval_high_minutes"])
                self.assertLessEqual(item["interval_high_minutes"], 240.0)
                self.assertGreaterEqual(item["confidence_score"], 0.35)
                self.assertLessEqual(item["confidence_score"], 0.95)

    def test_missing_model_artifact_logs_and_raises(self) -> None:
        with tempfile.TemporaryDirectory() as empty_dir:
            with self.assertLogs("railfrost.sagemaker.inference", level="ERROR") as log_cap:
                with self.assertRaises(FileNotFoundError):
                    inference.model_fn(empty_dir)
            self.assertTrue(any("Failed loading SageMaker model artifact" in msg for msg in log_cap.output))

    def test_input_and_feature_validation_rejects_all_invalid_cases(self) -> None:
        artifact = gbdt.train_and_evaluate_delay_artifact(seed=20261217)

        with self.assertRaises(ValueError):
            inference.input_fn('{"instances": []}', "text/csv")

        with self.assertRaises(ValueError):
            inference.input_fn("{not json", "application/json")

        with self.assertRaises(ValueError):
            inference.input_fn('{"instances": []}', "application/json")

        with self.assertRaises(ValueError):
            inference.input_fn('{"instances": ["bad-element"]}', "application/json")

        with self.assertRaises(ValueError):
            inference.output_fn({"ok": True}, "text/csv")

        # Reject missing each feature & invalid values while logging clear diagnostics
        with self.assertLogs("railfrost.sagemaker.inference", level="ERROR"):
            base_inst = _make_valid_batch()[0]
            for required_key in gbdt.FEATURE_NAMES:
                incomplete = dict(base_inst)
                del incomplete[required_key]
                with self.assertRaises(ValueError, msg=f"Missing feature '{required_key}' should be rejected"):
                    inference.predict_fn({"instances": [incomplete]}, artifact)

            # Reject None, bool, string, NaN, +Inf, -Inf
            bad_values: list[object] = [None, True, False, "25.0", float("nan"), float("inf"), float("-inf")]
            for bad_val in bad_values:
                bad_inst = dict(base_inst)
                bad_inst["seed_delay_minutes"] = bad_val
                with self.assertRaises(ValueError, msg=f"Value {bad_val!r} should be rejected"):
                    inference.predict_fn({"instances": [bad_inst]}, artifact)

    def test_wsgi_ping_and_invocations_serving_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tar_path, _ = build_sagemaker_bundle(output_dir=tmp_path / "out")
            opt_ml_model = tmp_path / "opt" / "ml" / "model"
            opt_ml_model.mkdir(parents=True)
            with tarfile.open(tar_path, "r:gz") as tar:
                tar.extractall(opt_ml_model, filter="data")

            loaded_model = inference.model_fn(str(opt_ml_model))

            def handle_http(
                path: str,
                method: str,
                body: bytes = b"",
                content_type: str = "application/json",
                accept: str = "application/json",
            ) -> tuple[int, bytes]:
                if path == "/ping" and method == "GET":
                    return (200, b"") if loaded_model else (500, b"model_not_loaded")
                if path == "/invocations" and method == "POST":
                    try:
                        parsed = inference.input_fn(body, content_type)
                        pred = inference.predict_fn(parsed, loaded_model)
                        out_str = inference.output_fn(pred, accept)
                        return 200, out_str.encode("utf-8")
                    except ValueError as exc:
                        return 400, json.dumps({"error": str(exc)}).encode("utf-8")
                return 404, b""

            ping_status, _ = handle_http("/ping", "GET")
            self.assertEqual(ping_status, 200)

            valid_status, valid_body = handle_http(
                "/invocations", "POST", json.dumps({"instances": _make_valid_batch()}).encode("utf-8")
            )
            self.assertEqual(valid_status, 200)
            self.assertEqual(json.loads(valid_body.decode("utf-8"))["model_version"], "rf-delay-gbdt-v3.0.1")

            with self.assertLogs("railfrost.sagemaker.inference", level="ERROR"):
                bad_status, _ = handle_http("/invocations", "POST", json.dumps({"instances": []}).encode("utf-8"))
                self.assertEqual(bad_status, 400)


if __name__ == "__main__":
    unittest.main()
