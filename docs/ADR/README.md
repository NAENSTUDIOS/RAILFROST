# Architectural Decision Records (ADRs) — RAILFROST

These records formalize the locked and proposed engineering trade-offs summarized chronologically in [`docs/DECISIONS.md`](../DECISIONS.md).

| ADR | Decision | Status | Summary |
| :--- | :--- | :--- | :--- |
| [ADR-0001](0001-pure-python-engines-and-serverless-aws-pipeline.md) | Pure-Python Intelligence Core + Serverless AWS Pipeline | Accepted | Isolates deterministic engines from `boto3`/AWS I/O behind API Gateway, EventBridge, SQS, and Lambda (`arm64`). |
| [ADR-0002](0002-single-table-dynamodb-and-powertools-idempotency.md) | Single-Table DynamoDB & Powertools v3.42.1 Idempotency | Accepted | Uses `PAY_PER_REQUEST`, 7d TTL, zero-`Scan` index partitions, and Powertools `EVENT#IDEMPOTENCY` locks. |
| [ADR-0003](0003-explicit-unknown-freshness-and-six-priority-alert-gate.md) | Explicit `UNKNOWN`, Freshness Rules & 6-Priority Alert Gate | Accepted | Rejects fabricated capacities/lifts/timings; enforces deterministic policy-only eligibility without auto-dispatch. |
| [ADR-0004](0004-retry-pending-and-shared-dlq-eventbridge-protection.md) | Nonterminal `RETRY_PENDING` & Shared EventBridge/SQS DLQ Protection | Proposed (Audited) | Keeps SQS retries nonterminal; shares `ScenarioProcessingDLQ` safely for both Worker redrives & EventBridge `DeadLetterConfig`. |
| [ADR-0005](0005-cognito-in-memory-srp-and-privacy-hardening.md) | Cognito In-Memory SRP Auth, Zero PII & Privacy-Scrubbed Logs | Proposed (Audited) | Enforces `USER_SRP_AUTH` in memory, defense-in-depth `operator` RBAC, 4-stage CORS cutover, and IP-free API logs. |
| [ADR-0006](0006-wasm-rollup-substitution-for-windows-app-control.md) | WebAssembly Rollup Substitution for Windows Application Control | Proposed (Audited) | Substitutes exact-version `@rollup/wasm-node@4.71.1` via npm `overrides` without altering Windows OS security policy. |
| [ADR-0007](0007-railfrost-v3-autonomous-auth-ml-bedrock.md) | RAILFROST 3.0 Dual Cognito Auth, Simulation Loop, SageMaker & Bedrock | Proposed (`3.0.0`) | Upgrades RAILFROST with passenger self-signup/isolation, operator `CUSTOM_AUTH` 128-bit single-use codes, DynamoDB `record_manifest` reconciliation, 5-train/2-platform/500-passenger simulations, SageMaker Serverless batch inference, and bounded Bedrock analysis. |
