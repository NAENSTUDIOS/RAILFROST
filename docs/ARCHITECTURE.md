# System Architecture — RAILFROST v2.0

> [!NOTE]
> **Implementation Status:** Core pure-Python intelligence modules, AWS Lambda adapters, Powertools `3.42.1` idempotency, React 18 TypeScript SPA, and AWS SAM infrastructure (`ap-south-1`) are **`IMPLEMENTED`** and **`LOCALLY TESTED`** via `unittest`, Botocore Stubber, Vitest, Vite, and `sam build`. Nothing is **`DEPLOYED TO AWS`** or **`AWS-VERIFIED`** yet.

---

## 1. End-to-End Architecture Diagram (`ap-south-1`)

```mermaid
flowchart TD
    UI["React 18 + TypeScript SPA (Amplify Hosting target)"]
    COG["Amazon Cognito User Pool (operator group, SRP Auth, No Secret)"]
    APIGW["API Gateway HTTP API ($default Stage, 10 rps / 20 burst, IP-free Logs)"]
    CMD["Command Lambda (Python 3.12 / arm64)"]
    EB["EventBridge Custom Bus + ScenarioRequestedRule"]
    SQS["SQS Processing Queue (120s Visibility, maxReceiveCount=3)"]
    DLQ["Shared SQS Dead-Letter Queue (7d Retention)"]
    WKR["Worker Lambda (Python 3.12 / arm64 + Powertools v3.42.1)"]
    ENG["Coupled Pure-Python Engines: FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE"]
    DDB["DynamoDB Single Table (PAY_PER_REQUEST, 7d expires_at TTL)"]
    S3["Private S3 Fixtures Bucket (CFN-generated name, TLS-only, AES256, Versioned)"]
    CW["CloudWatch (3 LogGroups 7d, 4 Alarms, RAILFROST-Operations-Dashboard)"]
    SNS["Optional Operator SNS Topic (Disabled: EnableSnsDispatch='false')"]

    UI -->|"HTTPS public GET reads + Cognito JWT POST /v1/scenarios & /v1/operator/*"| APIGW
    UI -->|"USER_SRP_AUTH (inMemoryStorageAdapter)"| COG
    COG -.->|"JWT Issuer and Audience check"| APIGW
    APIGW --> CMD
    CMD -->|"META + INDEX#SCENARIOS + API Idempotency"| DDB
    CMD -->|"GetObject demo-corridor-v1/*"| S3
    CMD -->|"PutEvents + Entry Check"| EB
    EB -->|"Target Delivery + RetryPolicy"| SQS
    EB -.->|"DeadLetterConfig via ScenarioProcessingDlqPolicy"| DLQ
    SQS -->|"BatchSize=5, ReportBatchItemFailures"| WKR
    SQS -->|"Redrive after 3 failed receives"| DLQ
    DLQ -->|"ScenarioDlqTrigger (Archive + FAILED)"| WKR
    WKR -->|"Idempotency Lock + Results Persistence"| DDB
    WKR -->|"Strict S3 Fixture Load (No Local Fallback)"| S3
    WKR --> ENG
    ENG --> WKR
    APIGW --> CW
    CMD --> CW
    WKR --> CW
    WKR -.->|"Only if EnableSnsDispatch='true'"| SNS
```

---

## 2. Architectural Pattern: Modular Core + Asynchronous Event Pipeline

- **Modular Intelligence Core (`backend/src/railfrost/engines/`):** `FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, and `Alert Gate` execute sequentially inside `run_coupled_engines` (`orchestrator.py`) using strictly the Python `3.12` standard library (`0` AWS SDK, network, filesystem, random, or wall-clock imports).
- **Isolated AWS Adapters (`api/`, `events/`, `repositories/`):** Command ingress (`lambda_handler.py`), EventBridge publishing (`publisher.py`), SQS Worker orchestration (`worker_handler.py`), DynamoDB key/state persistence (`dynamo_repo.py`), and private S3 dataset loading (`s3_fixtures.py`) stay cleanly separated from domain math.
- **Scale-to-Zero Regional Lock (`ap-south-1`):** Excludes NAT Gateways, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, Provisioned DynamoDB, SMS, and WhatsApp by architecture policy ([ADR-0001](ADR/0001-pure-python-engines-and-serverless-aws-pipeline.md)).

---

## 3. Component Responsibilities

1. **API Edge (`RailfrostHttpApi` + `CommandFunction`):**
   - Exposes 3 throttled public read-only GET routes (`GET /v1/scenarios/{scenarioId}`, `GET /v1/corridors/{corridorId}`, `GET /v1/stations/{stationId}/zones`), 1 Cognito-authenticated scenario submission route (`POST /v1/scenarios`, protected by `OperatorJwtAuthorizer` + `_require_authenticated_jwt` for any admin-provisioned Cognito user), and 2 Cognito JWT `operator`-group routes (`GET /v1/operator/overview`, `POST /v1/operator/scenarios/{id}/acknowledge`).
   - Uses one shared `OperatorUserPool` (`AllowAdminCreateUserOnly: true`), one `OperatorUserPoolClient`, and one `OperatorJwtAuthorizer` (`issuer` + `audience`).
   - Resolves the private fixtures bucket dynamically via `!Ref RailfrostFixturesBucket` (`RAILFROST_FIXTURES_BUCKET`, CloudFormation-generated unique bucket name) and exports `PlannedFixturesBucketName`.
   - Enforces `65,536`-byte payload limit, UTC ISO-8601 validation, `27` PII keys / `15` token checks, optional HTTP `Idempotency-Key` conflict protection (`409`), canonical `input_hash`, DynamoDB `META` (`ACCEPTED`), and EventBridge `PutEvents` entry verification prior to returning `202 Accepted`.
2. **Async Routing & Shared Dead-Letter Protection (`ScenarioBus` -> `ScenarioRequestedRule` -> `ScenarioProcessingQueue` / `ScenarioProcessingDLQ`):**
   - EventBridge filters `source: ["railfrost.command"]` and `detail-type: ["ScenarioRequested"]`.
   - Target attaches `RetryPolicy` (`MaximumRetryAttempts: 3`, `MaximumEventAgeInSeconds: 3600`) and `DeadLetterConfig` (`ScenarioProcessingDLQ`) authorized by `ScenarioProcessingDlqPolicy` (`aws:SourceArn`).
   - `ScenarioProcessingQueue` uses `VisibilityTimeout: 120s` (`6x` Worker `20s` timeout) and `maxReceiveCount: 3`.
3. **Worker Execution (`WorkerFunction`, Powertools v3.42.1):**
   - Uses `BatchProcessor(EventType.SQS)` (`ReportBatchItemFailures`) and Powertools `DynamoDBPersistenceLayer` (`PK="EVENT#IDEMPOTENCY"`) keyed on `event_id` with SHA-256 `payload_fingerprint` verification.
   - Attaches `ScenarioDlqTrigger` on `ScenarioProcessingDLQ` so both SQS retry exhaustion (`SQS_WORKER_REDRIVE`) and EventBridge target delivery failures (`EVENTBRIDGE_TARGET_DELIVERY`) archive cleanly into `INDEX#DLQ`, mark `META` terminal `FAILED`, and emit `ScenarioDlqExhausted`.
4. **Frontend SPA (`frontend/src/`):**
   - Built on React `18.3.1` + TypeScript `5.9.3` (`@rollup/wasm-node@4.71.1` build override). Displays Split Live Demo, Passenger Mobile, and Operations Command backed strictly by `VITE_RAILFROST_API_BASE_URL` and memory-only Cognito SRP auth (`USER_SRP_AUTH`).

---

## 4. DynamoDB Single-Table Key Layout (`RailfrostTable`)

- **Billing Mode:** `PAY_PER_REQUEST` | **TTL Attribute:** `expires_at` (`7` days epoch; asynchronous deletion) | **Item Ceiling:** `350,000` bytes (`< 400 KB` AWS limit) | **Zero Table Scans.**

| Entity | Partition Key (`PK`) | Sort Key (`SK`) | Attributes & Purpose |
| :--- | :--- | :--- | :--- |
| Scenario Metadata | `SCENARIO#<scenario_id>` | `META` | State (`ACCEPTED`, `PROCESSING`, `RETRY_PENDING`, `COMPLETE`, `FAILED`), `route_query`, `pipeline_telemetry`, `retry_count`, `dlq_archived`, `dlq_origin`, `scenario_context`, `input_hash`, `expires_at` |
| Summary & Alert Gate | `SCENARIO#<scenario_id>` | `RESULT#SUMMARY` | `ProvenanceEnvelope`, Alert Gate decision, `notification_eligible`, `dispatch_status`, duration |
| Individual Engine Results | `SCENARIO#<scenario_id>` | `ENGINE#FOGCAST` .. `ENGINE#ALERT_GATE` | Full serialized `EngineResult` (status, payload, explanation, warnings, limitations, provenance, attribution) |
| Chronological Overview Index | `INDEX#SCENARIOS` | `<occurred_at>#<scenario_id>` | Zero-scan `Query(ScanIndexForward=False)` feed for `GET /v1/operator/overview` |
| DLQ Exhaustion Index | `INDEX#DLQ` | `<archived_at>#<scenario_or_raw_id>` | Immutable DLQ audit rows recording `dlq_origin`, `reason_code`, and optional `eventbridge_failure` attributes |
| Powertools Event Idempotency | `EVENT#IDEMPOTENCY` | `ScenarioRequested#<sha256>` | Powertools `3.42.1` idempotency store (`idempotency_status`, `in_progress_expiration`, `idempotency_validation`) |
| HTTP API Idempotency | `IDEMPOTENCY#API#<key>` | `REQUEST` | Optional HTTP `Idempotency-Key` reservation (`409` on hash mismatch) |

For stage-by-stage sequence diagrams, see [`EVENT_FLOW.md`](EVENT_FLOW.md). For pure-Python engine contracts, see [`ENGINE_DESIGN.md`](ENGINE_DESIGN.md).
