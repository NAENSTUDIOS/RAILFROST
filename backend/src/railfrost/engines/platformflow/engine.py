"""PLATFORMFLOW — Pure deterministic station-zone occupancy and pressure engine."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
import math
from typing import Any

from railfrost.domain.constants import (
    ENGINE_BUNDLE_VERSION,
    UNKNOWN_VALUE,
    DataMode,
    EngineName,
    EngineStatus,
    FreshnessStatus,
    PressureBand,
)
from railfrost.domain.exceptions import ContractValidationError
from railfrost.engines.base import build_engine_descriptor
from railfrost.provenance.freshness import (
    aggregate_freshness,
    format_utc_iso8601,
    normalize_utc_iso8601,
    parse_utc_iso8601,
)
from railfrost.schemas.results import EngineResult
from railfrost.schemas.scenario import (
    ScenarioContext,
    ZoneBaselineSnapshot,
    ZoneCapacityMetadata,
)

PLATFORMFLOW_RULE_ID = "PLATFORMFLOW_ZONE_PRESSURE_V2"
ENGINE_DESCRIPTOR = build_engine_descriptor(
    EngineName.PLATFORMFLOW, PLATFORMFLOW_RULE_ID, implemented=True
)

FIELD_UNITS: dict[str, str] = {
    "occupancy_baseline": "persons (starting occupancy count in zone at window start)",
    "average_group_size": "persons_per_service_event (multiplier applied per counted arriving or departing service event)",
    "arrivals_t": "service_arrival_events_in_window (unique service legs arriving at station within window)",
    "departures_t": "service_departure_events_in_window (unique service legs departing station within window)",
    "estimated_exits_per_window": "persons (estimated persons exiting zone during window)",
    "configured_capacity": "persons (maximum configured zone capacity from versioned fixture)",
    "window_minutes": "minutes (time-bucket duration, default 15)",
}


def _lookup_source_freshness(
    context: ScenarioContext, source_id: str, source_timestamp: str | None
) -> FreshnessStatus:
    for rec in context.source_freshness_metadata:
        if rec.source_id == source_id and rec.source_timestamp == source_timestamp:
            return rec.freshness_status
    return FreshnessStatus.UNKNOWN


def _classify_pressure_band(ratio: float) -> PressureBand:
    if ratio < 0.60:
        return PressureBand.NORMAL
    if ratio < 0.80:
        return PressureBand.BUSY
    if ratio < 0.95:
        return PressureBand.HIGH
    return PressureBand.CRITICAL


def _is_valid_positive_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) > 0.0
    )


def _is_valid_non_negative_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def _dedupe_station_events(
    leg_estimates: list[Any],
) -> tuple[
    dict[str, list[tuple[str, int, str, datetime]]],
    dict[str, list[tuple[str, int, str, datetime]]],
]:
    """Deduplicate arrival and departure events by explicit (event_kind, service_id, leg_index, station_id, utc_ts)."""
    arrivals_by_station: dict[str, list[tuple[str, int, str, datetime]]] = defaultdict(list)
    departures_by_station: dict[str, list[tuple[str, int, str, datetime]]] = defaultdict(list)
    seen_events: set[tuple[str, str, int, str, str]] = set()

    for leg in leg_estimates:
        if not isinstance(leg, dict):
            continue
        if leg.get("status") == "DISCONNECTED_IN_SERVICE":
            continue
        service_id = leg.get("service_id")
        leg_index = leg.get("leg_index")
        from_stn = leg.get("from_station_id")
        to_stn = leg.get("to_station_id")
        pred_arr = leg.get("predicted_arrival_utc")
        pred_dep = leg.get("predicted_departure_utc")
        if (
            not isinstance(service_id, str)
            or isinstance(leg_index, bool)
            or not isinstance(leg_index, int)
        ):
            continue

        if isinstance(to_stn, str) and isinstance(pred_arr, str):
            arr_dt = parse_utc_iso8601(pred_arr)
            arr_ts = format_utc_iso8601(arr_dt)
            arr_key = ("ARRIVAL", service_id, leg_index, to_stn, arr_ts)
            if arr_key not in seen_events:
                seen_events.add(arr_key)
                arrivals_by_station[to_stn].append(
                    (service_id, leg_index, arr_ts, arr_dt)
                )

        if isinstance(from_stn, str) and isinstance(pred_dep, str):
            dep_dt = parse_utc_iso8601(pred_dep)
            dep_ts = format_utc_iso8601(dep_dt)
            dep_key = ("DEPARTURE", service_id, leg_index, from_stn, dep_ts)
            if dep_key not in seen_events:
                seen_events.add(dep_key)
                departures_by_station[from_stn].append(
                    (service_id, leg_index, dep_ts, dep_dt)
                )

    return arrivals_by_station, departures_by_station


class PlatformflowPressureEngine:
    """Step 3 pure-Python deterministic station-zone occupancy pressure estimator."""

    descriptor = ENGINE_DESCRIPTOR

    def evaluate(
        self,
        context: ScenarioContext,
        *,
        fogcast_result: EngineResult,
        window_minutes: int = 15,
        window_start_utc: str | None = None,
        generated_at: str | None = None,
    ) -> EngineResult:
        """Estimate time-bucket station-zone occupancy and pressure bands."""
        if isinstance(window_minutes, bool) or not isinstance(window_minutes, int) or window_minutes <= 0:
            raise ContractValidationError(
                "INVALID_WINDOW_MINUTES",
                "window_minutes must be a positive integer.",
            )
        output_ts = normalize_utc_iso8601(generated_at or context.occurred_at)
        fixed_window_start = (
            parse_utc_iso8601(window_start_utc) if window_start_utc is not None else None
        )

        baselines: dict[tuple[str, str], ZoneBaselineSnapshot] = {
            (b.station_id, b.zone_id): b for b in context.zone_baseline_data
        }
        capacities: dict[tuple[str, str], ZoneCapacityMetadata] = {
            (c.station_id, c.zone_id): c for c in context.capacity_metadata
        }
        all_zone_keys = sorted(set(baselines.keys()) | set(capacities.keys()))

        freshness_candidates: list[FreshnessStatus] = [
            fogcast_result.provenance.freshness_status
        ]
        for b in context.zone_baseline_data:
            freshness_candidates.append(
                _lookup_source_freshness(context, b.source_id, b.source_timestamp)
            )
        for c in context.capacity_metadata:
            freshness_candidates.append(
                _lookup_source_freshness(context, c.source_id, c.source_timestamp)
            )
        overall_freshness = aggregate_freshness(freshness_candidates)

        warnings: list[str] = []
        if overall_freshness != FreshnessStatus.FRESH:
            warnings.append(f"ZONE_OR_FLOW_FRESHNESS_{overall_freshness.value}")

        limitations = [
            "All occupancy and pressure figures are simulated time-bucket estimates, not live sensor/CCTV counts.",
            "Zones with missing, UNKNOWN, or zero capacity or UNKNOWN baseline data return UNKNOWN without percentage fabrication.",
        ]

        fogcast_unavailable = fogcast_result.status in {
            EngineStatus.UNKNOWN,
            EngineStatus.ERROR,
        }
        if fogcast_unavailable:
            warnings.append("UPSTREAM_FOGCAST_UNKNOWN")

        arrivals_by_station, departures_by_station = _dedupe_station_events(
            fogcast_result.result.get("leg_estimates", [])
        )

        zone_estimates: list[dict[str, Any]] = []
        unknown_zone_count = 0

        for station_id, zone_id in all_zone_keys:
            baseline = baselines.get((station_id, zone_id))
            capacity_meta = capacities.get((station_id, zone_id))

            if fixed_window_start is not None:
                bucket_start = fixed_window_start
            else:
                station_event_times = [
                    dt for _, _, _, dt in arrivals_by_station.get(station_id, [])
                ] + [dt for _, _, _, dt in departures_by_station.get(station_id, [])]
                bucket_start = (
                    min(station_event_times)
                    if station_event_times
                    else parse_utc_iso8601(context.occurred_at)
                )
            bucket_end = bucket_start + timedelta(minutes=window_minutes)

            def _unknown_zone_entry(reason_code: str) -> dict[str, Any]:
                nonlocal unknown_zone_count
                unknown_zone_count += 1
                warnings.append(f"{station_id}:{zone_id}:{reason_code}")
                safe_cap = (
                    capacity_meta.configured_capacity
                    if capacity_meta is not None
                    and (
                        capacity_meta.configured_capacity == 0
                        or _is_valid_positive_number(capacity_meta.configured_capacity)
                    )
                    else UNKNOWN_VALUE
                )
                return {
                    "station_id": station_id,
                    "zone_id": zone_id,
                    "window_start_utc": format_utc_iso8601(bucket_start),
                    "window_end_utc": format_utc_iso8601(bucket_end),
                    "arrivals_t": UNKNOWN_VALUE if fogcast_unavailable else 0,
                    "departures_t": UNKNOWN_VALUE if fogcast_unavailable else 0,
                    "counted_arrival_events": [],
                    "counted_departure_events": [],
                    "estimated_occupancy": UNKNOWN_VALUE,
                    "configured_capacity": safe_cap,
                    "pressure_ratio": None,
                    "pressure_band": PressureBand.UNKNOWN.value,
                    "reason_code": reason_code,
                }

            if fogcast_unavailable:
                zone_estimates.append(_unknown_zone_entry("UPSTREAM_FOGCAST_UNKNOWN"))
                continue

            if capacity_meta is None or capacity_meta.configured_capacity == UNKNOWN_VALUE:
                zone_estimates.append(_unknown_zone_entry("UNKNOWN_CAPACITY"))
                continue

            if capacity_meta.configured_capacity == 0:
                zone_estimates.append(_unknown_zone_entry("ZERO_CAPACITY"))
                continue

            if not _is_valid_positive_number(capacity_meta.configured_capacity):
                zone_estimates.append(_unknown_zone_entry("INVALID_CAPACITY"))
                continue

            if baseline is None:
                zone_estimates.append(_unknown_zone_entry("MISSING_BASELINE_DATA"))
                continue

            if not _is_valid_non_negative_number(baseline.occupancy_baseline):
                zone_estimates.append(
                    _unknown_zone_entry("UNKNOWN_OR_INVALID_BASELINE_OCCUPANCY")
                )
                continue

            if not _is_valid_positive_number(baseline.average_group_size):
                zone_estimates.append(
                    _unknown_zone_entry("UNKNOWN_OR_INVALID_AVERAGE_GROUP_SIZE")
                )
                continue

            if not _is_valid_non_negative_number(baseline.estimated_exits_per_window):
                zone_estimates.append(
                    _unknown_zone_entry("UNKNOWN_OR_INVALID_ESTIMATED_EXITS")
                )
                continue

            counted_arrivals = sorted(
                f"ARRIVAL:{svc_id}#L{leg_idx}@{ts}"
                for svc_id, leg_idx, ts, dt in arrivals_by_station.get(station_id, [])
                if bucket_start <= dt <= bucket_end
            )
            counted_departures = sorted(
                f"DEPARTURE:{svc_id}#L{leg_idx}@{ts}"
                for svc_id, leg_idx, ts, dt in departures_by_station.get(station_id, [])
                if bucket_start <= dt <= bucket_end
            )

            arrivals_t = len(counted_arrivals)
            departures_t = len(counted_departures)
            cap = float(capacity_meta.configured_capacity)
            occ_base = float(baseline.occupancy_baseline)
            group_size = float(baseline.average_group_size)
            exits = float(baseline.estimated_exits_per_window)

            raw_occ = occ_base + arrivals_t * group_size - departures_t * group_size - exits
            clamped_occ = round(min(cap, max(0.0, raw_occ)), 2)
            ratio = round(clamped_occ / cap, 4)
            band = _classify_pressure_band(ratio)

            zone_estimates.append(
                {
                    "station_id": station_id,
                    "zone_id": zone_id,
                    "window_start_utc": format_utc_iso8601(bucket_start),
                    "window_end_utc": format_utc_iso8601(bucket_end),
                    "occupancy_baseline": baseline.occupancy_baseline,
                    "average_group_size": baseline.average_group_size,
                    "estimated_exits_per_window": baseline.estimated_exits_per_window,
                    "arrivals_t": arrivals_t,
                    "departures_t": departures_t,
                    "counted_arrival_events": counted_arrivals,
                    "counted_departure_events": counted_departures,
                    "raw_occupancy": round(raw_occ, 2),
                    "estimated_occupancy": clamped_occ,
                    "configured_capacity": capacity_meta.configured_capacity,
                    "pressure_ratio": ratio,
                    "pressure_band": band.value,
                    "reason_code": "EVALUATED_FROM_BASELINE_AND_CAPACITY",
                }
            )

        if not zone_estimates or unknown_zone_count == len(zone_estimates):
            overall_status = EngineStatus.UNKNOWN
        else:
            overall_status = EngineStatus.OK

        source_ids = sorted(
            {
                item.source_id
                for item in (*context.zone_baseline_data, *context.capacity_metadata)
                if item.source_id != UNKNOWN_VALUE
            }
        )
        source_timestamps = [
            item.source_timestamp
            for item in (*context.zone_baseline_data, *context.capacity_metadata)
            if item.source_timestamp is not None
        ]
        summary_source_id = source_ids[0] if len(source_ids) == 1 else (
            f"corridor:{context.corridor_id}:zones" if source_ids else UNKNOWN_VALUE
        )
        summary_source_ts = (
            min(source_timestamps)
            if source_timestamps and unknown_zone_count == 0
            else None
        )

        explanation = (
            f"PLATFORMFLOW evaluated {len(zone_estimates)} zone(s) using {window_minutes}-minute "
            f"buckets ({len(zone_estimates) - unknown_zone_count} classified, {unknown_zone_count} UNKNOWN). "
            "Formula: clamp(baseline + arrivals*group_size - departures*group_size - exits, 0, capacity)."
        )

        return EngineResult.build(
            engine_name=EngineName.PLATFORMFLOW,
            status=overall_status,
            result={
                "window_minutes": window_minutes,
                "field_units": FIELD_UNITS,
                "zone_estimates": zone_estimates,
            },
            explanation=explanation,
            warnings=sorted(set(warnings)),
            limitations=limitations,
            generated_at=output_ts,
            input_hash=context.input_hash,
            freshness_status=overall_freshness,
            source_id=summary_source_id,
            source_timestamp=summary_source_ts,
            rule_id=PLATFORMFLOW_RULE_ID,
            data_mode=DataMode.ESTIMATED_SIMULATION,
            dataset_version=context.dataset_version,
            engine_bundle_version=context.engine_bundle_version,
            engine_version=ENGINE_BUNDLE_VERSION,
        )


def evaluate(
    context: ScenarioContext,
    *,
    fogcast_result: EngineResult,
    window_minutes: int = 15,
    window_start_utc: str | None = None,
    generated_at: str | None = None,
) -> EngineResult:
    """Module-level functional entry point for PLATFORMFLOW."""
    return PlatformflowPressureEngine().evaluate(
        context,
        fogcast_result=fogcast_result,
        window_minutes=window_minutes,
        window_start_utc=window_start_utc,
        generated_at=generated_at,
    )
