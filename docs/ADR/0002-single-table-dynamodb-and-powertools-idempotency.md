# ADR-0002: Single-Table DynamoDB Access Patterns & Powertools Idempotency

- **Status:** Accepted / Proposed Extensions (`DEC-PROP-004`, `DEC-PROP-009`, `DEC-PROP-010`)
- **Date:** 2026-12-17

## Context
Standard SQS guarantees at-least-once delivery, not exactly-once transport. Storing scenario states, 5 individual engine results, bundle summaries, chronological operator listings, DLQ archives, optional HTTP `Idempotency-Key` records, and Worker event idempotency records across multiple DynamoDB tables or scanning tables would increase cost, operational surface, and cold-start complexity.

## Decision
1. Consolidate all state in one `PAY_PER_REQUEST` DynamoDB table (`railfrost-<env>-state`, `PK`/`SK`) with `expires_at` 7-day TTL.
2. Map AWS Lambda Powertools `3.42.1` `DynamoDBPersistenceLayer` directly onto the shared table using `static_pk_value="EVENT#IDEMPOTENCY"`, keyed on `event_id` with `payload_validation_jmespath="payload_fingerprint"` (`use_local_cache=False`, SHA-256).
3. Support zero-`Scan` chronological reads via explicit index partitions: `PK="INDEX#SCENARIOS"` (operator overview) and `PK="INDEX#DLQ"` (exhausted events), plus optional `PK="IDEMPOTENCY#API#<key>"` returning `409` on hash conflict.
4. Enforce `DYNAMODB_MAX_SAFE_ITEM_BYTES = 350_000` (`< 400 KB` limit) and finite `Decimal` conversion.

## Consequences
- **Positive:** One `Query(PK="SCENARIO#<id>")` retrieves `META`, summary, and all 5 engine results; Powertools `3.42.1` blocks duplicate result writes while validating changed payloads cleanly.
- **Trade-off:** `WorkerExecutionRole` requires `dynamodb:DeleteItem` solely so Powertools can clear failed `INPROGRESS` idempotency locks (`CommandExecutionRole` omits `DeleteItem`); `META` and `INDEX#SCENARIOS` update sequentially after conditional `META` guards rather than via `TransactWriteItems`.
