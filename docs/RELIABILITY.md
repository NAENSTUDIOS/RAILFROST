# Reliability, Idempotency & Failure Handling — RAILFROST v2.0

RAILFROST models AWS messaging honestly as **at-least-once delivery with idempotent application effects**, never claiming distributed exactly-once delivery.

---

## 1. Scenario Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> ACCEPTED: "POST /v1/scenarios + PutEvents OK"
    ACCEPTED --> PROCESSING: "Worker start (#state <> COMPLETE AND <> FAILED)"
    ACCEPTED --> FAILED: "PutEvents failure OR EventBridge Target DLQ"
    PROCESSING --> COMPLETE: "All 5 ENGINE#* + RESULT#SUMMARY written (input_hash match)"
    PROCESSING --> RETRY_PENDING: "Recoverable error and ApproximateReceiveCount < 3"
    RETRY_PENDING --> PROCESSING: "SQS retry invocation"
    PROCESSING --> FAILED: "Non-recoverable error OR maxReceiveCount=3 exhausted"
    RETRY_PENDING --> FAILED: "SQS redrive -> ScenarioDlqTrigger -> INDEX#DLQ"
    FAILED --> ACCEPTED: "Operator REPROCESS_FAILED_SCENARIO (mints fresh event_id)"
```

---

## 2. Safeguards Implemented

| Reliability Layer | Mechanism & Configuration | Verified Behavior |
| :--- | :--- | :--- |
| **HTTP API Edge** | Optional `Idempotency-Key` (`PK=IDEMPOTENCY#API#<key>`) + EventBridge `PutEvents` entry verification | Identical retries return prior `scenario_id` (`202`); changed payload with same key returns `409`; failed `PutEvents` updates `META` to `FAILED` instead of faking `202`. |
| **SQS Queueing** | `VisibilityTimeout: 120s` (`6x` Worker `20s` timeout), `BatchSize: 5`, `maxReceiveCount: 3`, `ReportBatchItemFailures` | Healthy batch messages delete while failed items return cleanly in `batchItemFailures`; 6x visibility headroom prevents overlapping retry contention. |
| **Powertools v3.42.1 Idempotency** | `DynamoDBPersistenceLayer` (`PK=EVENT#IDEMPOTENCY`), `event_key_jmespath="event_id"`, `payload_validation_jmespath="payload_fingerprint"`, `use_local_cache=False`, `register_lambda_context(context)` | Completed duplicate deliveries (and operator `REPLAY_DUPLICATE_EVENT`) short-circuit without duplicate DB writes; modified payload for the same `event_id` throws `IdempotencyValidationError`; exceptions clear in-progress locks so transient errors stay retryable. |
| **Conditional DynamoDB Transitions** | `#state <> :complete`, `#state <> :failed`, `#state = :failed`, `input_hash = :ihash` in [`dynamo_repo.py`](../backend/src/railfrost/repositories/dynamo_repo.py) + monotonic `state_version` / `#state` / `current_cycle` / `stop_requested` conditions in [`simulation_repo.py`](../backend/src/railfrost/repositories/simulation_repo.py) | `COMPLETE` scenarios never revert; stale simulation commits reconcile concurrent Pause/Stop without re-running SageMaker or Bedrock. |
| **Durable Simulation Outbox & Resume** | `pending_next_dispatch` persisted atomically in `atomic_persist_cycle_results` & `resume_simulation_run` with deterministic `cyc_<sha256[:16]>` IDs | SQS send failure preserves `PENDING` outbox for retry/replay recovery; `PAUSED -> RUNNING` resume cannot lose its next cycle; `OUT_OF_ORDER_FUTURE_CYCLE` returns in `batchItemFailures` for SQS retry. |
| **Shared DLQ Observer (`ScenarioProcessingDLQ`)** | `ScenarioDlqTrigger` on `WorkerFunction` + `ScenarioRequestedRule.DeadLetterConfig` (`RetryPolicy`: 3 retries, 3600s max age) + `ScenarioProcessingDlqPolicy` | Explicitly classifies `SCENARIO_DLQ` (`SQS_WORKER_REDRIVE` / `EVENTBRIDGE_TARGET_DELIVERY`), `SIMULATION_CYCLE_DLQ` (preserving `run_id`, `cycle_event_id`, `cycle_index`, `state_version`, `manual_recovery_required=True`, `auto_restarted=False`), and `MALFORMED_DLQ` (`RAW#<message_id>`). Authenticated operators recover non-terminal simulation DLQ cycles via `POST /v1/operator/simulations/{runId}/resume` (`action="RECOVER_DLQ_CYCLE"`) or abort via `/stop`. |

---

## 3. Non-Recoverable vs. Recoverable Error Routing

Worker errors in `_NON_RECOVERABLE_ERROR_CODES` (`INPUT_HASH_MISMATCH`, `DATASET_VERSION_MISMATCH`, `ENGINE_BUNDLE_VERSION_MISMATCH`, `CORRIDOR_ID_MISMATCH`, `FORBIDDEN_PII_FIELD`, `INVALID_DATASET_SCHEMA`, `SCENARIO_TERMINAL_FAILURE`, etc.) bypass useless retries and immediately finalize terminal `FAILED`, whereas transient persistence/S3 availability errors enter `RETRY_PENDING` while SQS attempts remain.
