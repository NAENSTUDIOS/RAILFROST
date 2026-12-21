# Hackathon Submission Dossier — RAILFROST

## Summary Pitch

**RAILFROST** (*One winter fog disruption. Five deterministic intelligence modules. One freshness-aware AWS serverless pipeline.*) solves cascading uncertainty when dense winter fog delays a train service, compresses transfer margins, increases station-zone crowding, and creates accessibility hazards around unverified lifts or ramps.

---

## Architecture & Engineering Highlights

- **Pure-Python Intelligence Core (`2.0.0`):** `FOGCAST` -> `FOGBRIDGE` -> `PLATFORMFLOW` -> `JOURNEYGUARD` -> `Alert Gate` execute sequentially inside one pure-Python `3.12` orchestrator (`0` AWS SDK, network, filesystem, random, or wall-clock calls inside `engines/`).
- **Event-Driven Serverless Pipeline (`ap-south-1`):** API Gateway HTTP API (`$default`, IP-scrubbed access logs, throttled) -> Command Lambda (`arm64`) -> EventBridge custom bus (`RetryPolicy` + `DeadLetterConfig`) -> SQS + shared DLQ (`ScenarioProcessingDlqPolicy`) -> Worker Lambda (`arm64` + AWS Lambda Powertools `3.42.1` batch/idempotency/metrics) -> Single-table On-Demand DynamoDB (7d TTL) + private TLS/versioned S3 (`demo-corridor-v1`) + CloudWatch (`RAILFROST-Operations-Dashboard`, 4 alarms, 7d retention).
- **Fail-Closed Operator UI & Security:** React `18.3.1` + TypeScript `5.9.3` 3-mode SPA (`Split Live Demo`, `Passenger Mobile`, `Operations Command`) with one-time Cognito `CUSTOM_AUTH` access-code redemption for the designated `operator`, 7 provenance fields (`data_mode`, `dataset_version`, `engine_bundle_version`, `generated_at`, `input_hash`, `freshness_status`, `limitations`), `27` PII key / `15` token rejection, and explicit `UNKNOWN` preservation.
- **Judge Evaluation Access:** Static `/judge` preview uses curated precomputed synthetic snapshots without authentication or API calls. The separate `/judge/workspace` proposal uses its own verified-email Cognito pool, owner-scoped records, transactional quotas, and the existing deterministic worker pipeline. Judge changes are local only and require Founder-approved deployment.

---

## Honest Engineering Status Taxonomy (Verified `2026-12-17`)

| Pillar | Status Classification | Verified Evidence |
| :--- | :--- | :--- |
| Intelligence Engines (`FOGCAST`..`ALERT GATE`) | **`LOCALLY TESTED`** | `102/102` Python `unittest` cases pass across engine, contract, and adapter suites (`0` AWS purity violations) |
| AWS Adapters, Powertools Idempotency, DLQ & SAM IaC | **`LOCALLY TESTED`** *(not yet live AWS)* | Botocore `Stubber` + Powertools `3.42.1` + conditional emulator tests pass; `sam validate --lint` & `sam build` pass (`0` AWS resources created yet) |
| React SPA & Cognito Client | **`LOCALLY TESTED`** | `tsc --noEmit` (Exit `0`), Vitest `14/14`, Vite production build (`@rollup/wasm-node@4.71.1`) |
| Cloud Deployment (`ap-south-1`) & Live End-to-End Proofs | **Pending Approval (`Not DEPLOYED TO AWS`)** | Awaiting Founder authorization of [`FINAL_AWS_DEPLOYMENT_APPROVAL.md`](FINAL_AWS_DEPLOYMENT_APPROVAL.md) and live evidence capture under [`docs/evidence/README.md`](evidence/README.md) |

---

## Explicit Non-Claims & Safety Commitments

- RAILFROST is **not** affiliated with Indian Railways, NTES, or CRIS; all timetable/station data is strictly synthetic (`demo-corridor-v1`).
- Zero live passenger tracking, crowd sensing, PII, or medical disability diagnoses.
- Zero signalling, dispatch, speed, or platform-allocation advice (`dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"`, SNS disabled by default).
- Unknown facility availability or missing capacities always stay `UNKNOWN`.

See [`AI_DISCLOSURE.md`](AI_DISCLOSURE.md) for transparent attribution of AI planning and implementation tools plus pending human review scope.
