# Integration Tests

- `test_vertical_slice.py` (Phase 2): Pure-Python deterministic end-to-end tests over `demo-corridor-v1` (`ScenarioContext -> FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE -> ScenarioBundleResult`).
- AWS/HTTP pipeline integration tests (duplicate EventBridge/SQS replay idempotency, Cognito JWT protection, DLQ failure/recovery) remain planned for Phases D & F.
