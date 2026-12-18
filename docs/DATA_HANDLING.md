# Data Handling, Provenance & Privacy — RAILFROST v2.0

This specification summarizes how synthetic datasets, canonical provenance, UTC/IST timestamps, freshness classification, explicit `UNKNOWN` preservation, and PII blocking work across [`constants.py`](../backend/src/railfrost/domain/constants.py), [`freshness.py`](../backend/src/railfrost/provenance/freshness.py), [`hashing.py`](../backend/src/railfrost/provenance/hashing.py), [`scenario.py`](../backend/src/railfrost/schemas/scenario.py), [`s3_fixtures.py`](../backend/src/railfrost/repositories/s3_fixtures.py), and [`datasets/demo-corridor-v1/`](../datasets/demo-corridor-v1/README.md). See also [`DATA_PROVENANCE.md`](DATA_PROVENANCE.md).

---

## 1. Synthetic Corridor Fixtures (`demo-corridor-v1`)

All demonstration timetables, station graphs, zone capacities, and baseline counts are **versioned static fixtures (`DEMO_DATA`)** stored under [`datasets/demo-corridor-v1/`](../datasets/demo-corridor-v1/README.md) (`dataset_metadata.json`, `stations.json`, `services.json`, `station_graphs.json`, `baseline_counts.json`).

- **Non-Railway Disclosure:** Services (`DEMO-SVC-101`, `201`, `901`) and stations (`DEMO-STN-01`–`06`) are entirely synthetic; RAILFROST has zero affiliation or runtime connection with Indian Railways, NTES, or CRIS.
- **Strict S3 Loading (`S3FixtureRepository`):** In AWS Lambda execution, fixtures load strictly via TLS `s3:GetObject` under prefix `demo-corridor-v1/`, validate `dataset_version`, `data_mode == "DEMO_DATA"`, required keys, UTC timestamps, and `limitations`, and raise `DatasetLoadError` on missing objects without local fallback.

---

## 2. Canonical Provenance & `input_hash` Rules

Every API envelope, `EngineResult`, and DynamoDB `RESULT#SUMMARY` carries all **7 required provenance fields**:

1. `data_mode`: `"SIMULATED" | "ESTIMATED_SIMULATION" | "DEMO_DATA"`
2. `dataset_version`: Locked `"demo-corridor-v1"`
3. `engine_bundle_version`: Locked `"2.0.0"`
4. `generated_at`: UTC ISO-8601 (`Z`) backend generation time (rendered as `IST` in UI via `formatUtcToIstLabel` while retaining raw UTC contracts)
5. `input_hash`: Lowercase 64-char SHA-256 over canonical JSON (`sort_keys=True`, compact separators) of normalized `ScenarioContext` inputs plus locked versions — volatile request/trace IDs never alter `input_hash`
6. `freshness_status`: `"FRESH" | "STALE" | "UNKNOWN"`
7. `limitations`: Explicit non-empty list of scope and prototype limitations

---

## 3. Freshness Classification & `UNKNOWN` Preservation

- **UTC Normalization & Future-Skew Guard (`freshness.py`):** Naive datetimes without timezone/offset are rejected. Timestamps more than `DEFAULT_MAX_FUTURE_SKEW_SECONDS` (`60s`) ahead of evaluation reference time are rejected (`ContractValidationError`).
- **Source Age Threshold:** Any source older than `DEFAULT_MAX_SOURCE_AGE_SECONDS` (`900s` / 15 minutes) classifies as `STALE`; missing/null/`"UNKNOWN"` source IDs or timestamps classify as `UNKNOWN`; otherwise `FRESH`.
- **Worst-Case Aggregation:** `STALE > UNKNOWN > FRESH`. Any single stale source marks overall `freshness_status = "STALE"`, prompting Alert Gate Priority 2 `SUPPRESS`.
- **Explicit `UNKNOWN` Retention:** Deliberate unknowns in `demo-corridor-v1` (such as `DEMO-STN-03 / ZONE-WAITING-ANNEX` capacity `"UNKNOWN"`, `DEMO-STN-02 / ZONE-HOLDING` baseline `"UNKNOWN"`, and `NODE-LIFT-PF2` availability `"UNKNOWN"`) remain `"UNKNOWN"` end-to-end and trigger `NO_KNOWN_STEP_FREE_ROUTE` / `pressure_band = "UNKNOWN"` rather than estimated numbers.

---

## 4. PII Rejection & Retention Boundaries

- **Recursive Input Blocker (`assert_no_forbidden_pii`):** Rejects `27` exact `FORBIDDEN_PII_KEYS` and `15` `FORBIDDEN_PII_TOKENS` (`pnr`, `phone`, `mobile`, `email`, `gps`, `latitude`, `longitude`, `aadhaar`, `diagnosis`, `medical`, `disability`, `ticket`, `face_id`, `passenger_name`, `full_name`) across API bodies, `ScenarioContext`, S3 datasets, and SQS/EventBridge records while avoiding false positives on `station_name`.
- **7-Day Ephemeral Lifecycle:** DynamoDB items set `expires_at` (`7 * 86400s` epoch TTL), CloudWatch LogGroups enforce `RetentionInDays: 7`, and SQS queues enforce `604800s` (`7` days) retention.
