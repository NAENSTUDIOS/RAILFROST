# Event & Execution Flows — RAILFROST v2.0

This document details the runtime sequence flows implemented across [`lambda_handler.py`](../backend/src/railfrost/api/lambda_handler.py), [`publisher.py`](../backend/src/railfrost/events/publisher.py), [`worker_handler.py`](../backend/src/railfrost/events/worker_handler.py), and [`dynamo_repo.py`](../backend/src/railfrost/repositories/dynamo_repo.py).

---

## 1. Happy Path: Scenario Creation -> Coupled Execution -> Polling

```mermaid
sequenceDiagram
    autonumber
    participant UI as "React SPA (Cognito JWT for POST / Public GET)"
    participant APIGW as "API Gateway HTTP API"
    participant CMD as "Command Lambda"
    participant S3 as "Private S3 Fixtures"
    participant DDB as "DynamoDB (RailfrostTable)"
    participant EB as "EventBridge (ScenarioBus)"
    participant SQS as "SQS Queue"
    participant WKR as "Worker Lambda + Powertools"
    participant ENG as "5 Coupled Engines"

    UI->>APIGW: POST /v1/scenarios (+ Authorization Bearer Cognito ID token + optional Idempotency-Key)
    APIGW->>APIGW: Validate JWT issuer/audience via OperatorJwtAuthorizer
    APIGW->>CMD: Invoke HTTP API v2 event (with JWT claims)
    CMD->>CMD: Enforce _require_authenticated_jwt (sub), 64KB cap, PII keys, UTC ISO-8601
    CMD->>S3: GetObject demo-corridor-v1/{5 JSON files}
    S3-->>CMD: Corridor fixtures + metadata
    CMD->>CMD: Build immutable ScenarioContext + SHA-256 input_hash
    CMD->>DDB: PutItem META (ACCEPTED) + INDEX#SCENARIOS (+ optional API Idempotency)
    CMD->>EB: PutEvents (source=railfrost.command, detail-type=ScenarioRequested)
    EB-->>CMD: FailedEntryCount == 0 + EventId
    CMD->>DDB: UpdateItem META (EVENTBRIDGE_PUBLISH_ACCEPTED)
    CMD-->>APIGW: 202 Accepted (scenario_id, ACCEPTED, provenance)
    APIGW-->>UI: 202 Accepted -> UI starts polling GET /v1/scenarios/{id}

    EB->>SQS: Deliver via ScenarioRequestedRule (RetryPolicy=3)
    SQS->>WKR: Batch delivery (BatchSize=5, ReportBatchItemFailures)
    WKR->>WKR: Validate envelope + Powertools Idempotency lock (EVENT#IDEMPOTENCY)
    WKR->>DDB: UpdateItem META -> PROCESSING (#state <> COMPLETE AND <> FAILED)
    WKR->>S3: Strict GetObject demo-corridor-v1/* (no local fallback)
    WKR->>ENG: run_coupled_engines (FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE)
    ENG-->>WKR: ScenarioBundleResult (all 7 provenance fields preserved)
    WKR->>DDB: PutItem 5 ENGINE#* + RESULT#SUMMARY + UpdateItem META -> COMPLETE
    WKR->>WKR: Mark Powertools record COMPLETED
    WKR-->>SQS: {"batchItemFailures": []} -> SQS deletes message

    UI->>APIGW: GET /v1/scenarios/{scenarioId} (public read-only)
    APIGW->>CMD: Query(PK=SCENARIO#<id>)
    CMD-->>UI: 200 OK (COMPLETE, summary, 5 engines, pipeline_telemetry, provenance)
```

---

## 2. Failure Path: Transient Retries, SQS Redrive & EventBridge Target DLQ

```mermaid
sequenceDiagram
    autonumber
    participant EB as "EventBridge Rule"
    participant SQS as "SQS Main Queue"
    participant DLQ as "Shared SQS DLQ"
    participant WKR as "Worker Lambda"
    participant DDB as "DynamoDB"
    participant OPS as "Operations Command (Cognito operator JWT)"

    alt Case A: Transient Worker Failure (ApproximateReceiveCount < 3)
        SQS->>WKR: Deliver message (Receive 1 or 2)
        WKR->>WKR: Recoverable error (e.g., S3/DDB transient fault) -> Clear in-progress lock
        WKR->>DDB: UpdateItem META -> RETRY_PENDING (#state <> COMPLETE AND <> FAILED)
        WKR-->>SQS: batchItemFailures = [messageId] (only failed message retries)
    else Case B: Worker Exhausts maxReceiveCount = 3
        SQS->>DLQ: Automatic SQS Redrive after 3 failed receives
        DLQ->>WKR: ScenarioDlqTrigger invokes _process_dlq_record
        WKR->>DDB: Archive INDEX#DLQ (dlq_origin=SQS_WORKER_REDRIVE) + META -> FAILED
        WKR->>WKR: Emit ScenarioDlqExhausted metric (triggers CloudWatch alarm)
    else Case C: EventBridge Fails Target Delivery to SQS
        EB->>EB: RetryPolicy exhausted (MaxRetries=3, MaxEventAge=3600s)
        EB->>DLQ: DeadLetterConfig -> ScenarioProcessingDLQ (+ ERROR_CODE, RULE_ARN attrs)
        DLQ->>WKR: ScenarioDlqTrigger detects EventBridge messageAttributes
        WKR->>DDB: Archive INDEX#DLQ (dlq_origin=EVENTBRIDGE_TARGET_DELIVERY) + META -> FAILED
        WKR->>WKR: Emit ScenarioDlqExhausted metric
    end

    OPS->>DDB: GET /v1/operator/overview (Query INDEX#SCENARIOS + INDEX#DLQ)
    OPS->>EB: POST /v1/operator/scenarios/{id}/acknowledge (REPROCESS_FAILED_SCENARIO)
    Note over OPS,EB: Reopens FAILED -> ACCEPTED & mints fresh recovery event_id
```

---

## 3. Duplicate Event Idempotency Demonstration (`REPLAY_DUPLICATE_EVENT`)

When an authenticated operator triggers `POST /v1/operator/scenarios/{id}/acknowledge` with `action: "REPLAY_DUPLICATE_EVENT"`:

1. `CommandFunction` reloads the stored `ScenarioContext` and original `event_id` from `SCENARIO#<id> / META`.
2. It publishes `ScenarioRequested` **preserving the original `event_id`**.
3. `WorkerFunction` inspects `EVENT#IDEMPOTENCY` (`ScenarioRequested#<sha256(event_id)>`). Because the record is `COMPLETED` with identical `payload_fingerprint`:
   - Powertools short-circuits cleanly without re-executing `run_coupled_engines` or repeating `ENGINE#*` writes.
   - If any field in the payload differs for the same `event_id`, Powertools raises `IdempotencyValidationError` and emits `IdempotencyPayloadConflict`.
   - DynamoDB `META.state == COMPLETE` remains immutable (`#state <> :complete` guards against overwrite).
