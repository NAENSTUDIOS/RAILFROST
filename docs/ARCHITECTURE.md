# System Architecture — RAILFROST

> **Deployment status:** The Judge Preview and Judge Workspace are implemented and locally tested, but not deployed or live-verified. The current SAM template still routes Judge requests through the shared Command Lambda execution role and shared state table. This does not meet the intended isolated Judge execution/data boundary; do not deploy the current template to the production stack. An isolated Judge stack and dedicated data/compute permissions are required first.

## 1. User entry points and trust boundaries

- **Public Judge Preview (`/judge`):** A static frontend page backed only by curated synthetic assets committed in `frontend/src/data/judge-preview.json`. It does not instantiate operator, passenger, or judge auth clients, call API routes, create sessions, or expose mutation controls. Its results are actual deterministic engine outputs generated from checked-in synthetic fixtures and are labeled `PRECOMPUTED DEMO SNAPSHOT`, never `LIVE AWS-VERIFIED`.
- **Judge Workspace (`/judge/workspace`):** Separate self-service identity using its dedicated Cognito User Pool, email confirmation, and `USER_SRP_AUTH`. A dedicated post-confirmation trigger adds only the `judge` group. The browser uses a separate in-memory Cognito client and calls only protected `/v1/judge/*` routes.
- **Command Center:** Existing operator CUSTOM_AUTH remains unchanged. One-time access-code redemption is still required for operator access; Judge identities and sessions are not accepted as operator credentials.
- **Passenger Portal:** Existing passenger Cognito pool, SRP flow, and `passenger` ownership boundary remain separate and unchanged.

## 2. Bounded judge processing path

    Judge Workspace
      -> Judge Cognito (verified email, SRP, judge group)
      -> API Gateway JudgeJwtAuthorizer
      -> Judge-authenticated routes in Command Lambda (backend validates group, client audience, and JWT sub)
      -> Shared DynamoDB table (JUDGE#<sub> history index, scenario owner metadata, idempotency, quotas)
      -> EventBridge -> SQS -> Worker Lambda
      -> five existing deterministic engines
      -> DynamoDB (owner-scoped scenario index, results, provenance)
      -> Judge Workspace (owner-checked result/history reads)

Judge submissions use validated synthetic data and the existing asynchronous deterministic engine pipeline. They do not start autonomous simulation cycles, invoke Bedrock or SageMaker, send passenger notifications, replay/reprocess DLQ events, or access operator administration routes. Lambda timeout, SQS retry policy, and seven-day record TTL bound processing and retention.

## 3. Canonical records, ownership & deduplication

- **Existing scenario records:** `PK="SCENARIO#<id>"`, with `META`, `ENGINE#*`, and `RESULT#SUMMARY` records.
- **Judge ownership index:** `PK="JUDGE#<JWT sub>"`, with chronological `SCENARIO#<occurred_at>#<scenario_id>` entries. History is read with a partition/sort-key Query; judge history never uses DynamoDB Scan. Scenario metadata and engine results are currently stored under `PK="SCENARIO#<id>"`, with server-assigned owner attributes. This is application-layer isolation, not a fully partitioned Judge data store.
- **Owner enforcement:** Every judge detail/result read checks the authenticated JWT `sub` against the stored `owner_sub` and `owner_role="JUDGE"`. Non-owner and public legacy scenario GET requests return not-found for judge-owned items. Client-supplied owner IDs are never trusted.
- **Quota/idempotency records:** Judge-scoped idempotency, per-subject daily counts, per-subject active execution counts, and a global daily judge count are updated atomically with initial scenario records. Defaults are 5 submissions per judge per UTC day, 2 concurrent executions per judge, and 50 total judge submissions per UTC day; template-configured ceilings bound overrides.
- **Retention:** Scenario, results, history, idempotency and quota records expire through the existing DynamoDB TTL policy; active quota records are retained long enough to track in-flight executions.

## 4. AWS architecture reference

The existing asynchronous deployment design consists of API Gateway, Command Lambda, EventBridge, SQS and DLQ, Worker Lambda, the five deterministic engines, DynamoDB, Cognito, and private S3 fixtures. SageMaker and Bedrock are advisory components for other approved workflows; they remain disabled for judge-submitted scenarios by default. The public preview's architecture diagram is explanatory and does not attest to a running deployment.

## 5. Trust boundaries & guardrails

- API Gateway uses separate operator, passenger, and Judge JWT authorizers. The Command Lambda independently validates role group and expected client ID for judge and passenger/operator protected operations.
- The current local template attaches Judge routes to `CommandFunction` and `CommandExecutionRole`, which also serve operator operations. The shared table also stores Judge scenario/results under `SCENARIO#<id>`. A dedicated Judge API Lambda role and isolated Judge storage/worker boundary must be implemented and reviewed before production deployment.
- Judge requests are limited to an allowlist of scenario inputs and the configured validated synthetic dataset/engine version. Required idempotency keys and transactional quotas prevent duplicate or unbounded execution.
- Judge-owned scenarios are excluded from the public/operator scenario index. Existing operator and passenger storage formats remain compatible.
- Worker notification persistence is skipped for judge-owned scenarios. Judge endpoints do not expose simulation, operator, administrative, AI/ML, replay, or recovery operations.
- Access logs omit client IP. Application logs do not include credentials, JWTs, confirmation codes, or private email addresses.
