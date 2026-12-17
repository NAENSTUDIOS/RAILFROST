# RAILFROST v2.0 — System Architecture

> [!NOTE]
> **Current Implementation State (Phase 3A):** The pure-Python engines (`FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, `Alert Gate`), coupled orchestrator, AWS Lambda handlers (`api/lambda_handler.py`, `events/worker_handler.py`), DynamoDB/S3/EventBridge adapters, Powertools `3.42.1` integration, and SAM infrastructure definition are implemented locally and tested offline with Botocore Stubber / mocks. **No AWS resources have been created or deployed.**

---

## 1. Architectural Pattern: Modular Monolith + Async AWS Pipeline

RAILFROST uses a **modular monolith intelligence core** behind an **asynchronous, event-driven AWS serverless pipeline** targeted at `ap-south-1` (Mumbai):

- The four engines (`FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`) and `Alert Gate` remain pure Python `3.12` modules with zero AWS SDK (`boto3`), filesystem, network, random, or wall-clock dependencies.
- All cloud orchestration, persistence, queue handling, logging, and optional alert transport live in dedicated adapter modules (`api/`, `events/`, `repositories/`) outside `engines/`.
- A single versioned worker invocation runs all four engines plus the Alert Gate deterministically to produce one complete, traceable result bundle without microservice network hops or distributed race conditions.

---

## 2. Target AWS Architecture (`ap-south-1`)

```text
Passenger / Operator React + TypeScript UI
   | HTTPS
   v
AWS Amplify Hosting (only after explicit deployment approval)
   |
   v
Amazon API Gateway HTTP API
   |
   +--> Command Lambda ---- Amazon Cognito JWT authorizer (/v1/operator/* routes)
   |       |
   |       +--> DynamoDB (initial SCENARIO#<id> / META state: ACCEPTED)
   |       +--> EventBridge custom bus: ScenarioRequested
   |
   v
EventBridge Rule -> Amazon SQS Queue -> Python 3.12 Worker Lambda
                        |                 |
                        |                 +-- AWS Lambda Powertools v3.x (structured logging, SQS batch, DynamoDB idempotency)
                        |                 +-- 1. FOGCAST
                        |                 +-- 2. FOGBRIDGE
                        |                 +-- 3. PLATFORMFLOW
                        |                 +-- 4. JOURNEYGUARD
                        |                 +-- 5. Alert Gate
                        |                 +-- DynamoDB writes (META, RESULT#SUMMARY, ENGINE#*, EVENT#* idempotency)
                        |                 +-- Amazon SNS publish (optional, disabled unless cost-approved; no SMS/WhatsApp)
                        |
                        +--> Dead-Letter Queue (SQS DLQ after bounded retries)

Supporting Services:
- Amazon DynamoDB: single-table, PAY_PER_REQUEST (on-demand) only, 7-day asynchronous TTL (`expires_at`)
- Amazon S3: private bucket, versioning enabled, public access blocked, encrypted at rest, prefix-scoped fixture reads
- Amazon CloudWatch: structured JSON logs, minimal metrics/alarms (DLQ depth, lambda errors), 7-day log retention

Excluded Services (Prohibited by Architecture Lock):
- No NAT Gateway, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, or provisioned DynamoDB.
```

---

## 3. Component Responsibilities & Event Flow

1. **API Layer (`API Gateway HTTP API` + `Command Lambda`)**:
   - Public passenger/scenario routes (`POST /v1/scenarios`, `GET /v1/scenarios/{scenarioId}`, `GET /v1/corridors/{corridorId}`, `GET /v1/stations/{stationId}/zones`) validate opaque IDs, payload bounds, and UTC ISO-8601 timestamps; return no stack traces, secrets, or internal ARNs.
   - Operator routes (`GET /v1/operator/overview`, `POST /v1/operator/scenarios/{id}/acknowledge`) require a valid Cognito JWT with the operator role.
   - On `POST /v1/scenarios`, Command Lambda validates the input schema, builds an immutable `ScenarioContext` with canonical `input_hash`, writes `PK=SCENARIO#<id>, SK=META` (`ACCEPTED`), and publishes a `ScenarioRequested` event to the custom EventBridge bus.
2. **Async Queueing (`EventBridge` -> `SQS` + `DLQ`)**:
   - EventBridge rule routes `ScenarioRequested` strictly to the dedicated SQS processing queue.
   - SQS visibility timeout exceeds maximum expected Worker Lambda execution time.
   - Bounded `maxReceiveCount` redrive policy moves repeated failures to the DLQ for operator visibility.
3. **Worker Execution (`Worker Lambda`, Python 3.12 + Powertools v3.x)**:
   - Uses Powertools partial batch response (`ReportBatchItemFailures`, `raise_on_entire_batch_failure=False`) so one failed record in a batch does not force replay of successful records.
   - Uses Powertools DynamoDB-backed idempotency (`PK=EVENT#IDEMPOTENCY`, `SK=ScenarioRequested#<sha256_event_id>`, payload validation hash over `ScenarioRequested` detail) so duplicate deliveries under AWS **at-least-once** semantics return prior state or reject changed payloads (`IdempotencyValidationError`) without duplicating stored outputs or alerts.
   - Reads versioned fixtures strictly from private S3 via `S3FixtureRepository` in AWS Lambda execution (never falls back silently to local `datasets/`).
   - Tracks real pipeline telemetry stages (`COMMAND_ACCEPTED`, `EVENTBRIDGE_PUBLISH_ACCEPTED`/`FAILED`, `SQS_MESSAGE_RECEIVED`, `WORKER_STARTED`, `RETRY_PENDING`, `ENGINE_EXECUTION_COMPLETED`, `RESULTS_PERSISTED`, `SCENARIO_COMPLETED`/`SCENARIO_FAILED`, `SQS_DLQ_ARCHIVED`, `OPERATOR_RECOVERY_REQUESTED`) only when each backing step genuinely succeeds.
   - Distinguishes recoverable retry attempts (`ApproximateReceiveCount < maxReceiveCount=3` -> nonterminal `RETRY_PENDING` + `batchItemFailures`) from exhausted/non-recoverable terminal `FAILED` outcomes; attaches `ScenarioDlqTrigger` on existing `WorkerFunction` to archive DLQ exhaustion into `INDEX#DLQ` and prevent unrecovered `FAILED -> COMPLETE` or `COMPLETE -> FAILED` overwrites.
   - Executes the coupled engine chain sequentially and writes conditional DynamoDB updates so partial failures never transition `META` to `COMPLETE`.

---

## 4. Coupled Engine Execution Sequence

1. **FOGCAST**: Consumes `ScenarioContext`, corridor service graph, seed delay, and propagation settings -> emits leg arrival/departure predictions and propagation trace.
2. **FOGBRIDGE**: Consumes FOGCAST predicted arrivals + connecting service schedule + minimum transfer policy -> emits transfer buffer arithmetic and risk band.
3. **PLATFORMFLOW**: Consumes FOGCAST arrivals/departures + zone baseline counts + known capacities -> emits zone occupancy/pressure band or `UNKNOWN`.
4. **JOURNEYGUARD**: Consumes station graph + passenger routing preference + known facility/edge availability + PLATFORMFLOW pressure context -> emits candidate path/steps (`NO_KNOWN_STEP_FREE_ROUTE` / `UNKNOWN` if no verified step-free path exists).
5. **Alert Gate**: Consumes all four `EngineResult` objects plus freshness/provenance summary -> emits `PASSENGER_INFO`, `REVIEW_REQUIRED`, `SUPPRESS`, or `UNKNOWN` with reason codes.

Coupling is strictly one-way data dependency per invocation; recursive loops or feedback from `JOURNEYGUARD` back into `FOGCAST` are prohibited.

---

## 5. Security, Retry, Idempotency & Failure Handling

| Failure Condition | Required System Behavior |
| :--- | :--- |
| EventBridge / SQS publish failure | Preserve initial request state truthfully (`FAILED` or `ACCEPTED_DEGRADED` per boundary), expose failure without faking completion, retry only within bounded policy. |
| Worker exception | Emit structured JSON log, return failed batch item ID for bounded SQS retry (`RETRY_PENDING` when `ApproximateReceiveCount < 3` and recoverable); archive via `ScenarioDlqTrigger` (`INDEX#DLQ`) into terminal `FAILED` upon exhaustion without ever clobbering `COMPLETE` state or allowing unrecovered `FAILED -> COMPLETE`. |
| Duplicate event delivery | DynamoDB Powertools idempotency record (`PK=EVENT#IDEMPOTENCY`, `SK=ScenarioRequested#<sha256>`) + conditional writes ensure no duplicate results or duplicate notifications; changed payload with same `event_id` raises `IdempotencyValidationError`. Delivery semantics are documented truthfully as **at-least-once with idempotent effects** (never "exactly-once"). |
| Stale or missing input timestamps | Freshness policy marks source `STALE` or `UNKNOWN`; Alert Gate downgrades or suppresses passenger advice. |
| Unknown capacity or lift/ramp status | `PLATFORMFLOW` and `JOURNEYGUARD` emit `UNKNOWN` / exclude unknown facilities; never fabricate numbers or paths. |
| SNS disabled or publish fails | Core scenario result still reaches `COMPLETE`; notification dispatch status is recorded truthfully as `DISABLED` or `FAILED`. |
| AWS deployment not approved | Local end-to-end simulation mode runs the same pure-Python contracts and clearly labels UI telemetry as `LOCAL SIMULATION`. |

---

## 6. DynamoDB Single-Table Key Design

- **Billing Mode:** `PAY_PER_REQUEST` (on-demand only)
- **TTL Attribute:** `expires_at` (Unix epoch seconds; 7-day retention for ephemeral scenario/idempotency records; TTL deletion is asynchronous, not an exact-time erasure guarantee)

| Entity | PK | SK | Notes |
| :--- | :--- | :--- | :--- |
| Scenario Metadata | `SCENARIO#<scenario_id>` | `META` | State (`ACCEPTED`, `PROCESSING`, `RETRY_PENDING`, `COMPLETE`, `FAILED`), `route_query`, `pipeline_telemetry`, `retry_count`, `dlq_archived`, `scenario_context`, `input_hash`, `expires_at`. |
| Summary & Alert Gate | `SCENARIO#<scenario_id>` | `RESULT#SUMMARY` | Overall provenance envelope + Alert Gate decision, duration, & summary fields. |
| FOGCAST Result | `SCENARIO#<scenario_id>` | `ENGINE#FOGCAST` | `EngineResult` payload + attribution + provenance. |
| FOGBRIDGE Result | `SCENARIO#<scenario_id>` | `ENGINE#FOGBRIDGE` | `EngineResult` payload + attribution + provenance. |
| PLATFORMFLOW Result | `SCENARIO#<scenario_id>` | `ENGINE#PLATFORMFLOW` | `EngineResult` payload + attribution + provenance. |
| JOURNEYGUARD Result | `SCENARIO#<scenario_id>` | `ENGINE#JOURNEYGUARD` | `EngineResult` payload + attribution + provenance. |
| Alert Gate Result | `SCENARIO#<scenario_id>` | `ENGINE#ALERT_GATE` | `EngineResult` payload (`NOT_DISPATCHED_POLICY_ONLY`) + provenance. |
| Chronological Overview Index | `INDEX#SCENARIOS` | `<occurred_at>#<scenario_id>` | Zero-scan `Query` index for `/v1/operator/overview` with 7-day `expires_at`. |
| DLQ Exhaustion Archive Index | `INDEX#DLQ` | `<archived_at>#<scenario_or_raw_id>` | Zero-scan `Query` index recording DLQ redrive exhaustion with 7-day `expires_at`. |
| Powertools Event Idempotency | `EVENT#IDEMPOTENCY` | `ScenarioRequested#<sha256>` | Powertools `3.42.1` idempotency store (`idempotency_status`, `in_progress_expiration`, `idempotency_validation`, 7-day `expires_at`). |
| Optional API Key Reservation | `IDEMPOTENCY#API` | `KEY#<client_key>` | Conditional HTTP `Idempotency-Key` reservation (`409` on hash conflict, 7-day `expires_at`). |
