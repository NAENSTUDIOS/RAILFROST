"""SageMaker Serving endpoint handler (model_fn/input_fn/predict_fn/output_fn).

Loads model_artifact.json safely without pickle deserialization and executes
single-call batched predictions for all 5 RAILFROST corridor train records.
Compatible with AWS sagemaker-scikit-learn:1.2-1-cpu-py3 (Python 3.10 +
sagemaker-containers 2.8.x) using SAGEMAKER_SUBMIT_DIRECTORY=/opt/ml/model/code.
"""

from __future__ import annotations

import json
import logging
import math
import os
from typing import Any

LOGGER = logging.getLogger("railfrost.sagemaker.inference")


def _coerce_finite_float(value: Any, field_name: str) -> float:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Feature '{field_name}' must be a finite numeric value; got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Feature '{field_name}' must be finite (NaN/Inf rejected).")
    return numeric


def _validate_model_artifact(artifact: Any) -> dict[str, Any]:
    if not isinstance(artifact, dict):
        raise ValueError("Model artifact JSON root must be a JSON object.")
    feature_names = artifact.get("feature_names")
    if not isinstance(feature_names, list) or not feature_names or not all(
        isinstance(name, str) and name for name in feature_names
    ):
        raise ValueError("Model artifact must define a non-empty list of string 'feature_names'.")
    for key in ("model_version", "feature_schema_version", "limitation_notice"):
        val = artifact.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"Model artifact missing required metadata string '{key}'.")
    lr = _coerce_finite_float(artifact.get("learning_rate", 0.25), "model.learning_rate")
    if lr <= 0.0:
        raise ValueError("Model artifact 'learning_rate' must be > 0.")
    for branch_key in ("q10", "q50", "q90"):
        branch = artifact.get(branch_key)
        if not isinstance(branch, dict) or not isinstance(branch.get("trees"), list) or not branch["trees"]:
            raise ValueError(f"Model artifact missing non-empty ensemble branch '{branch_key}'.")
        _coerce_finite_float(branch.get("base"), f"model.{branch_key}.base")
    return artifact


def _predict_tree(node: dict[str, Any], row: list[float]) -> float:
    while "leaf" not in node:
        feat_idx = int(node["f"])
        threshold = float(node["t"])
        if float(row[feat_idx]) <= threshold:
            node = node["l"]
        else:
            node = node["r"]
    return float(node["leaf"])


def _predict_ensemble(branch: dict[str, Any], lr: float, row: list[float]) -> float:
    val = float(branch["base"])
    for tree in branch["trees"]:
        val += lr * _predict_tree(tree, row)
    if not math.isfinite(val):
        raise ValueError("Computed non-finite ensemble prediction.")
    return max(0.0, min(240.0, val))


def model_fn(model_dir: str) -> dict[str, Any]:
    artifact_path = os.path.join(model_dir, "model_artifact.json")
    LOGGER.info("Loading RAILFROST SageMaker model artifact from %s", artifact_path)
    try:
        with open(artifact_path, "r", encoding="utf-8") as fh:
            artifact = json.load(fh)
        validated = _validate_model_artifact(artifact)
    except Exception:
        LOGGER.exception("Failed loading SageMaker model artifact from %s", artifact_path)
        raise
    LOGGER.info(
        "Loaded model_version=%s feature_schema_version=%s features=%d",
        validated["model_version"],
        validated["feature_schema_version"],
        len(validated["feature_names"]),
    )
    return validated


def _is_json_media_type(header_value: str | None) -> bool:
    if header_value is None or not str(header_value).strip():
        return True
    parts = [part.split(";", 1)[0].strip().lower() for part in str(header_value).split(",")]
    return any(
        media in {"application/json", "text/json", "*/*"} or media.endswith("+json")
        for media in parts
    )


def input_fn(request_body: str | bytes, request_content_type: str = "application/json") -> dict[str, Any]:
    if not _is_json_media_type(request_content_type):
        LOGGER.error("Rejected unsupported SageMaker request content_type=%s", request_content_type)
        raise ValueError(f"Unsupported content type: {request_content_type}")
    if isinstance(request_body, (bytes, bytearray)):
        try:
            text = bytes(request_body).decode("utf-8")
        except UnicodeDecodeError as exc:
            LOGGER.error("Invalid UTF-8 request body: %s", exc)
            raise ValueError("Request body must be valid UTF-8 JSON.") from exc
    elif isinstance(request_body, str):
        text = request_body
    else:
        raise ValueError(f"Request body must be str or bytes; got {type(request_body).__name__}.")

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        LOGGER.error("Invalid JSON inference payload: %s", exc)
        raise ValueError(f"Malformed JSON request body: {exc}") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("instances"), list) or not payload["instances"]:
        LOGGER.error("Rejected inference payload missing non-empty 'instances' list.")
        raise ValueError("Request JSON must include a non-empty 'instances' list of train feature records.")
    for idx, inst in enumerate(payload["instances"]):
        if not isinstance(inst, dict):
            raise ValueError(f"Instance at index {idx} must be a JSON object.")
    return payload


def predict_fn(input_data: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(input_data, dict) or not isinstance(input_data.get("instances"), list) or not input_data["instances"]:
        raise ValueError("predict_fn requires a non-empty 'instances' list.")
    lr = float(model.get("learning_rate", 0.25))
    feature_names = list(model["feature_names"])
    predictions: list[dict[str, Any]] = []

    try:
        for idx, inst in enumerate(input_data["instances"]):
            if not isinstance(inst, dict):
                raise ValueError(f"Instance at index {idx} must be a JSON object.")
            row: list[float] = []
            for fname in feature_names:
                if fname not in inst:
                    raise ValueError(f"Instance {idx} is missing required feature '{fname}'.")
                row.append(_coerce_finite_float(inst[fname], f"{fname} (index {idx})"))

            p50 = round(_predict_ensemble(model["q50"], lr, row), 2)
            p10 = round(min(p50, _predict_ensemble(model["q10"], lr, row)), 2)
            p90 = round(max(p50, _predict_ensemble(model["q90"], lr, row)), 2)
            spread = max(0.0, p90 - p10)
            # Calibrated empirical confidence inverse of normalized interval spread
            confidence = round(max(0.35, min(0.95, 1.0 - (spread / 45.0))), 3)
            raw_service_id = inst.get("service_id")
            service_id = str(raw_service_id).strip() if raw_service_id not in (None, "") else "UNKNOWN"
            predictions.append(
                {
                    "service_id": service_id or "UNKNOWN",
                    "predicted_delay_minutes": p50,
                    "interval_low_minutes": p10,
                    "interval_high_minutes": p90,
                    "confidence_score": confidence,
                }
            )
    except Exception:
        LOGGER.exception("SageMaker prediction failed for batch_size=%d", len(input_data["instances"]))
        raise

    return {
        "model_version": model["model_version"],
        "feature_schema_version": model["feature_schema_version"],
        "batch_size": len(predictions),
        "predictions": predictions,
        "limitation_notice": model["limitation_notice"],
    }


def output_fn(prediction: dict[str, Any], accept: str = "application/json") -> str:
    if not _is_json_media_type(accept):
        LOGGER.error("Rejected unsupported SageMaker accept=%s", accept)
        raise ValueError(f"Unsupported accept type: {accept}")
    return json.dumps(prediction, ensure_ascii=False, allow_nan=False)
