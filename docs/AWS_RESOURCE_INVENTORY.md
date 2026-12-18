# RAILFROST v2.0 — AWS Resource Inventory (`ap-south-1`)

> [!NOTE]
> Derived strictly from [infrastructure/template.yaml](../infrastructure/template.yaml) (`AWSTemplateFormatVersion: 2010-09-09`, `Transform: AWS::Serverless-2016-10-31`). Resource naming targets `!Ref EnvironmentName` (`dev` | `demo`).

## 1. Template Parameters & Globals

| Parameter | Default | Constraints | Purpose |
| :--- | :--- | :--- | :--- |
| `EnvironmentName` | `dev` | `dev`, `demo` | Resource naming prefix (`railfrost-${EnvironmentName}-...`) |
| `EngineBundleVersion` | `2.0.0` | `^2\.0\.0$` | Enforced Lambda bundle version |
| `DatasetVersion` | `demo-corridor-v1` | String | S3 fixture prefix & version lock |
| `EnableSnsDispatch` | `'false'` | `'false'`, `'true'` | Controls conditional creation of `OperatorAlertTopic` & `sns:Publish` permission |
| `LogRetentionDays` | `7` | `7` | CloudWatch LogGroup expiration days |
| `EphemeralTtlDays` | `7` | `7` | DynamoDB TTL epoch offset (`expires_at`) |
| `AllowedCorsOrigins` | `http://localhost:5173` | `CommaDelimitedList` | HTTP API CORS `AllowOrigins` (updated with Amplify HTTPS domain post-UI deployment) |

> **Governance Parameter Note:** `"DeploymentAuthorized": false` in [dev-ap-south-1.json](../infrastructure/parameters/dev-ap-south-1.json) and [demo-ap-south-1.template.json](../infrastructure/parameters/demo-ap-south-1.template.json) is documentation metadata only — **not** an enforced SAM template parameter.

**Function Globals:** `Runtime: python3.12`, `Architectures: [arm64]`, `Timeout: 20`, `MemorySize: 256`. Packaged runtime packages declared in [backend/src/requirements.txt](../backend/src/requirements.txt): `aws-lambda-powertools==3.42.1`, `jmespath==1.1.0`, `typing-extensions==4.16.0` (`boto3` provided natively by the AWS Lambda Python 3.12 runtime).

## 2. Core Data, Storage & Messaging Resources

| Logical ID | AWS Resource Type | Name Pattern | Key Security & Operational Configuration |
| :--- | :--- | :--- | :--- |
| `RailfrostTable` | `AWS::DynamoDB::Table` | `railfrost-${EnvironmentName}-state` | `PAY_PER_REQUEST`, Key Schema `PK (S HASH)` + `SK (S RANGE)`, `expires_at` TTL enabled, SSE enabled |
| `RailfrostFixturesBucket` | `AWS::S3::Bucket` | CloudFormation-generated unique name (`<stack>-railfrostfixturesbucket-<suffix>`) | All 4 `PublicAccessBlockConfiguration` flags `true`, `VersioningConfiguration: Enabled`, `AES256` SSE; resolved via `!Ref RailfrostFixturesBucket` *(see S3 Naming Note below)* |
| `RailfrostFixturesBucketPolicy` | `AWS::S3::BucketPolicy` | Attached to `RailfrostFixturesBucket` | Explicit `Deny` on `s3:*` when `aws:SecureTransport: false` |
| `ScenarioBus` | `AWS::Events::EventBus` | `railfrost-${EnvironmentName}-scenarios` | Custom event bus isolating RAILFROST domain events |
| `ScenarioRequestedRule` | `AWS::Events::Rule` | `railfrost-${EnvironmentName}-scenario-requested` | Filters `source: ["railfrost.command"]`, `detail-type: ["ScenarioRequested"]`; target `ScenarioProcessingQueue` with `RetryPolicy` (`MaximumRetryAttempts: 3`, `MaximumEventAgeInSeconds: 3600`) & `DeadLetterConfig` (`ScenarioProcessingDLQ`) |
| `ScenarioProcessingDLQ` | `AWS::SQS::Queue` | `railfrost-${EnvironmentName}-scenario-dlq` | `MessageRetentionPeriod: 604800` (7d), `SqsManagedSseEnabled: true`; shared safely across SQS Worker redrive & EventBridge target delivery failures |
| `ScenarioProcessingDlqPolicy` | `AWS::SQS::QueuePolicy` | Attached to `ScenarioProcessingDLQ` | Permits `events.amazonaws.com` `sqs:SendMessage` strictly conditioned on `aws:SourceArn = ScenarioRequestedRule.Arn` |
| `ScenarioProcessingQueue` | `AWS::SQS::Queue` | `railfrost-${EnvironmentName}-scenario-queue` | `VisibilityTimeout: 120` (6x Worker timeout), `MessageRetentionPeriod: 604800` (7d), `SqsManagedSseEnabled: true`, `RedrivePolicy.maxReceiveCount: 3` -> `ScenarioProcessingDLQ` |
| `ScenarioProcessingQueuePolicy` | `AWS::SQS::QueuePolicy` | Attached to `ScenarioProcessingQueue` | Permits `events.amazonaws.com` `sqs:SendMessage` strictly conditioned on `aws:SourceArn = ScenarioRequestedRule.Arn` |

### S3 CloudFormation-Generated Bucket Naming
- **Implemented Configuration:** `RailfrostFixturesBucket` intentionally omits an explicit `BucketName` property so AWS CloudFormation generates a globally unique physical bucket name (`<stack>-railfrostfixturesbucket-<suffix>`) upon stack creation.
- **Collision & Replacement Resilience:** Prevents same-account stack-recreation or concurrent environment naming conflicts (`BucketAlreadyOwnedByYou`) cleanly without manual cleanup delays.
- **Zero Code Impact References:** `CommandFunction` and `WorkerFunction` resolve `RAILFROST_FIXTURES_BUCKET` dynamically via `!Ref RailfrostFixturesBucket`, stack output `PlannedFixturesBucketName` exports `!Ref RailfrostFixturesBucket`, and IAM policies / bucket policy reference `${RailfrostFixturesBucket.Arn}` intrinsics directly.

## 3. API, Auth & Compute Resources

| Logical ID | AWS Resource Type | Name Pattern | Key Security & Operational Configuration |
| :--- | :--- | :--- | :--- |
| `OperatorUserPool` | `AWS::Cognito::UserPool` | `railfrost-${EnvironmentName}-operators` | `AllowAdminCreateUserOnly: true` (no self-signup), `AutoVerifiedAttributes: [email]` |
| `OperatorUserPoolGroup` | `AWS::Cognito::UserPoolGroup` | `operator` | RBAC group verified in JWT `cognito:groups` |
| `OperatorUserPoolClient` | `AWS::Cognito::UserPoolClient` | `railfrost-${EnvironmentName}-operator-client` | `GenerateSecret: false`, `PreventUserExistenceErrors: ENABLED`, `ExplicitAuthFlows: [ALLOW_USER_SRP_AUTH, ALLOW_REFRESH_TOKEN_AUTH]` |
| `RailfrostHttpApi` | `AWS::Serverless::HttpApi` | Managed by SAM | `StageName: '$default'`, `ThrottlingBurstLimit: 20`, `ThrottlingRateLimit: 10`, JSON access logs (`requestId`, `routeKey`, `status`, `latencyMs` — **client IP excluded**) to `HttpApiAccessLogGroup`, `OperatorJwtAuthorizer` bound to `OperatorUserPool` issuer + `OperatorUserPoolClient` audience |
| `CommandExecutionRole` | `AWS::IAM::Role` | `railfrost-${EnvironmentName}-command-role` | Named role (requires `CAPABILITY_NAMED_IAM`); inline policy `RailfrostCommandLeastPrivilege` |
| `WorkerExecutionRole` | `AWS::IAM::Role` | `railfrost-${EnvironmentName}-worker-role` | Named role (requires `CAPABILITY_NAMED_IAM`); inline policy `RailfrostWorkerLeastPrivilege` |
| `CommandFunction` | `AWS::Serverless::Function` | `railfrost-${EnvironmentName}-command` | Handler `railfrost.api.lambda_handler.lambda_handler`; 3 public read GET routes + JWT-protected `POST /v1/scenarios` (provisioned Cognito user via `OperatorJwtAuthorizer`) + 2 JWT+`operator`-group `/v1/operator/*` routes |
| `WorkerFunction` | `AWS::Serverless::Function` | `railfrost-${EnvironmentName}-worker` | Handler `railfrost.events.worker_handler.lambda_handler`; `ScenarioQueueTrigger` (`BatchSize: 5`, `ReportBatchItemFailures`) + `ScenarioDlqTrigger` (`BatchSize: 5`, `ReportBatchItemFailures`) |

## 4. Observability, Dashboard & Conditional Resources

| Logical ID | AWS Resource Type | Name / Condition | Key Configuration |
| :--- | :--- | :--- | :--- |
| `HttpApiAccessLogGroup` | `AWS::Logs::LogGroup` | `/aws/apigateway/railfrost-${EnvironmentName}-httpapi` | 7-day retention; client IP omitted |
| `CommandFunctionLogGroup` | `AWS::Logs::LogGroup` | `/aws/lambda/railfrost-${EnvironmentName}-command` | 7-day retention |
| `WorkerFunctionLogGroup` | `AWS::Logs::LogGroup` | `/aws/lambda/railfrost-${EnvironmentName}-worker` | 7-day retention |
| `DlqVisibleMessagesAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-dlq-nonempty` | `AWS/SQS ApproximateNumberOfMessagesVisible >= 1` (`Period: 60`) |
| `CommandFunctionErrorsAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-command-errors` | `AWS/Lambda Errors >= 1` on `CommandFunction` |
| `WorkerFunctionErrorsAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-worker-errors` | `AWS/Lambda Errors >= 1` on `WorkerFunction` |
| `ScenarioDlqExhaustedAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-dlq-exhausted` | `RAILFROST ScenarioDlqExhausted >= 1` (`service=railfrost-worker`) |
| `OperationsDashboard` | `AWS::CloudWatch::Dashboard` | `RAILFROST-Operations-Dashboard` | 6 widgets / 26 metric time series covering HTTP API (`Count`, `4xx`, `5xx`), Command & Worker Lambdas (`Invocations`, `Errors`, `Duration`), SQS Queue/DLQ (`ApproximateNumberOfMessagesVisible`, `ApproximateAgeOfOldestMessage`), DynamoDB (`ConsumedReadCapacityUnits`, `ConsumedWriteCapacityUnits`), and all 12 genuine `RAILFROST` completion/retry/failure metrics |
| `OperatorAlertTopic` | `AWS::SNS::Topic` | Conditional: `IsSnsDispatchEnabled` | **Not created** under default `EnableSnsDispatch='false'` |

## 5. Out-of-Template Frontend Delivery & Prohibited Services

- **AWS Amplify Hosting (Manual/Console Setup on Approval):** Static SPA build (`frontend/dist`) using non-secret public CloudFormation outputs (`VITE_RAILFROST_*`).
- **Prohibited Services Confirmed Absent:** Zero NAT Gateway, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, Provisioned DynamoDB, SMS, or WhatsApp resources exist.
