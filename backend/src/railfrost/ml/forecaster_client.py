"""AWS SageMaker Serverless Runtime client performing 1 batched 5-train forecast per cycle."""

from __future__ import annotations

from collections.abc import Mapping
import json
import math
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from railfrost.domain.constants import UNKNOWN_VALUE
from railfrost.ml.gbdt import FEATURE_SCHEMA_VERSION, MODEL_VERSION, SYNTHETIC_LIMITATION
from railfrost.provenance.freshness import normalize_utc_iso8601


class SageMakerDelayClient:
    """Invokes a deployed SageMaker Serverless endpoint with one 5-train batch per cycle."""

    def __init__(
        self,
        *,
        endpoint_name: str,
        runtime_client: Any | None = None,
        region_name: str = "ap-south-1",
    ) -> None:
        self.endpoint_name = endpoint_name.strip() if isinstance(endpoint_name, str) else ""
        self.region_name = region_name
        self.client = runtime_client or (
            boto3.client(
                "sagemaker-runtime",
                region_name=region_name,
                config=Config(connect_timeout=5, read_timeout=62, retries={"max_attempts": 1}),
            )
            if self.endpoint_name
            else None
        )

    def predict_batch(
        self,
        *,
        train_features: list[dict[str, Any]],
        simulated_delays_by_service: Mapping[str, float],
        predicted_at_utc: str,
    ) -> dict[str, Any]:
        """Execute ONE batched SageMaker InvokeEndpoint call across all 5 trains and score against FOGCAST."""
        clean_ts = normalize_utc_iso8601(predicted_at_utc)
        if not self.endpoint_name or self.client is None:
            return self._unavailable_result(
                predicted_at_utc=clean_ts,
                reason_code="SAGEMAKER_ENDPOINT_UNCONFIGURED",
                train_features=train_features,
                simulated_delays_by_service=simulated_delays_by_service,
            )

        request_payload = json.dumps(
            {"instances": train_features},
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")

        try:
            resp = self.client.invoke_endpoint(
                EndpointName=self.endpoint_name,
                ContentType="application/json",
                Accept="application/json",
                Body=request_payload,
            )
            body_stream = resp.get("Body")
            raw_bytes = body_stream.read() if hasattr(body_stream, "read") else body_stream
            parsed = json.loads(raw_bytes.decode("utf-8") if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes))
        except (ClientError, BotoCoreError, TimeoutError, ValueError, KeyError) as exc:
            return self._unavailable_result(
                predicted_at_utc=clean_ts,
                reason_code=f"SAGEMAKER_INVOKE_FAILED:{type(exc).__name__}",
                train_features=train_features,
                simulated_delays_by_service=simulated_delays_by_service,
            )

        raw_preds = parsed.get("predictions") if isinstance(parsed, Mapping) else None
        if not isinstance(raw_preds, list) or len(raw_preds) != len(train_features):
            return self._unavailable_result(
                predicted_at_utc=clean_ts,
                reason_code="SAGEMAKER_INVALID_BATCH_RESPONSE",
                train_features=train_features,
                simulated_delays_by_service=simulated_delays_by_service,
            )

        enriched: list[dict[str, Any]] = []
        abs_errors: list[float] = []
        sq_errors: list[float] = []
        within_band = 0
        confidences: list[float] = []

        for item in raw_preds:
            svc_id = str(item.get("service_id", UNKNOWN_VALUE))
            pred_val = float(item.get("predicted_delay_minutes", 0.0))
            low_val = float(item.get("interval_low_minutes", pred_val))
            high_val = float(item.get("interval_high_minutes", pred_val))
            conf = float(item.get("confidence_score", 0.5))
            sim_val = simulated_delays_by_service.get(svc_id)
            if isinstance(sim_val, (int, float)) and math.isfinite(float(sim_val)):
                err = round(pred_val - float(sim_val), 2)
                abs_err = round(abs(err), 2)
                abs_errors.append(abs_err)
                sq_errors.append(err * err)
                covered = (low_val - 1.5) <= float(sim_val) <= (high_val + 1.5)
                if covered:
                    within_band += 1
            else:
                err = None
                abs_err = None
                covered = None
            confidences.append(conf)
            enriched.append(
                {
                    "service_id": svc_id,
                    "predicted_delay_minutes": round(pred_val, 2),
                    "simulated_delay_minutes": round(float(sim_val), 2) if sim_val is not None else UNKNOWN_VALUE,
                    "signed_error_minutes": err,
                    "abs_error_minutes": abs_err,
                    "interval_low_minutes": round(low_val, 2),
                    "interval_high_minutes": round(high_val, 2),
                    "within_prediction_band": covered,
                    "confidence_score": round(conf, 3),
                }
            )

        mae = round(sum(abs_errors) / len(abs_errors), 2) if abs_errors else UNKNOWN_VALUE
        rmse = round(math.sqrt(sum(sq_errors) / len(sq_errors)), 2) if sq_errors else UNKNOWN_VALUE
        coverage = round(within_band / len(abs_errors), 3) if abs_errors else UNKNOWN_VALUE
        mean_conf = round(sum(confidences) / len(confidences), 3) if confidences else UNKNOWN_VALUE

        return {
            "status": "OK",
            "endpoint_name": self.endpoint_name,
            "model_version": str(parsed.get("model_version") or MODEL_VERSION),
            "feature_schema_version": str(parsed.get("feature_schema_version") or FEATURE_SCHEMA_VERSION),
            "predicted_at": clean_ts,
            "batch_size": len(enriched),
            "invocation_count": 1,
            "predictions": enriched,
            "error_metrics": {
                "mae_minutes": mae,
                "rmse_minutes": rmse,
                "interval_coverage": coverage,
                "mean_confidence": mean_conf,
            },
            "limitation_notice": str(parsed.get("limitation_notice") or SYNTHETIC_LIMITATION),
        }

    def _unavailable_result(
        self,
        *,
        predicted_at_utc: str,
        reason_code: str,
        train_features: list[dict[str, Any]],
        simulated_delays_by_service: Mapping[str, float],
    ) -> dict[str, Any]:
        return {
            "status": UNKNOWN_VALUE,
            "endpoint_name": self.endpoint_name or "UNCONFIGURED",
            "model_version": MODEL_VERSION,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "predicted_at": predicted_at_utc,
            "batch_size": len(train_features),
            "invocation_count": 0 if not self.endpoint_name else 1,
            "reason_code": reason_code,
            "predictions": [
                {
                    "service_id": str(feat.get("service_id", UNKNOWN_VALUE)),
                    "predicted_delay_minutes": UNKNOWN_VALUE,
                    "simulated_delay_minutes": simulated_delays_by_service.get(str(feat.get("service_id", "")), UNKNOWN_VALUE),
                    "signed_error_minutes": None,
                    "abs_error_minutes": None,
                    "interval_low_minutes": UNKNOWN_VALUE,
                    "interval_high_minutes": UNKNOWN_VALUE,
                    "within_prediction_band": None,
                    "confidence_score": UNKNOWN_VALUE,
                }
                for feat in train_features
            ],
            "error_metrics": {
                "mae_minutes": UNKNOWN_VALUE,
                "rmse_minutes": UNKNOWN_VALUE,
                "interval_coverage": UNKNOWN_VALUE,
                "mean_confidence": UNKNOWN_VALUE,
            },
            "limitation_notice": SYNTHETIC_LIMITATION,
        }
