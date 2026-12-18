# Intelligence Engine & Alert Gate Design — RAILFROST v2.0

All five modules live under [`backend/src/railfrost/engines/`](../backend/src/railfrost/engines/__init__.py) and execute via [`run_coupled_engines`](../backend/src/railfrost/engines/orchestrator.py) in strict non-recursive order using **Python `3.12` standard library only** (`0` `boto3`, filesystem, network, random, or wall-clock calls).

```mermaid
flowchart LR
    CTX["ScenarioContext (Immutable + SHA-256 input_hash)"]
    FC["1. FOGCAST (Corridor Delay Propagation)"]
    FB["2. FOGBRIDGE (Transfer Buffer & Risk Band)"]
    PF["3. PLATFORMFLOW (Zone Occupancy & Pressure)"]
    JG["4. JOURNEYGUARD (Dijkstra Accessible Routing)"]
    AG["5. ALERT GATE (6-Priority Eligibility Policy)"]
    BND["ScenarioBundleResult (7 Provenance Fields)"]

    CTX --> FC
    FC -->|"leg_estimates"| FB
    FC -->|"leg_estimates"| PF
    PF -->|"zone_estimates (pressure_band)"| JG
    CTX --> FB
    CTX --> PF
    CTX --> JG
    FC --> AG
    FB --> AG
    PF --> AG
    JG --> AG
    AG --> BND
```

---

## Stage 1 — `FOGCAST` (`FOGCAST_CORRIDOR_PROPAGATION_V2`)

Implementation: [`backend/src/railfrost/engines/fogcast/engine.py`](../backend/src/railfrost/engines/fogcast/engine.py) (`FogcastCorridorEngine.evaluate`)

- **Responsibility:** Deterministically propagate a single fog disruption seed delay forward across the affected service's known chronological legs while leaving other corridor services untouched.
- **Inputs & Defaults:** `ScenarioContext` (`disruption`, `service_timeline`, `source_freshness_metadata`), `propagation_factor=0.85`, `recovery_allowance_minutes=4.0`, `hard_delay_cap_minutes=240.0`, `min_dwell_minutes=2`, `generated_at: str | None`.
- **Outputs (`EngineResult`):** `affected_stations`, `leg_estimates` (`scheduled_*`, `predicted_*`, `departure_delay_minutes`, `estimated_delay_minutes`, `status`), `propagation_trace`, `parameters`, `note="SCENARIO_ESTIMATE_NOT_STATISTICAL_CI"`.
- **Processing Logic:**
  - Group legs by `service_id` sorted by `leg_index`. Non-affected services emit `0.0m` (`UNAFFECTED_NO_CROSS_SERVICE_PROPAGATION`). If `seed_delay_minutes == 0.0`, all legs emit `0.0m` (`ON_TIME_ZERO_SEED_DELAY`).
  - **Seed leg** (first leg on `affected_service_id` departing `origin_station_id`):
    - `seed_departure_delay = min(seed_delay_minutes, hard_delay_cap_minutes)`
    - `seed_arrival_delay = seed_departure_delay` *(propagation factor and recovery are not applied to the seed leg)*.
  - **Subsequent legs** on the same service (if continuous: `leg.from_station_id == prev_leg.to_station_id`):
    - `absorbable_dwell_slack = max(0, prev_leg.scheduled_dwell_minutes - min_dwell_minutes)`
    - `next_departure_delay = min(hard_delay_cap_minutes, max(0.0, prev_arr_delay * propagation_factor - recovery_allowance_minutes - absorbable_dwell_slack))`
    - `next_arrival_delay = next_departure_delay`
    - Status is `PROPAGATED` if delay > `0`, else `RECOVERED`.
- **Dependencies:** Pure Python `datetime.timedelta`, `math`, `ScenarioContext`. Zero upstream engine dependencies.
- **Error & Failure Behavior:** Negative, bool, `NaN`, or `Inf` parameters raise `ContractValidationError("INVALID_PROPAGATION_PARAMETER")`. Missing seed leg emits `EngineStatus.UNKNOWN` + `"ABSENT_SEED_LEG"`. Multiple candidate seed legs emit `EngineStatus.UNKNOWN` + `"AMBIGUOUS_SEED_LEG"`. Discontinuity (`leg.from_station_id != prev_leg.to_station_id`) stops propagation cleanly (`DISCONNECTED_IN_SERVICE`, `"DISCONNECTED_SERVICE_LEG_GAP"`).
- **Evidence & Telemetry:** Step-by-step arithmetic strings in `propagation_trace`, `warnings` (`SERVICE_TIMELINE_FRESHNESS_*`, `SEED_DELAY_CAPPED`, `DOWNSTREAM_DELAY_CAPPED`), `input_hash`, `source_id`, `source_timestamp`.
- **Limitations:** Cross-service delay propagation is not modelled; outputs are deterministic scenario estimates, not statistical confidence intervals.

---

## Stage 2 — `FOGBRIDGE` (`FOGBRIDGE_TRANSFER_RISK_V2`)

Implementation: [`backend/src/railfrost/engines/fogbridge/engine.py`](../backend/src/railfrost/engines/fogbridge/engine.py) (`FogbridgeTransferEngine.evaluate`)

- **Responsibility:** Compute exact remaining transfer time, net buffer after minimum transfer policy, and prototype connection risk band.
- **Inputs:** `ScenarioContext` (`transfer_requirements`), `fogcast_result: EngineResult`, `generated_at: str | None`.
- **Outputs (`EngineResult`):** `from_service_id`, `to_service_id`, `transfer_station_id`, `predicted_arrival_utc`, `connecting_departure_utc`, `remaining_transfer_minutes`, `minimum_transfer_minutes`, `buffer_after_minimum`, `risk_band` (`SAFE | TIGHT | AT_RISK | UNKNOWN`), `arithmetic_trace`, `threshold_disclaimer`.
- **Processing Logic:**
  - Resolve the single leg in `fogcast_result.result["leg_estimates"]` matching `service_id == transfer.from_service_id` and `to_station_id == transfer.transfer_station_id`.
  - `remaining_transfer_minutes = round((connecting_departure_utc - predicted_arrival_utc) / 60s, 2)`
  - `buffer_after_minimum = round(remaining_transfer_minutes - minimum_transfer_minutes, 2)`
  - Classification: `>= 15.0` -> `SAFE`; `0.0 <= buffer < 15.0` -> `TIGHT`; `< 0.0` -> `AT_RISK`.
- **Dependencies:** Upstream `FOGCAST` `EngineResult` and `ScenarioContext.transfer_requirements`.
- **Error & Failure Behavior:** Returns `EngineStatus.UNKNOWN` (`risk_band="UNKNOWN"`, `buffer_after_minimum="UNKNOWN"`) cleanly on any ambiguity or gap: `UPSTREAM_FOGCAST_UNKNOWN`, `MISSING_ARRIVAL_LEG`, `AMBIGUOUS_ARRIVAL_LEG`, `DISCONNECTED_ARRIVAL_LEG`, or `MISSING_REQUIRED_TRANSFER_TIMING`.
- **Evidence & Telemetry:** Emits `arithmetic_trace`, `threshold_disclaimer`, combined `freshness_status`, `TRANSFER_INPUT_FRESHNESS_*` warnings.
- **Limitations:** Thresholds (`15m`, `0m`) are prototype policy parameters, not official railway transfer guarantees; dynamic platform changes are unmodelled.

---

## Stage 3 — `PLATFORMFLOW` (`PLATFORMFLOW_ZONE_PRESSURE_V2`)

Implementation: [`backend/src/railfrost/engines/platformflow/engine.py`](../backend/src/railfrost/engines/platformflow/engine.py) (`PlatformflowPressureEngine.evaluate`)

- **Responsibility:** Estimate 15-minute time-bucket station-zone occupancy and pressure band from deduplicated arrival/departure leg events, baseline counts, and configured capacities.
- **Inputs & Defaults:** `ScenarioContext` (`zone_baseline_data`, `capacity_metadata`), `fogcast_result`, `window_minutes=15`, `window_start_utc: str | None`, `generated_at: str | None`.
- **Outputs (`EngineResult`):** `window_minutes`, `window_start_utc`, `zone_count`, `unknown_zone_count`, `field_units`, `zone_estimates` (per-zone `estimated_occupancy`, `configured_capacity`, `pressure_ratio`, `pressure_band`, `counted_arrival_events`, `counted_departure_events`, `reason_code`).
- **Processing Logic:**
  - Deduplicate `leg_estimates` strictly by `(event_kind, service_id, leg_index, station_id, utc_ts)` (`_dedupe_station_events`), never collapsing distinct `ARRIVAL` and `DEPARTURE` events at the same timestamp, and ignoring `DISCONNECTED_IN_SERVICE` legs.
  - Validate positive finite `configured_capacity`, non-negative `occupancy_baseline`, positive `average_group_size`, and non-negative `estimated_exits_per_window`.
  - Compute `raw_occ = baseline + arrivals_t * average_group_size - departures_t * average_group_size - exits`; clamp `clamped_occ = round(min(capacity, max(0.0, raw_occ)), 2)`; `pressure_ratio = round(clamped_occ / capacity, 4)`.
  - Pressure bands: `< 0.60` `NORMAL`; `< 0.80` `BUSY`; `< 0.95` `HIGH`; `>= 0.95` `CRITICAL`.
- **Dependencies:** Upstream `FOGCAST` `leg_estimates`, `ScenarioContext` capacity & baseline fixtures.
- **Error & Failure Behavior:** Invalid `window_minutes` (bool, `<= 0`) raises `ContractValidationError("INVALID_WINDOW_MINUTES")`. Missing/invalid/`"UNKNOWN"` capacity, zero capacity, missing baseline, or invalid/`"UNKNOWN"` baseline/group size/exits sets that zone strictly to `pressure_band="UNKNOWN"`, `estimated_occupancy="UNKNOWN"`, and `pressure_ratio=None` without dividing by zero. If all zones are `UNKNOWN` (or `fogcast_result` is `UNKNOWN`), overall status becomes `EngineStatus.UNKNOWN`.
- **Evidence & Telemetry:** Explicit `FIELD_UNITS`, sorted `counted_arrival_events`/`counted_departure_events`, per-zone `reason_code`, and `ZONE_OR_FLOW_FRESHNESS_*` warnings.
- **Limitations:** Simulated time-bucket conservation model only, not live CCTV/gate sensor counts; missing capacity never fabricates percentages.

---

## Stage 4 — `JOURNEYGUARD` (`JOURNEYGUARD_ACCESSIBLE_ROUTING_V2`)

Implementation: [`backend/src/railfrost/engines/journeyguard/engine.py`](../backend/src/railfrost/engines/journeyguard/engine.py) (`JourneyguardRoutingEngine.evaluate`)

- **Responsibility:** Compute an explainable, deterministic station path enforcing accessibility constraints strictly ahead of crowd preference weights.
- **Inputs:** `ScenarioContext` (`station_graph_ref`, `passenger_routing_preferences`), `station_graph`, `platformflow_result`, `origin_node_id`, `destination_node_id`, `generated_at: str | None`.
- **Outputs (`EngineResult`):** `station_id`, `origin_node_id`, `destination_node_id`, `step_free_required`, `avoid_crowded_zones`, `route_status` (`ROUTE_FOUND | NO_KNOWN_STEP_FREE_ROUTE | NO_KNOWN_ROUTE`), `reason_code`, `total_walk_minutes`, `total_preference_cost`, `steps`, `excluded_unknown_edges`, `excluded_inaccessible_edges`, `excluded_unavailable_edges`, `penalty_note`.
- **Processing Logic:**
  - Filter graph before search: exclude all `UNAVAILABLE` and `UNKNOWN` edges/endpoint nodes unconditionally. If `step_free_required=True`, exclude non-`step_free` edges, `stairs` nodes, and any `lift`/`ramp` whose `availability_status != "AVAILABLE"`.
  - When `avoid_crowded_zones=True`, add destination zone weights (`NORMAL: 0.0`, `BUSY: 1.0`, `HIGH: 3.0`, `CRITICAL: 6.0`, `UNKNOWN: 0.5`). Note weights are preference values, not real minutes.
  - Run deterministic Dijkstra ranked lexicographically by `(preference_cost, walk_minutes, step_count, edge_id_tuple)` (`heapq` + sorted adjacency `(edge_id, to_node)`).
- **Dependencies:** `station_graph` fixture (from private S3 in Lambda) + `PLATFORMFLOW` `zone_estimates`.
- **Error & Failure Behavior:** Invalid `station_graph`, missing `walk_minutes`, negative/`NaN`/`Inf` edge weights, non-boolean `step_free`, or invalid availability raise `ContractValidationError("INVALID_STATION_GRAPH")`. Missing endpoint nodes or disconnected filtered graphs return `EngineStatus.UNKNOWN` with `route_status="NO_KNOWN_STEP_FREE_ROUTE"` (or `"NO_KNOWN_ROUTE"`), `steps=[]`, and sorted excluded-edge lists.
- **Evidence & Telemetry:** Step list carrying `edge_id`, `walk_minutes`, `crowd_preference_penalty`, `step_free`, `availability_status`, `target_pressure_band`, `target_staffing_status`, plus `EXCLUDED_UNKNOWN_FACILITY_EDGES` warnings.
- **Limitations:** Crowd penalties are uncalibrated prototype weights, not measured walking durations; `UNKNOWN` facilities/staffing are never assumed operational.

---

## Stage 5 — `ALERT GATE` (`ALERT_GATE_ELIGIBILITY_POLICY_V2`)

Implementation: [`backend/src/railfrost/engines/alert_gate/engine.py`](../backend/src/railfrost/engines/alert_gate/engine.py) (`AlertGatePolicyEvaluator.evaluate`)

- **Responsibility:** Enforce the locked six-priority policy evaluating passenger-information eligibility while never dispatching messages itself.
- **Inputs & Outputs:** Consumes all four upstream `EngineResult` objects, `ScenarioContext`, and `sns_transport_enabled` flag -> outputs `decision` (`PASSENGER_INFO | REVIEW_REQUIRED | SUPPRESS | UNKNOWN`), `notification_eligible`, `dispatch_status="NOT_DISPATCHED_POLICY_ONLY"`, `delivered=False`, `priority_evaluated`, `reason_codes`, `priority_4_flags`, `connection_notice`, `route_guidance`, and `crowd_advisory`.
- **Processing Logic (Locked Top-to-Bottom 6-Priority Table, `V2_6_PRIORITY_LOCKED`):**
  1. **Priority 1 (`SUPPRESS`):** Upstream `ERROR`, wrong engine slot, `input_hash`/version drift, `FOGCAST=UNKNOWN` paired with `OK` downstream (`FOGBRIDGE`/`PLATFORMFLOW`), buffer-to-band mismatch, or step-free route containing non-`step_free`/unverified edges.
  2. **Priority 2 (`SUPPRESS`):** Aggregate critical `freshness_status == STALE`.
  3. **Priority 3 (`REVIEW_REQUIRED` or `UNKNOWN`):** `step_free_blocked_or_unknown` OR `(has_unknown_freshness and fogbridge_unknown)` -> `REVIEW_REQUIRED` when step-free blocked or `material_risk`, else `UNKNOWN`.
  4. **Priority 4 (`REVIEW_REQUIRED`):** Explicit boolean grouping `(risk_band in {AT_RISK, TIGHT} or HIGH/CRITICAL pressure)` **AND** `(route_status != ROUTE_FOUND or unknown freshness or unknown pressure)`.
  5. **Priority 5 (`UNKNOWN`):** Remaining `fogbridge_unknown` or `has_unknown_freshness`.
  6. **Priority 6 (`PASSENGER_INFO`):** Eligible when all required upstream signals pass cleanly (`ELIGIBLE_DETERMINISTIC_NOTICE`).
  - Withholds `route_guidance.steps` whenever `route_status != "ROUTE_FOUND"` or notice is withheld; withholds `crowd_advisory` whenever any zone pressure is `UNKNOWN`.
- **Dependencies:** All 4 upstream `EngineResult` instances + `ScenarioContext`. Zero network or AWS calls.
- **Error & Failure Behavior:** Contradictory upstream results are caught safely at Priority 1 (`SUPPRESS`) rather than failing silently or crashing notification policies.
- **Evidence & Telemetry:** Records `priority_evaluated`, `priority_4_flags` (`material_risk`, `incomplete_context`, `triggered`), `input_freshness_summary`, and `reason_codes`.
- **Limitations:** Strictly evaluates policy (`NOT_DISPATCHED_POLICY_ONLY`, `delivered: false`). Eligibility never implies delivery to any passenger device.
