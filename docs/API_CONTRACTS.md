# RAILFROST v2.0 — API & Event Contracts

> [!NOTE]
> These contracts reflect the Phase 3A AWS backend implementation (`schema_version = "2.0.0"`, `railfrost.api.lambda_handler`, `railfrost.events.worker_handler`). No AWS deployment has been executed yet.

---

## 1. Planned HTTP API Endpoints (API Gateway HTTP API)

All timestamps in requests and responses use **UTC ISO-8601** (`Z`). All server-generated IDs (`scenario_id`, `event_id`) are opaque, validated strings. Every response includes the standard provenance envelope (`data_mode`, `dataset_version`, `engine_bundle_version`, `generated_at`, `input_hash`, `freshness_status`, `limitations`). Public endpoints never expose stack traces, internal AWS resource ARNs, or secrets.

| Method & Path | Auth | Contract Behavior |
| :--- | :--- | :--- |
| `POST /v1/scenarios` | **Cognito JWT (provisioned user via `OperatorJwtAuthorizer`)** | Validate JWT (`sub` required) and payload against `ScenarioContext` rules, reject PII/malformed/negative delays/skewed timestamps, compute canonical `input_hash`, persist initial `META` (`ACCEPTED`), publish `ScenarioRequested`, return `{ scenario_id, state: "ACCEPTED", provenance }`. Unauthenticated calls receive `401`. |
| `GET /v1/scenarios/{scenarioId}` | Public read-only | Validate opaque `scenarioId`; return `{ scenario_id, state: "ACCEPTED \| PROCESSING \| COMPLETE \| FAILED", engines: { fogcast, fogbridge, platformflow, journeyguard }, alert_gate, provenance }`. |
| `GET /v1/corridors/{corridorId}` | Public read-only | Return versioned static corridor topology and service schedules from `demo-corridor-v1` with `DEMO_DATA` provenance. |
| `GET /v1/stations/{stationId}/zones` | Public read-only | Return versioned station zone metadata, configured capacities (or `"UNKNOWN"`), and baseline fixture metadata with `DEMO_DATA` provenance. |
| `GET /v1/operator/overview` | **Cognito JWT + `operator` role** | Return aggregated scenario status summaries, stale/unknown evidence counts, DLQ/alert attention queue, and provenance. Unauthenticated or non-operator requests receive `401` / `403`. |
| `POST /v1/operator/scenarios/{id}/acknowledge` | **Cognito JWT + `operator` role** | Record an operator demo acknowledgement (`acknowledged_by_sub`, `acknowledged_at`, `note`) on an existing scenario. Does **not** dispatch railway commands or alter engine physics. |

---

## 2. EventBridge `ScenarioRequested` Contract

Published by the Command Lambda to the custom EventBridge bus (`ScenarioRequested`) and routed to SQS:

```json
{
  "event_id": "evt_01J...",
  "event_type": "ScenarioRequested",
  "schema_version": "2.0.0",
  "scenario_id": "scn_01J...",
  "occurred_at": "2026-12-17T05:18:00Z",
  "data_mode": "SIMULATED",
  "corridor_id": "DEMO-FOG-CORRIDOR-1",
  "disruption": {
    "disruption_type": "DENSE_WINTER_FOG",
    "severity": "HIGH",
    "seed_delay_minutes": 45,
    "origin_station_id": "DEMO-STN-01",
    "affected_service_id": "DEMO-SVC-101"
  },
  "dataset_version": "demo-corridor-v1",
  "engine_bundle_version": "2.0.0",
  "input_hash": "64-char-sha256-hex"
}
```

### Idempotency Key Rule
- Duplicate replay events use the logical `event_id` (or deterministic key derived from `scenario_id` + `input_hash` + `engine_bundle_version` + `dataset_version`) stored at `PK=EVENT#<event_id>, SK=IDEMPOTENCY` with 7-day TTL (`expires_at`).

---

## 3. Core Data Contracts Overview

### `ScenarioContext` (Immutable Input Contract — `backend/src/railfrost/schemas/scenario.py`)
Every field below is required by the Phase 1 specification:
- `scenario_id: str` — Opaque scenario identifier.
- `corridor_id: str` — Target corridor identifier (e.g., `"DEMO-FOG-CORRIDOR-1"`).
- `occurred_at: str` — UTC ISO-8601 timestamp when the scenario event occurred.
- `disruption: DisruptionSpec` — `disruption_type`, `severity` (`LOW | MODERATE | HIGH | SEVERE`), `seed_delay_minutes` (`>= 0`), `origin_station_id`, `affected_service_id`.
- `service_timeline: tuple[ServiceLegSnapshot, ...]` — Ordered scheduled service legs, dwell/turnaround metadata, and connecting service references.
- `station_graph_ref: StationGraphReference` — Reference to versioned station graph (`station_id`, `graph_version`, `dataset_version`, `source_id`, `source_timestamp`).
- `transfer_requirements: TransferRequirement` — Origin service, connecting service, transfer station, `minimum_transfer_minutes`, and policy/source metadata.
- `passenger_routing_preferences: PassengerRoutingPreferences` — Strictly optional, non-PII session preferences (`step_free_required: bool`, `avoid_crowded_zones: bool`).
- `zone_baseline_data: tuple[ZoneBaselineSnapshot, ...]` — Per-zone baseline occupancy (`int | "UNKNOWN"`), `average_group_size`, `estimated_exits_per_window`, and source timestamp.
- `capacity_metadata: tuple[ZoneCapacityMetadata, ...]` — Per-zone `configured_capacity` (`int | "UNKNOWN"`), unit, and fixture source metadata.
- `source_freshness_metadata: tuple[SourceFreshnessRecord, ...]` — Explicit source IDs, UTC source timestamps (or `None`/`"UNKNOWN"`), configured `max_age_seconds`, and evaluated `FreshnessStatus`.
- `data_mode: DataMode` — `SIMULATED | ESTIMATED_SIMULATION | DEMO_DATA`.
- `dataset_version: str` — Locked to `"demo-corridor-v1"` for Phase 1.
- `engine_bundle_version: str` — Locked to `"2.0.0"`.
- `input_hash: str` — Canonical SHA-256 hex digest over normalized scenario inputs + versions.

### `EngineResult` (Common Output Contract — `backend/src/railfrost/schemas/results.py`)
Every engine and Alert Gate output must serialize to:
- `engine_name: EngineName` — `FOGCAST | FOGBRIDGE | PLATFORMFLOW | JOURNEYGUARD | ALERT_GATE`.
- `engine_version: str` — `"2.0.0"`.
- `status: EngineStatus` — `OK | UNKNOWN | PASSENGER_INFO | REVIEW_REQUIRED | SUPPRESS | ERROR`.
- `result: dict[str, Any]` — Deterministic, engine-specific JSON-serializable payload.
- `explanation: str` — Human-readable deterministic explanation including rule/arithmetic summary.
- `warnings: tuple[str, ...]` — Non-fatal cautions (e.g., `"EXCLUDED_UNKNOWN_LIFT"`).
- `limitations: tuple[str, ...]` — Explicit known limitations (must never be omitted).
- `generated_at: str` — UTC ISO-8601 generation timestamp.
- `data_mode`, `dataset_version`, `engine_bundle_version`, `input_hash`, `freshness_status` — Top-level and nested inside `provenance: ProvenanceEnvelope`.
- `attribution: OutputAttribution` — `source_id`, `source_timestamp`, `schema_version`, `engine_version`, `rule_id`.


---

## 4. Phase 3A Endpoint Specifications (`lambda_handler.py`)

Every endpoint enforces opaque ID validation, UTC ISO-8601 normalization, PII rejection, zero stack-trace/secret disclosure on errors, and all 7 provenance fields (`data_mode`, `dataset_version`, `engine_bundle_version`, `generated_at`, `input_hash`, `freshness_status`, `limitations`).

| Method & Route | Auth Requirement | Request Schema / Headers | Success Response | Error Responses | Provenance Behavior |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `POST /v1/scenarios` | **Cognito JWT (provisioned user via `OperatorJwtAuthorizer` + `_require_authenticated_jwt` `sub` check; any admin-provisioned Cognito user)**; `Idempotency-Key` optional header | `Authorization: Bearer <idToken>`, `Content-Type: application/json`; max `65,536` UTF-8 bytes; `{corridor_id, disruption, occurred_at?, passenger_routing_preferences?, origin_node_id?, destination_node_id?, data_mode?, dataset_version?, engine_bundle_version?, include_unknown_fixtures?, service_source_timestamp?, station_graph_id?}` | `202 Accepted` with `scenario_id`, `state=ACCEPTED`, `event_id`, `eventbridge_event_id`, `pipeline_telemetry`, provenance (only after DynamoDB `META` + EventBridge `PutEvents` entry succeed) | `401` missing/invalid Cognito JWT; `400` invalid schema/version/node/PII; `409` `Idempotency-Key` conflict or failed prior attempt; `413` payload too large; `415` non-JSON; `502` EventBridge `PutEvents` entry failure (transitions `META` to `FAILED`) or S3 fixture error; `503` DynamoDB error | Canonical SHA-256 `input_hash` computed over normalized `ScenarioContext`; server timestamp in `generated_at`; dataset freshness & limitations preserved |
| `GET /v1/scenarios/{scenarioId}` | Public read route | Opaque `scenarioId` path parameter | `200 OK` with `scenario_id`, `state` (`ACCEPTED \| PROCESSING \| RETRY_PENDING \| COMPLETE \| FAILED`), `retry_count`, `dlq_archived`, `pipeline_telemetry`, `route_query`, `operator_acknowledgements`, provenance, and `bundle` (`summary` + 5 `engines` including `ENGINE#ALERT_GATE`) when `COMPLETE` | `400` invalid `scenarioId`; `404` unknown `scenarioId`; `503` DynamoDB error | Returns persisted `summary`/`meta` provenance + per-engine provenance envelopes identically |
| `GET /v1/corridors/{corridorId}` | Public read route | Opaque `corridorId` path parameter; optional `?dataset_version=demo-corridor-v1` | `200 OK` reading strictly from private S3 (`corridor_id`, `corridor_name`, `stations`, `services`, `propagation_defaults`, `default_transfer_policy`, provenance) | `400` invalid ID or unsupported `dataset_version`; `404` unknown corridor; `502` missing/invalid S3 object (zero local fallback) | `data_mode="DEMO_DATA"`, S3 `services.json` freshness evaluation, payload `input_hash`, explicit limitations |
| `GET /v1/stations/{stationId}/zones` | Public read route | Opaque `stationId` path parameter; optional `?dataset_version=demo-corridor-v1` | `200 OK` reading strictly from private S3 (`corridor_id`, `station_id`, `station_name`, `fog_risk_profile`, `zones` with `UNKNOWN` capacities/baselines preserved, provenance) | `400` invalid ID or unsupported `dataset_version`; `404` unknown station; `502` missing/invalid S3 object | `data_mode="DEMO_DATA"`, S3 `baseline_counts.json` freshness evaluation, explicit `UNKNOWN` preservation |
| `GET /v1/operator/overview` | Cognito JWT authorizer + `operator` group claim (`cognito:groups`) | Optional `?limit=1..100` | `200 OK` with chronological `scenarios` (via zero-scan `PK=INDEX#SCENARIOS` `Query`), `count`, `failed_count`, `retry_pending_count`, real SQS + DynamoDB `INDEX#DLQ` `dlq_status`, and provenance | `401` missing/invalid JWT; `403` authenticated user not in `operator` group; `400` invalid `limit`; `503` DynamoDB error | Overview envelope SHA-256 `input_hash`, `data_mode="DEMO_DATA"`, explicit limitations |
| `POST /v1/operator/scenarios/{id}/acknowledge` | Cognito JWT authorizer + `operator` group claim (`cognito:groups`) | `Content-Type: application/json`; `{action?: "ACKNOWLEDGE" \| "REPLAY_DUPLICATE_EVENT" \| "REPROCESS_FAILED_SCENARIO", note: string (1..500 chars, no PII)}` | `200 OK` with `acknowledged=true`, `acknowledged_by_role="operator"` (no sub/PII stored), `action`, plus `replayed_event_id`/`recovery_event_id` & `eventbridge_event_id`, and provenance | `401` missing JWT; `403` missing `operator` group; `400` invalid action/note/PII; `404` missing scenario; `409` recovery requested on non-`FAILED` scenario; `502` EventBridge error | Preserves stored scenario provenance; `REPLAY_DUPLICATE_EVENT` preserves original `event_id`; `REPROCESS_FAILED_SCENARIO` mints a new recovery `event_id` only from terminal `FAILED` |
