# Integration Tests

All integration suites execute deterministically offline using the local `.venv` Python `3.12.10` runtime without contacting live AWS services:

- `test_vertical_slice.py`: End-to-end pure-Python coupled engine pipeline (`ScenarioContext -> FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE -> ScenarioBundleResult`) across all 5 `demo-corridor-v1` scenarios.
- `test_command_api_aws.py`: API Gateway v2 HTTP API route contracts (`POST /v1/scenarios`, `GET /v1/scenarios/{id}`, `GET /v1/corridors/{id}`, `GET /v1/stations/{id}/zones`, `GET /v1/operator/overview`, `POST /v1/operator/scenarios/{id}/acknowledge`), PII/size checks, `Idempotency-Key` conflicts, and fail-closed Cognito JWT `operator` group authorization against stateful in-memory AWS emulators.
- `test_worker_aws.py`: SQS partial-batch responses, Powertools `3.42.1` idempotency, strict S3 fixture loading (zero local fallback), `RETRY_PENDING` vs terminal `FAILED`, shared DLQ archival (`SQS_WORKER_REDRIVE` and `EVENTBRIDGE_TARGET_DELIVERY`), duplicate/tampered payload guards, and operator recovery (`REPROCESS_FAILED_SCENARIO`).
