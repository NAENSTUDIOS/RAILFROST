# RAILFROST v2.0 — Security, Reliability & Architecture Audit

## 1. Authentication, Authorization & Browser Security

| Control | Implementation Reference | Audit Verdict |
| :--- | :--- | :--- |
| Operator-Only Signup | `AllowAdminCreateUserOnly: true` on `OperatorUserPool` in [template.yaml](../infrastructure/template.yaml) | Verified. Self-signup is disabled; operators must be provisioned by an administrator and added to `operator`. |
| User Enumeration Defense | `PreventUserExistenceErrors: ENABLED` and `GenerateSecret: false` on `OperatorUserPoolClient` | Verified. Uses `ALLOW_USER_SRP_AUTH` + `ALLOW_REFRESH_TOKEN_AUTH` without embedding any OAuth client secret in browser code. |
| API Gateway + Defense-in-Depth Auth & RBAC | `OperatorJwtAuthorizer` + `_require_authenticated_jwt` / `_require_operator_jwt` in [lambda_handler.py](../backend/src/railfrost/api/lambda_handler.py) | Verified. `POST /v1/scenarios` validates JWT issuer/audience at API Gateway (`OperatorJwtAuthorizer`) and verifies `sub` in Python `_require_authenticated_jwt` (`401` anonymous, any admin-provisioned Cognito user allowed). `GET /v1/operator/overview` and `POST /v1/operator/scenarios/{id}/acknowledge` additionally enforce `"operator"` in `cognito:groups` (`403`). Public `GET` read routes remain unauthenticated. |
| Browser Token Storage | `inMemoryStorageAdapter` in [cognitoAuth.ts](../frontend/src/api/cognitoAuth.ts) | Verified. Zero JWT tokens written to `localStorage` or `sessionStorage`; fail-closed `403`/`SIGNED_IN_NON_OPERATOR` state when authenticated user lacks `operator` group. |
| Transport, CORS & Throttling | `AllowedCorsOrigins`, `ThrottlingRateLimit: 10`, `ThrottlingBurstLimit: 20` on `RailfrostHttpApi` | Verified. Restrictive CORS origins avoid wildcard `*` (4-stage cutover updates `localhost` to exact Amplify HTTPS origin after UI setup); API Gateway enforces rate/burst throttling and rejects oversized payloads (`MAX_HTTP_PAYLOAD_BYTES = 65_536`). |
| Access Log Privacy | `AccessLogSettings.Format` on `RailfrostHttpApi` in [template.yaml](../infrastructure/template.yaml) | Verified. Excludes `$context.identity.sourceIp`; retains only `requestId`, `routeKey`, `status`, and `latencyMs`. |
| EventBridge Delivery & SQS Security | `ScenarioRequestedRule`, `ScenarioProcessingQueuePolicy`, `ScenarioProcessingDlqPolicy` | Verified. EventBridge target defines `RetryPolicy` + `DeadLetterConfig` into `ScenarioProcessingDLQ`; both SQS queue policies restrict `events.amazonaws.com` `sqs:SendMessage` strictly via `aws:SourceArn = ScenarioRequestedRule.Arn`. |

## 2. Privacy, Input Validation & Provenance Integrity

- **PII Rejection (`FORBIDDEN_PII_KEYS` / `FORBIDDEN_PII_TOKENS`):** Defined in [constants.py](../backend/src/railfrost/domain/constants.py) and enforced recursively across API request parsing, `ScenarioContext`, S3 fixture validation, and EventBridge/SQS envelopes (`pnr`, `phone`, `mobile`, `email`, `gps`, `latitude`, `longitude`, `aadhaar`, `diagnosis`, `medical`, `disability`, `ticket`, `face_id`, `passenger_name`, `full_name`) without false-positiving `station_name`.
- **Log Hygiene:** Command and Worker Lambdas use Powertools `Logger(utc=True)` logging only opaque `scenario_id`, `event_id`, stage names, durations, and safe failure codes — never `Authorization` headers, JWTs, or user PII.
- **No Raw Tracebacks:** Unhandled runtime exceptions map cleanly to sanitized `PublicErrorResponse` (`statusCode` 400/401/403/404/409/413/415/5xx) with zero stack traces returned to callers.
- **7-Field Provenance Contract:** `data_mode`, `dataset_version`, `engine_bundle_version`, `generated_at` (UTC ISO-8601), `input_hash` (canonical SHA-256), `freshness_status` (`FRESH | STALE | UNKNOWN`), and `limitations` preserved from API entry through Worker execution to DynamoDB and React UI (which converts display labels to IST while keeping UTC contracts).

## 3. Private S3 Dataset Security

- **Hardened Bucket Policy & Unique Naming:** `RailfrostFixturesBucket` omits explicit `BucketName` so CloudFormation generates a globally unique physical name resolved via `!Ref RailfrostFixturesBucket` (`RAILFROST_FIXTURES_BUCKET` env var and `PlannedFixturesBucketName` output). All 4 `PublicAccessBlockConfiguration` controls enabled, `AES256` SSE enabled, `VersioningConfiguration: Enabled`, and `RailfrostFixturesBucketPolicy` explicitly denies any `s3:*` request where `aws:SecureTransport: false`.
- **Strict Prefix & Version Validation:** [s3_fixtures.py](../backend/src/railfrost/repositories/s3_fixtures.py) loads only the 5 locked filenames under `${DatasetVersion}/`, validates required schema keys and dataset version equality, and raises `DatasetLoadError` on `NoSuchKey`/transport failure — **zero local filesystem fallback in deployed AWS**.

## 4. State Machine & Conditional Write Audit

```
ACCEPTED --(worker start: #state <> COMPLETE AND #state <> FAILED)--> PROCESSING
  |--> (transient error, receive_count < 3) -------------------------> RETRY_PENDING --(retry succeeds)--> COMPLETE
  |--> (retry exhausted -> SQS DLQ -> Worker ScenarioDlqTrigger) ----> FAILED (dlq_archived=True + INDEX#DLQ)
  |--> (operator POST /v1/operator/scenarios/{id}/acknowledge REPROCESS_FAILED_SCENARIO, #state = FAILED) -> ACCEPTED (new event_id)
```

- **State Immutability Guards ([dynamo_repo.py](../backend/src/railfrost/repositories/dynamo_repo.py)):**
  - `COMPLETE` scenarios cannot revert to `PROCESSING`, `RETRY_PENDING`, or `FAILED` (`#state <> :complete` conditions).
  - Terminal `FAILED` scenarios cannot be overwritten by `mark_worker_started` or `persist_execution_results` (`#state <> :failed` conditions) without explicit authenticated `REPROCESS_FAILED_SCENARIO` operator recovery (which generates a fresh `event_id`).
  - `input_hash` equality (`input_hash = :ihash`) guards `ENGINE#*`, `RESULT#SUMMARY`, and final `COMPLETE` transitions.
- **Audit Observation on `INDEX#SCENARIOS` & `INDEX#DLQ` Consistency:**
  - Every `META` write precedes its corresponding `INDEX#SCENARIOS` write using identical timestamps/states (`ACCEPTED`, `PROCESSING`, `RETRY_PENDING`, `COMPLETE`, `FAILED`, recovered `ACCEPTED`). Because index updates execute sequentially outside `TransactWriteItems`, if a rare mid-method network interruption occurs strictly between the `META` write and the index update, a subsequent SQS retry or operator inspection heals `META`/`INDEX#SCENARIOS` via idempotency; `INDEX#DLQ` rows (`PK="INDEX#DLQ"`) remain immutable audit trail records with a 7-day `expires_at` TTL, while `META` clears `dlq_archived=False` on recovery.
  - Item safety: Recursive `_to_dynamo_python` converts floats to `Decimal` and rejects `NaN`/`Infinity`; `_serialize_item` enforces `DYNAMODB_MAX_SAFE_ITEM_BYTES = 350_000` (`< 400 KB` AWS DynamoDB item ceiling). Zero `Scan` calls exist across the repository.

## 5. Powertools v3.42.1 Idempotency & SQS Audit

- **Configuration ([worker_handler.py](../backend/src/railfrost/events/worker_handler.py)):**
  - `DynamoDBPersistenceLayer` shares single table `RailfrostTable` with `static_pk_value="EVENT#IDEMPOTENCY"`, `sort_key_attr="SK"`, `expiry_attr="expires_at"` (`7 * 86400s`), `in_progress_expiry_attr="in_progress_expiration"`, `status_attr="idempotency_status"`, `data_attr="idempotency_data"`, `validation_key_attr="idempotency_validation"`.
  - `IdempotencyConfig` sets `event_key_jmespath="event_id"`, `payload_validation_jmespath="payload_fingerprint"`, `raise_on_no_idempotency_key=True`, `use_local_cache=False`, `hash_function="sha256"`, plus `config.register_lambda_context(context)` for safe in-progress timeout bounds.
- **At-Least-Once Correctness:** AWS SQS guarantees at-least-once delivery, not exactly-once delivery. Completed duplicates return cached status cleanly without re-executing `ENGINE#*` or `RESULT#SUMMARY` writes; identical `event_id` with a modified payload fails checksum validation safely; transient exceptions clear in-progress locks so retries succeed. `ReportBatchItemFailures` guarantees healthy messages in a batch delete while only failed message IDs retry.
