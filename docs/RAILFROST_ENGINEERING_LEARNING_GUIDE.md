# RAILFROST v2.0 — Engineering Architecture & AWS Learning Guide

This guide explains **why** and **how** RAILFROST v2.0 is built from first principles, connecting every implementation choice in this repository to real-world AWS Cloud Engineer and Solutions Architect design patterns.

---

## 1. Service-by-Service Architecture Explained

| Component | Why Chosen Over Alternatives | Exact Role in RAILFROST |
| :--- | :--- | :--- |
| **React 18 + Vite Static SPA on Amplify Hosting** | No SSR server costs; deploys CDN-cached HTML/JS/CSS directly from Git; no Node server attack surface. | Hosts Split Live Demo, Passenger Mobile, and Operations Command views using strictly public `VITE_RAILFROST_*` env config. |
| **Amazon API Gateway HTTP API (`$default`)** | ~70% lower cost and lower latency than REST API when WAF/usage-plans aren't needed; native JWT authorizer & rate throttling. | Terminates HTTPS, enforces CORS & `10 rps / 20 burst` throttle, validates Cognito JWTs (`OperatorJwtAuthorizer`) on `POST /v1/scenarios` and `/v1/operator/*` while keeping read `GET` routes public, invokes Command Lambda. |
| **AWS Lambda (`Python 3.12`, `arm64`)** | Scale-to-zero compute (`~20%` cheaper on Graviton2 `arm64` than x86) with zero EC2 patching or VPC NAT Gateway fees. | Separates fast HTTP ingress (`CommandFunction`) from async intelligence execution (`WorkerFunction`). |
| **Amazon EventBridge Custom Bus** | Decouples API command ingestion from downstream execution rules (`railfrost.command` / `ScenarioRequested`) cleanly so future consumers can subscribe without editing Command Lambda. | Routes validated `ScenarioRequested` events into `ScenarioProcessingQueue`. |
| **Amazon SQS Standard Queue + DLQ** | Absorbs bursts, decouples traffic spikes from downstream DynamoDB writes, guarantees at-least-once delivery with configurable retries (`maxReceiveCount: 3`) and poison-message isolation (`DLQ`). | Buffers requests (`VisibilityTimeout: 120s`), enables `ReportBatchItemFailures`, and routes exhausted messages to `ScenarioProcessingDLQ`. |
| **AWS Lambda Powertools v3.42.1** | Replaces brittle hand-rolled logging, EMF custom metrics, SQS batch error formatting, and DynamoDB conditional idempotency boilerplate. | Structured UTC JSON logs (`Logger`), CloudWatch EMF (`Metrics`), `BatchProcessor`, and `DynamoDBPersistenceLayer` idempotency. |
| **Amazon DynamoDB (`PAY_PER_REQUEST`, Single Table)** | Sub-10ms predictable reads/writes, zero provisioned capacity planning, automatic 7-day data expiration (`expires_at` TTL), zero idle cost. | Stores `META`, 5 `ENGINE#*` results, `RESULT#SUMMARY`, `INDEX#SCENARIOS`, `INDEX#DLQ`, `IDEMPOTENCY#API#*`, and `EVENT#IDEMPOTENCY`. |
| **Private Amazon S3 (Versioned, TLS-only, AES256)** | Separates static reference fixtures (`demo-corridor-v1/*.json`) from Lambda code deployments while keeping a verifiable audit history via Object Versioning. | Serves immutable corridor graphs/schedules strictly to authenticated Lambda roles (zero public access). |
| **Amazon Cognito User Pool (`operator` group)** | Managed SRP password authentication (`GenerateSecret: false` for browser SPAs) without rolling custom password hashing or JWT signing keys. | Authenticates admin-provisioned users for `POST /v1/scenarios` and restricts Operations Command actions (`overview`, `acknowledge`, `REPLAY_DUPLICATE_EVENT`, `REPROCESS_FAILED_SCENARIO`) to the `operator` group. |
| **Amazon CloudWatch Logs, Metrics & Alarms** | Native zero-agent observability retaining logs for exactly 7 days to match DynamoDB TTL cost discipline. | Captures structured telemetry and fires alarms on Lambda errors or SQS DLQ exhaustion. |

---

## 2. Deep Dive into Critical Engineering Flows

### A. API Gateway -> Command Lambda -> EventBridge -> SQS
1. Browser calls authenticated `POST /v1/scenarios` with a Cognito ID token. API Gateway validates the JWT via `OperatorJwtAuthorizer`, checks payload size/routing, and synchronously invokes `CommandFunction`.
2. `lambda_handler.py` checks PII rules, reads `demo-corridor-v1` fixtures from S3, builds an immutable `ScenarioContext` + canonical SHA-256 `input_hash`, reserves any optional `Idempotency-Key`, and writes `SCENARIO#<id> / META` (`state="ACCEPTED"`) + `INDEX#SCENARIOS` to DynamoDB **before** calling `events:PutEvents`.
3. Only after inspecting EventBridge `FailedEntryCount == 0` does Command Lambda return **HTTP 202 Accepted** (`poll_url`). If `PutEvents` fails, DynamoDB `META` immediately updates to `FAILED` (`EVENTBRIDGE_PUBLISH_FAILED`) and API returns 5xx — never lying with a false 202.
4. `ScenarioRequestedRule` forwards matching events to `ScenarioProcessingQueue`.

### B. SQS Visibility Timeout, Partial Batch Failures, Retries & DLQ Exhaustion
- **Visibility Timeout Rule (`6x` Worker Timeout):** `WorkerFunction` timeout is `20s`, and SQS `VisibilityTimeout` is `120s` (`6 x 20s`). Why? If a Worker crashes mid-invocation or gets throttled, SQS must not re-deliver the message while a retry/Powertools in-progress lock might still be running.
- **Partial Batch Failure (`ReportBatchItemFailures`):** With `BatchSize: 5`, if message #3 fails transiently while messages #1, #2, #4, #5 succeed, Powertools `BatchProcessor` returns `{"batchItemFailures": [{"itemIdentifier": "msg-3"}]}`. SQS deletes the 4 succeeded messages and retries **only** message #3!
- **Distinguishing Retries from Terminal Failures:** While `ApproximateReceiveCount < maxReceiveCount (3)`, `worker_handler.py` transitions `META` to **`RETRY_PENDING`** (nonterminal), keeping the failure retryable. Once SQS redrives the exhausted message into `ScenarioProcessingDLQ`, SQS stops sending it to the main trigger — so `WorkerFunction` attaches a second lightweight trigger (`ScenarioDlqTrigger`) specifically to archive the DLQ entry into `INDEX#DLQ`, set `META` terminal **`FAILED`** (`dlq_archived=True`), and emit the `ScenarioDlqExhausted` CloudWatch alarm.

### C. Why At-Least-Once + Powertools Idempotency Beats "Exactly-Once" Myths
Standard SQS guarantees **at-least-once delivery**: duplicate deliveries can happen cleanly during network timeouts or manual `REPLAY_DUPLICATE_EVENT` tests. Instead of claiming impossible distributed "exactly-once transport," `worker_handler.py` uses Powertools `DynamoDBPersistenceLayer` keyed on `PK="EVENT#IDEMPOTENCY"`, `SK=<hash(event_id)>` plus `payload_validation_jmespath="payload_fingerprint"`:
1. **First run:** Acquires `INPROGRESS` lock with expiry, runs all 5 pure engines, writes `ENGINE#*` & `RESULT#SUMMARY`, marks `COMPLETED`.
2. **Duplicate replay (`same event_id` + `same payload`):** Sees `COMPLETED` item in DynamoDB and returns immediately **without re-running engines or repeating DynamoDB result writes**.
3. **Tampered/Conflicting payload (`same event_id` + `changed payload`):** Powertools raises `IdempotencyValidationError`, protecting result integrity.
4. **Transient error before completion:** Exception clears the `INPROGRESS` lock so SQS retries proceed cleanly.

### D. Single-Table DynamoDB Access Patterns (Zero `Scan`)
Instead of scanning the whole table (`O(N)` cost & latency), every read/write uses deterministic `PK` + `SK`:
- Scenario state & timeline: `GetItem(PK="SCENARIO#<id>", SK="META")`
- Results bundle: `Query(PK="SCENARIO#<id>")` fetches `META`, `RESULT#SUMMARY`, and all 5 `ENGINE#*` items in **one single-partition query**.
- Operator overview: `Query(PK="INDEX#SCENARIOS", ScanIndexForward=False, Limit=25)`
- DLQ exhaustion queue: `Query(PK="INDEX#DLQ", ScanIndexForward=False, Limit=25)`
- API client retry deduplication: `GetItem/PutItem(PK="IDEMPOTENCY#API#<key>", SK="REQUEST")`

### E. Why the 5 Intelligence Engines Remain 100% AWS-Independent
`backend/src/railfrost/engines/` (`FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE`) imports **only the Python 3.12 standard library** — zero `boto3`, zero S3, zero wall-clock `datetime.now()`, zero random numbers.
- **Architectural Benefit:** You can test 60+ boundary, determinism, accessibility, and Alert Gate policy scenarios locally in `0.2s` without AWS credentials, swap storage backends cleanly, and reproduce any production scenario bit-for-bit using its `ScenarioContext` + `input_hash`.

### F. IAM Roles vs. Resource Policies vs. Cognito JWT
- **IAM Execution Role (`CommandExecutionRole` / `WorkerExecutionRole`):** Identity policy attached to a Lambda granting what *our code* can call (`dynamodb:PutItem`, `s3:GetObject`, etc.).
- **Resource Policy (`ScenarioProcessingQueuePolicy` / `RailfrostFixturesBucketPolicy`):** Policy attached directly to a *resource* (SQS queue or S3 bucket) restricting who/how callers reach it (e.g., only `ScenarioRequestedRule` may send to SQS; deny HTTP access to S3 where `aws:SecureTransport=false`).
- **Cognito User Pool + JWT Authorizer:** End-user authentication & RBAC for human operators (`"operator"` in `cognito:groups`), completely separate from AWS IAM machine roles.

---

## 3. Troubleshooting Playbook (Mental Model)

- **`POST /v1/scenarios` returns 400 PII Error:** Request body contained a forbidden token such as `phone`, `pnr`, `gps`, `aadhaar`, or `medical`.
- **Scenario stuck in `ACCEPTED`:** Check EventBridge rule target permissions or Worker CloudWatch Logs; ensure all 5 JSON files exist in `s3://<PlannedFixturesBucketName>/demo-corridor-v1/` (resolved from CloudFormation stack output `PlannedFixturesBucketName`).
- **Scenario hits `RETRY_PENDING` -> `FAILED (dlq_archived=true)`:** Inspect `failure_reason_code` in Operations Command + Worker logs; fix root cause (e.g., missing S3 fixture), then run `REPROCESS_FAILED_SCENARIO` (mints a fresh `event_id`!).
- **Browser gets CORS error or 401/403 on Operator Command:** Check `AllowedCorsOrigins` matches your exact Amplify URL, and verify your Cognito user belongs to group `operator`.

---

## 4. AWS Cloud & Solutions Architect Interview Q&A (Based on RAILFROST)

**Q1: Why choose SQS + EventBridge between Command Lambda and Worker Lambda instead of having Command Lambda invoke Worker Lambda asynchronously or run engines directly?**  
*Answer:* Running engines inside API Gateway risks hitting HTTP timeouts under bursts and couples ingress availability directly to downstream DynamoDB/S3 dependencies. EventBridge decouples producers from consumers (`ScenarioRequested`), while SQS provides durable buffering, automatic exponential backoff retries (`maxReceiveCount: 3`), partial-batch failure isolation (`BatchSize: 5`), and Dead-Letter Queue capture so zero accepted scenarios vanish silently.

**Q2: How do you prevent duplicate DynamoDB writes or duplicate side effects when SQS delivers the same message twice?**  
*Answer:* SQS Standard guarantees at-least-once delivery. RAILFROST combines three layers: (1) AWS Lambda Powertools `DynamoDBPersistenceLayer` storing `EVENT#IDEMPOTENCY` keyed on immutable `event_id` with SHA-256 `payload_fingerprint` validation; (2) conditional DynamoDB writes (`#state <> :complete`, `#state <> :failed`, `input_hash = :ihash`) inside `dynamo_repo.py`; and (3) `ALERT_GATE` emitting policy-only records (`NOT_DISPATCHED_POLICY_ONLY`).

**Q3: Why set SQS `VisibilityTimeout` to `120s` when the Worker Lambda timeout is `20s`?**  
*Answer:* AWS best practice specifies setting SQS `VisibilityTimeout >= 6 x Lambda Timeout`. If Worker Lambda hangs for 20s or needs retry headroom, a shorter visibility timeout lets SQS redeliver the message to a second concurrent Worker before the first finishes/expires its in-progress lock, creating unnecessary race contention.

**Q4: Why does `WorkerExecutionRole` allow `dynamodb:DeleteItem` when scenario records should never be deleted by users?**  
*Answer:* Least privilege doesn't mean blindly removing actions; it means knowing *why* each action exists. Powertools `DynamoDBPersistenceLayer` specifically calls `DeleteItem` to clean up expired/failed `INPROGRESS` idempotency lock rows so transient Lambda failures remain retryable without permanently locking that `event_id`. Meanwhile, `CommandExecutionRole` omits `dynamodb:DeleteItem` entirely.

**Q5: Why store frontend Cognito JWTs in memory (`inMemoryStorageAdapter`) instead of `localStorage`, and why use `GenerateSecret: false`?**  
*Answer:* Any secret bundled into Vite JS runs in the user's browser and is publicly readable; public SPAs therefore use Cognito App Clients without client secrets (`GenerateSecret: false`) and `USER_SRP_AUTH` (Zero-Knowledge Password Proof). Keeping tokens strictly in JavaScript memory (`inMemoryStorageAdapter`) rather than `localStorage` eliminates persistent token theft via cross-site scripting (`XSS`) storage exfiltration across browser sessions.

**Q6: Why disable Amazon Cognito self-signup AND still check `cognito:groups` inside `lambda_handler.py` when API Gateway already has `OperatorJwtAuthorizer`?**  
*Answer:* Defense in depth (`Zero Trust`). `OperatorJwtAuthorizer` validates cryptographic signature, issuer, expiration, and App Client audience (`token` authenticity) on both `POST /v1/scenarios` and `/v1/operator/*`, while `AllowAdminCreateUserOnly: true` ensures only provisioned Cognito accounts exist. Python `_require_authenticated_jwt` enforces JWT `sub` presence on scenario submission (`401` anonymous), and `_require_operator_jwt` verifies fine-grained RBAC membership (`"operator" in cognito:groups`) on `/v1/operator/*`, ensuring non-operator Cognito accounts can submit scenarios while still receiving HTTP `403 OPERATOR_GROUP_REQUIRED` on operator actions.
