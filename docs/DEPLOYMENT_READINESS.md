# RAILFROST v2.0 — Deployment Readiness Audit

> [!IMPORTANT]
> **Status:** Local pre-deployment engineering complete; **no AWS resources have been provisioned** (`DeploymentAuthorized: false` in [dev-ap-south-1.json](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/parameters/dev-ap-south-1.json)). Execution of live CloudFormation/SAM deployments requires explicit Founder review of [FINAL_AWS_DEPLOYMENT_APPROVAL.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md).

## 1. End-to-End Target Architecture (`ap-south-1`)

```mermaid
flowchart TD
    UI["React 18 + TypeScript SPA<br/>(AWS Amplify Hosting - Static Build)"]
    COG["Amazon Cognito User Pool<br/>operator group + USER_SRP_AUTH (No Secret)"]
    APIGW["Amazon API Gateway HTTP API<br/>$default Stage | CORS + Rate Throttle (10 rps / 20 burst)"]
    CMD["Command Lambda (Python 3.12 / arm64)<br/>railfrost.api.lambda_handler"]
    EB["Amazon EventBridge Custom Bus<br/>railfrost.command / ScenarioRequested"]
    SQS["Amazon SQS Standard Queue<br/>Visibility: 120s | maxReceiveCount: 3"]
    DLQ["Amazon SQS Dead-Letter Queue<br/>Retention: 7 days (604800s)"]
    WKR["Worker Lambda (Python 3.12 / arm64)<br/>Powertools v3.42.1 Idempotency + Partial Batch"]
    ENG["Coupled Pure-Python Engines<br/>FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE"]
    DDB["Amazon DynamoDB Single Table<br/>PAY_PER_REQUEST | PK/SK + 7d expires_at TTL"]
    S3["Private Amazon S3 Fixtures Bucket<br/>Versioned | AES256 | BlockPublicAccess | TLS-only"]
    CW["Amazon CloudWatch<br/>7d LogGroups + 4 Alarms + Metrics"]
    SNS["Amazon SNS Topic (DISABLED BY DEFAULT)<br/>EnableSnsDispatch='false'"]

    UI -->|"Public Routes & Operator JWT"| APIGW
    UI -->|"SRP Sign-In"| COG
    COG -.->|"JWT Issuer / Audience Validation"| APIGW
    APIGW --> CMD
    CMD -->|"META + INDEX#SCENARIOS + API Idempotency"| DDB
    CMD -->|"GetObject (demo-corridor-v1/*)"| S3
    CMD -->|"PutEvents + Entry Check"| EB
    EB -->|"ScenarioRequestedRule"| SQS
    SQS -->|"BatchSize=5, ReportBatchItemFailures"| WKR
    SQS -->|"After 3 Failed Receives"| DLQ
    DLQ -->|"ScenarioDlqTrigger (Archive + TERMINAL FAILED)"| WKR
    WKR -->|"Idempotency Lock + State Transitions"| DDB
    WKR -->|"Strict S3 Fixture Load (No Local Fallback)"| S3
    WKR --> ENG
    ENG --> WKR
    WKR -->|"5 ENGINE#* + RESULT#SUMMARY + COMPLETE"| DDB
    CMD -.->|"Optional DLQ GetQueueAttributes"| DLQ
    CMD --> CW
    WKR --> CW
    WKR -.->|"Only if EnableSnsDispatch='true'"| SNS
```

## 2. Architecture & Component Verification Summary

| Layer | Audited Artifact | Verification Finding | Status |
| :--- | :--- | :--- | :--- |
| Frontend Build & Auth | [package.json](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/frontend/package.json), [client.ts](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/frontend/src/api/client.ts), [cognitoAuth.ts](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/frontend/src/api/cognitoAuth.ts) | `@rollup/wasm-node@4.71.1` resolves Windows native DLL block safely without altering OS security policy; `amazon-cognito-identity-js@10.0.3` uses `inMemoryStorageAdapter` (`USER_SRP_AUTH`, no secrets); fail-closed when API/Cognito unconfigured. | PASS |
| API & Command Lambda | [lambda_handler.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/api/lambda_handler.py) | Enforces all 6 approved routes (`/v1/scenarios`, `/v1/scenarios/{scenarioId}`, `/v1/corridors/{corridorId}`, `/v1/stations/{stationId}/zones`, `/v1/operator/overview`, `/v1/operator/scenarios/{id}/acknowledge`), 64 KB size cap, PII guard, S3 fixture read, and EventBridge per-entry error checking before returning HTTP 202. | PASS |
| EventBridge & SQS | [template.yaml](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/template.yaml), [publisher.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/events/publisher.py) | Rule matches `source: ["railfrost.command"]` and `detail-type: ["ScenarioRequested"]`. SQS visibility timeout (`120s`) equals 6x Worker timeout (`20s`). Redrive `maxReceiveCount: 3` feeds `ScenarioProcessingDLQ`. | PASS |
| Worker Lambda & Idempotency | [worker_handler.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/events/worker_handler.py) | Powertools `3.42.1` `DynamoDBPersistenceLayer` + `IdempotencyConfig` mapped onto single table `RailfrostTable`. Distinguishes nonterminal `RETRY_PENDING` from exhausted `DLQ_ARCHIVED` terminal `FAILED`. Strictly requires S3 fixtures with zero local fallback. | PASS |
| Pure Intelligence Engines | [orchestrator.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/engines/orchestrator.py), [engines/](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/engines) | 100% pure Python 3.12 stdlib (`0` `boto3`/`botocore`/network/filesystem/random imports). Deterministic sequence `FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE`. | PASS |
| Persistence & Storage | [dynamo_repo.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/repositories/dynamo_repo.py), [s3_fixtures.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/repositories/s3_fixtures.py) | `PAY_PER_REQUEST`, 7-day `expires_at` TTL, finite float->`Decimal` validation, `350_000` byte item cap (`< 400 KB` limit), zero `Scan` calls. S3 private bucket blocks all public access, enforces TLS and AES256 + Versioning. | PASS |

## 3. Conditions & Operational Notes Before Go-Live

1. **S3 Fixture Upload Prerequisite:** Private S3 bucket `railfrost-<env>-<account_id>-fixtures` is created empty by CloudFormation; the 5 verified JSON files from [datasets/demo-corridor-v1](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/datasets/demo-corridor-v1) must be uploaded under prefix `demo-corridor-v1/` immediately after stack creation before submitting live scenarios.
2. **Operator Account Provisioning Prerequisite:** `AllowAdminCreateUserOnly: true` disables self-signup; an administrator must create the initial Cognito user and add them to the `operator` group to use Operations Command.
3. **CORS Restriction:** [dev-ap-south-1.json](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/parameters/dev-ap-south-1.json) sets `AllowedCorsOrigins` to `http://localhost:5173`. Before connecting the deployed Amplify domain, supply the exact `https://<app-id>.amplifyapp.com` origin in deployment parameters cleanly.
4. **Telemetry & Cost Discipline:** Zero forbidden services exist (no NAT Gateway, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, Provisioned DynamoDB, SMS, or WhatsApp). SNS stays disabled (`EnableSnsDispatch='false'`).

## 4. Detailed Audit Companion Documents

- [AWS_RESOURCE_INVENTORY.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/AWS_RESOURCE_INVENTORY.md)
- [IAM_PERMISSION_MATRIX.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/IAM_PERMISSION_MATRIX.md)
- [COST_ESTIMATE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/COST_ESTIMATE.md)
- [SECURITY_REVIEW.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/SECURITY_REVIEW.md)
- [OPERATIONS_RUNBOOK.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/OPERATIONS_RUNBOOK.md)
- [DEPLOYMENT_ROLLBACK.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/DEPLOYMENT_ROLLBACK.md)
