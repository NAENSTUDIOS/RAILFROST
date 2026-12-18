# RAILFROST v2.0 — Deployment Readiness Audit

> [!IMPORTANT]
> **Status:** Pre-deployment review corrections completed locally; **no AWS resources have been provisioned** (`DeploymentAuthorized: false` in governance metadata — note this marker is not an enforced SAM template parameter). Execution of live CloudFormation/SAM deployments requires explicit Founder sign-off of [FINAL_AWS_DEPLOYMENT_APPROVAL.md](FINAL_AWS_DEPLOYMENT_APPROVAL.md).

## 1. End-to-End Target Architecture (`ap-south-1`)

```mermaid
flowchart TD
    UI["React 18 + TypeScript SPA - (AWS Amplify Hosting - Static Build)"]
    COG["Amazon Cognito User Pool - operator group + USER_SRP_AUTH (No Secret)"]
    APIGW["Amazon API Gateway HTTP API - $default Stage | Restricted CORS | Privacy-Scrubbed Logs"]
    CMD["Command Lambda (Python 3.12 / arm64) - railfrost.api.lambda_handler"]
    EB["Amazon EventBridge Custom Bus - ScenarioRequestedRule (RetryPolicy + DeadLetterConfig)"]
    SQS["Amazon SQS Standard Queue - Visibility: 120s | maxReceiveCount: 3"]
    DLQ["Amazon SQS Dead-Letter Queue - Shared SQS Redrive + EventBridge Target DLQ"]
    WKR["Worker Lambda (Python 3.12 / arm64) - Powertools v3.42.1 + DLQ Observer (SQS & EventBridge)"]
    ENG["Coupled Pure-Python Engines - FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE"]
    DDB["Amazon DynamoDB Single Table - PAY_PER_REQUEST | PK/SK + 7d expires_at TTL"]
    S3["Private Amazon S3 Fixtures Bucket - Versioned | AES256 | BlockPublicAccess | TLS-only"]
    CW["Amazon CloudWatch - 7d LogGroups + 4 Alarms + RAILFROST-Operations-Dashboard"]
    SNS["Amazon SNS Topic (DISABLED BY DEFAULT) - EnableSnsDispatch='false'"]

    UI -->|"Public GET Routes & Cognito JWT Submission/Operator"| APIGW
    UI -->|"SRP Sign-In"| COG
    COG -.->|"JWT Issuer / Audience Validation"| APIGW
    APIGW --> CMD
    CMD -->|"META + INDEX#SCENARIOS + API Idempotency"| DDB
    CMD -->|"GetObject (demo-corridor-v1/*)"| S3
    CMD -->|"PutEvents + Entry Check"| EB
    EB -->|"Target Delivery"| SQS
    EB -.->|"Target Failure After RetryPolicy (ScenarioProcessingDlqPolicy)"| DLQ
    SQS -->|"BatchSize=5, ReportBatchItemFailures"| WKR
    SQS -->|"After 3 Failed Receives"| DLQ
    DLQ -->|"ScenarioDlqTrigger (Archive dlq_origin + FAILED)"| WKR
    WKR -->|"Idempotency Lock + State Transitions"| DDB
    WKR -->|"Strict S3 Fixture Load (No Local Fallback)"| S3
    WKR --> ENG
    ENG --> WKR
    WKR -->|"5 ENGINE#* + RESULT#SUMMARY + COMPLETE"| DDB
    CMD -.->|"Optional DLQ GetQueueAttributes"| DLQ
    APIGW --> CW
    CMD --> CW
    WKR --> CW
    WKR -.->|"Only if EnableSnsDispatch='true'"| SNS
```

## 2. Pre-Deployment Verification Summary (Post-Review Corrections)

| Layer | Audited Artifact | Verification Finding | Status |
| :--- | :--- | :--- | :--- |
| API Access Log Privacy | [template.yaml](../infrastructure/template.yaml) | Removed `$context.identity.sourceIp` from HTTP API `AccessLogSettings.Format`; logs record strictly `requestId`, `routeKey`, `status`, `latencyMs`. Zero PII/JWT/password logging in Lambdas. | PASS |
| EventBridge Delivery Failure Protection | [template.yaml](../infrastructure/template.yaml), [worker_handler.py](../backend/src/railfrost/events/worker_handler.py), [dynamo_repo.py](../backend/src/railfrost/repositories/dynamo_repo.py) | Added `RetryPolicy` (`MaximumRetryAttempts: 3`, `MaximumEventAgeInSeconds: 3600`), `DeadLetterConfig` -> `ScenarioProcessingDLQ`, and `ScenarioProcessingDlqPolicy` (`aws:SourceArn = ScenarioRequestedRule.Arn`). `worker_handler.py` distinguishes `EVENTBRIDGE_TARGET_DELIVERY` from `SQS_WORKER_REDRIVE` via SQS message attributes (`ERROR_CODE`, `ERROR_MESSAGE`, `RULE_ARN`, `TARGET_ARN`) for Operations Command visibility. | PASS |
| CloudWatch Observability | [template.yaml](../infrastructure/template.yaml) | Added `OperationsDashboard` (`RAILFROST-Operations-Dashboard`) graphing API Gateway, Lambdas, SQS, DLQ, DynamoDB, and all 12 real `RAILFROST` Powertools metrics cleanly (`0` invented metrics). | PASS |
| Production CORS & IAM Capabilities | [AWS_CONSOLE_DEPLOYMENT_GUIDE.md](AWS_CONSOLE_DEPLOYMENT_GUIDE.md), [IAM_PERMISSION_MATRIX.md](IAM_PERMISSION_MATRIX.md) | Enforced 4-step parameterized `AllowedCorsOrigins` cutover to the Amplify HTTPS domain (no `localhost`-only production or `*`), explicit `--capabilities CAPABILITY_NAMED_IAM`, and deployer/runtime IAM separation. | PASS |
| S3 CloudFormation-Generated Naming | [template.yaml](../infrastructure/template.yaml), [AWS_RESOURCE_INVENTORY.md](AWS_RESOURCE_INVENTORY.md), [s3_fixtures.py](../backend/src/railfrost/repositories/s3_fixtures.py) | Omitted explicit `BucketName` on `RailfrostFixturesBucket` so CloudFormation generates a unique bucket name per stack; Lambda env vars (`!Ref`) and `PlannedFixturesBucketName` output resolve dynamically with zero collision risk. | PASS |
| Cognito JWT Scenario Submission Gate | [template.yaml](../infrastructure/template.yaml), [lambda_handler.py](../backend/src/railfrost/api/lambda_handler.py), [CognitoAuthCard.tsx](../frontend/src/components/CognitoAuthCard.tsx) | `POST /v1/scenarios` attaches existing `OperatorJwtAuthorizer` (`issuer` + `audience`) + Python `_require_authenticated_jwt` (`401` anonymous; any admin-provisioned Cognito user accepted); 3 public `GET` routes stay public; `/v1/operator/*` retains `operator` group RBAC. | PASS |
| Frontend & Intelligence Engines | [frontend/](../frontend), [orchestrator.py](../backend/src/railfrost/engines/orchestrator.py) | Pure-Python engines remain 100% AWS-independent; React SPA renders `dlq_origin`, provenance, Cognito SRP fail-closed auth, and passes via `@rollup/wasm-node@4.71.1`. | PASS |

## 3. Companion Documentation

- [AWS_RESOURCE_INVENTORY.md](AWS_RESOURCE_INVENTORY.md)
- [IAM_PERMISSION_MATRIX.md](IAM_PERMISSION_MATRIX.md)
- [COST_ESTIMATE.md](COST_ESTIMATE.md)
- [SECURITY_REVIEW.md](SECURITY_REVIEW.md)
- [OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md)
- [DEPLOYMENT_ROLLBACK.md](DEPLOYMENT_ROLLBACK.md)
- [AWS_CONSOLE_DEPLOYMENT_GUIDE.md](AWS_CONSOLE_DEPLOYMENT_GUIDE.md)
- [FINAL_AWS_DEPLOYMENT_APPROVAL.md](FINAL_AWS_DEPLOYMENT_APPROVAL.md)
