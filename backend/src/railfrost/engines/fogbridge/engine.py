"""FOGBRIDGE — Pure deterministic transfer connection risk engine."""

from __future__ import annotations

from railfrost.domain.constants import (
    ENGINE_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    DataMode,
    EngineName,
    EngineStatus,
    FreshnessStatus,
    TransferRiskBand,
)
from railfrost.engines.base import build_engine_descriptor
from railfrost.provenance.freshness import (
    aggregate_freshness,
    normalize_utc_iso8601,
    parse_utc_iso8601,
)
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import ScenarioContext

FOGBRIDGE_RULE_ID = "FOGBRIDGE_TRANSFER_RISK_V2"
ENGINE_DESCRIPTOR = build_engine_descriptor(
    EngineName.FOGBRIDGE, FOGBRIDGE_RULE_ID, implemented=True
)
THRESHOLD_DISCLAIMER = (
    "Thresholds (SAFE >= 15m, TIGHT 0 to 14m, AT_RISK < 0m) are prototype policy only, "
    "not official railway transfer guarantees."
)


def _lookup_source_freshness(
    context: ScenarioContext, source_id: str, source_timestamp: str | None
) -> FreshnessStatus:
    for rec in context.source_freshness_metadata:
        if rec.source_id == source_id and rec.source_timestamp == source_timestamp:
            return rec.freshness_status
    return FreshnessStatus.UNKNOWN


def _classify_transfer_band(buffer_after_minimum: float) -> TransferRiskBand:
    if buffer_after_minimum >= 15.0:
        return TransferRiskBand.SAFE
    if buffer_after_minimum >= 0.0:
        return TransferRiskBand.TIGHT
    return TransferRiskBand.AT_RISK


class FogbridgeTransferEngine:
    """Step 2 pure-Python deterministic connection risk evaluator."""

    descriptor = ENGINE_DESCRIPTOR

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        generated_at: str | None = None,
    ) -> EngineResult:
        """Evaluate transfer buffer arithmetic using FOGCAST arrival predictions."""
        output_ts = normalize_utc_iso8601(generated_at or context.occurred_at)
        transfer = context.transfer_requirements
        transfer_freshness = _lookup_source_freshness(
            context, transfer.source_id, transfer.source_timestamp
        )
        combined_freshness = aggregate_freshness(
            [fogcast_result.provenance.freshness_status, transfer_freshness]
        )

        warnings: list[str] = []
        if combined_freshness != FreshnessStatus.FRESH:
            warnings.append(f"TRANSFER_INPUT_FRESHNESS_{combined_freshness.value}")

        limitations = [
            THRESHOLD_DISCLAIMER,
            "Transfer evaluation relies on synthetic schedule windows and does not account for unmodelled platform changes.",
        ]

        leg_estimates = fogcast_result.result.get("leg_estimates", [])
        matching_legs = [
            leg
            for leg in leg_estimates
            if isinstance(leg, dict)
            and leg.get("service_id") == transfer.from_service_id
            and leg.get("to_station_id") == transfer.transfer_station_id
        ]

        def _unknown_result(reason_warning: str, explanation: str) -> EngineResult:
            local_warnings = [*warnings, reason_warning]
            return EngineResult.build(
                engine_name=EngineName.FOGBRIDGE,
                status=EngineStatus.UNKNOWN,
                result={
                    "from_service_id": transfer.from_service_id,
                    "to_service_id": transfer.to_service_id,
                    "transfer_station_id": transfer.transfer_station_id,
                    "predicted_arrival_utc": None,
                    "connecting_departure_utc": transfer.connecting_departure_utc,
                    "remaining_transfer_minutes": UNKNOWN_VALUE,
                    "minimum_transfer_minutes": transfer.minimum_transfer_minutes,
                    "buffer_after_minimum": UNKNOWN_VALUE,
                    "risk_band": TransferRiskBand.UNKNOWN.value,
                    "arithmetic_trace": "Cannot evaluate transfer buffer: required arrival or transfer policy input is missing/ambiguous.",
                    "threshold_disclaimer": THRESHOLD_DISCLAIMER,
                },
                explanation=explanation,
                warnings=local_warnings,
                limitations=limitations,
                generated_at=output_ts,
                input_hash=context.input_hash,
                freshness_status=combined_freshness,
                source_id=transfer.source_id,
                source_timestamp=transfer.source_timestamp,
                rule_id=FOGBRIDGE_RULE_ID,
                data_mode=DataMode.ESTIMATED_SIMULATION,
                dataset_version=context.dataset_version,
                engine_bundle_version=context.engine_bundle_version,
                engine_version=ENGINE_BUNDLE_VERSION,
            )

        if fogcast_result.status in {EngineStatus.UNKNOWN, EngineStatus.ERROR}:
            return _unknown_result(
                "UPSTREAM_FOGCAST_UNKNOWN",
                (
                    f"FOGBRIDGE returned UNKNOWN because upstream FOGCAST status is {fogcast_result.status.value}."
                ),
            )

        if len(matching_legs) == 0:
            return _unknown_result(
                "MISSING_ARRIVAL_LEG",
                (
                    f"FOGBRIDGE could not resolve an arrival leg for {transfer.from_service_id} at "
                    f"{transfer.transfer_station_id}; returning UNKNOWN."
                ),
            )

        if len(matching_legs) > 1:
            return _unknown_result(
                "AMBIGUOUS_ARRIVAL_LEG",
                (
                    f"FOGBRIDGE found {len(matching_legs)} candidate arrival legs for {transfer.from_service_id} "
                    f"at {transfer.transfer_station_id}; refusing to guess and returning UNKNOWN."
                ),
            )

        arrival_leg = matching_legs[0]
        if arrival_leg.get("status") == "DISCONNECTED_IN_SERVICE":
            return _unknown_result(
                "DISCONNECTED_ARRIVAL_LEG",
                (
                    f"FOGBRIDGE arrival leg for {transfer.from_service_id} at {transfer.transfer_station_id} "
                    f"is marked DISCONNECTED_IN_SERVICE; returning UNKNOWN."
                ),
            )

        predicted_arrival_utc = arrival_leg.get("predicted_arrival_utc")
        if (
            not isinstance(predicted_arrival_utc, str)
            or transfer.connecting_departure_utc is None
            or transfer.minimum_transfer_minutes == UNKNOWN_VALUE
        ):
            return _unknown_result(
                "MISSING_REQUIRED_TRANSFER_TIMING",
                (
                    "FOGBRIDGE is missing predicted_arrival_utc, connecting_departure_utc, or "
                    "minimum_transfer_minutes; returning UNKNOWN."
                ),
            )

        pred_arr_dt = parse_utc_iso8601(predicted_arrival_utc)
        conn_dep_dt = parse_utc_iso8601(transfer.connecting_departure_utc)
        min_transfer = float(transfer.minimum_transfer_minutes)

        remaining_minutes = round(
            (conn_dep_dt - pred_arr_dt).total_seconds() / 60.0, 2
        )
        buffer_minutes = round(remaining_minutes - min_transfer, 2)
        risk_band = _classify_transfer_band(buffer_minutes)

        arithmetic_trace = (
            f"remaining_transfer_minutes = ({transfer.connecting_departure_utc} - {predicted_arrival_utc}) "
            f"= {remaining_minutes}m; buffer_after_minimum = {remaining_minutes}m - {min_transfer}m "
            f"= {buffer_minutes}m -> {risk_band.value}"
        )
        explanation = (
            f"FOGBRIDGE connection {transfer.from_service_id} -> {transfer.to_service_id} at "
            f"{transfer.transfer_station_id}: {arithmetic_trace}. {THRESHOLD_DISCLAIMER}"
        )

        return EngineResult.build(
            engine_name=EngineName.FOGBRIDGE,
            status=EngineStatus.OK,
            result={
                "from_service_id": transfer.from_service_id,
                "to_service_id": transfer.to_service_id,
                "transfer_station_id": transfer.transfer_station_id,
                "predicted_arrival_utc": predicted_arrival_utc,
                "connecting_departure_utc": transfer.connecting_departure_utc,
                "remaining_transfer_minutes": remaining_minutes,
                "minimum_transfer_minutes": transfer.minimum_transfer_minutes,
                "buffer_after_minimum": buffer_minutes,
                "risk_band": risk_band.value,
                "arithmetic_trace": arithmetic_trace,
                "threshold_disclaimer": THRESHOLD_DISCLAIMER,
            },
            explanation=explanation,
            warnings=warnings,
            limitations=limitations,
            generated_at=output_ts,
            input_hash=context.input_hash,
            freshness_status=combined_freshness,
            source_id=transfer.source_id,
            source_timestamp=transfer.source_timestamp,
            rule_id=FOGBRIDGE_RULE_ID,
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            engine_version=ENGINE_BUNDLE_VERSION,
        )


def evaluate(
    context: ScenarioContext,
    *,
    fogcast_result: EngineResult,
    generated_at: str | None = None,
) -> EngineResult:
    """Module-level functional entry point for FOGBRIDGE."""
    return FogbridgeTransferEngine().evaluate(
        context,
        fogcast_result=fogcast_result,
        generated_at=generated_at,
    )
