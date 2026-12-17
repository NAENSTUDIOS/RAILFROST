# RAILFROST v2.0 — AWS Resource Inventory (`ap-south-1`)

> [!NOTE]
> Derived strictly from [infrastructure/template.yaml](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/template.yaml) (`AWSTemplateFormatVersion: 2010-09-09`, `Transform: AWS::Serverless-2016-10-31`). Environment target uses `!Ref EnvironmentName` (`dev` | `demo`).

## 1. Template Parameters & Globals

| Parameter | Default | Constraints | Purpose |
| :--- | :--- | :--- | :--- |
| `EnvironmentName` | `dev` | `dev`, `demo` | Resource naming prefix (`railfrost-${EnvironmentName}-...`) |
| `EngineBundleVersion` | `2.0.0` | `^2\.0\.0$` | Enforced Lambda bundle version |
| `DatasetVersion` | `demo-corridor-v1` | String | S3 fixture prefix & version lock |
| `EnableSnsDispatch` | `'false'` | `'false'`, `'true'` | Controls conditional creation of `OperatorAlertTopic` & `sns:Publish` permission |
| `LogRetentionDays` | `7` | `7` | CloudWatch LogGroup expiration days |
| `EphemeralTtlDays` | `7` | `7` | DynamoDB TTL epoch offset (`expires_at`) |
| `AllowedCorsOrigins` | `http://localhost:5173` | `CommaDelimitedList` | HTTP API CORS `AllowOrigins` |

**Function Globals:** `Runtime: python3.12`, `Architectures: [arm64]`, `Timeout: 20`, `MemorySize: 256`. Packaged runtime packages declared in [backend/src/requirements.txt](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/requirements.txt): `aws-lambda-powertools==3.42.1`, `jmespath==1.1.0`, `typing-extensions==4.16.0` (`boto3` provided natively by the AWS Lambda Python 3.12 runtime).

## 2. Core Data, Storage & Messaging Resources

| Logical ID | AWS Resource Type | Name Pattern | Key Security & Operational Configuration |
| :--- | :--- | :--- | :--- |
| `RailfrostTable` | `AWS::DynamoDB::Table` | `railfrost-${EnvironmentName}-state` | `PAY_PER_REQUEST`, Key Schema `PK (S HASH)` + `SK (S RANGE)`, `expires_at` TTL enabled, SSE enabled |
| `RailfrostFixturesBucket` | `AWS::S3::Bucket` | `railfrost-${EnvironmentName}-${AWS::AccountId}-fixtures` | All 4 `PublicAccessBlockConfiguration` flags `true`, `VersioningConfiguration: Enabled`, `AES256` SSE |
| `RailfrostFixturesBucketPolicy` | `AWS::S3::BucketPolicy` | Attached to `RailfrostFixturesBucket` | Explicit `Deny` on `s3:*` when `aws:SecureTransport: false` |
| `ScenarioBus` | `AWS::Events::EventBus` | `railfrost-${EnvironmentName}-scenarios` | Custom event bus isolating RAILFROST domain events |
| `ScenarioRequestedRule` | `AWS::Events::Rule` | `railfrost-${EnvironmentName}-scenario-requested` | Filters `source: ["railfrost.command"]`, `detail-type: ["ScenarioRequested"]`; target `ScenarioProcessingQueue` |
| `ScenarioProcessingDLQ` | `AWS::SQS::Queue` | `railfrost-${EnvironmentName}-scenario-dlq` | `MessageRetentionPeriod: 604800` (7d), `SqsManagedSseEnabled: true` |
| `ScenarioProcessingQueue` | `AWS::SQS::Queue` | `railfrost-${EnvironmentName}-scenario-queue` | `VisibilityTimeout: 120` (6x Worker timeout), `MessageRetentionPeriod: 604800` (7d), `SqsManagedSseEnabled: true`, `RedrivePolicy.maxReceiveCount: 3` -> `ScenarioProcessingDLQ` |
| `ScenarioProcessingQueuePolicy` | `AWS::SQS::QueuePolicy` | Attached to `ScenarioProcessingQueue` | Permits `events.amazonaws.com` `sqs:SendMessage` strictly conditioned on `aws:SourceArn = ScenarioRequestedRule.Arn` |

## 3. API, Auth & Compute Resources

| Logical ID | AWS Resource Type | Name Pattern | Key Security & Operational Configuration |
| :--- | :--- | :--- | :--- |
| `OperatorUserPool` | `AWS::Cognito::UserPool` | `railfrost-${EnvironmentName}-operators` | `AllowAdminCreateUserOnly: true` (no self-signup), `AutoVerifiedAttributes: [email]` |
| `OperatorUserPoolGroup` | `AWS::Cognito::UserPoolGroup` | `operator` | RBAC group verified in JWT `cognito:groups` |
| `OperatorUserPoolClient` | `AWS::Cognito::UserPoolClient` | `railfrost-${EnvironmentName}-operator-client` | `GenerateSecret: false`, `PreventUserExistenceErrors: ENABLED`, `ExplicitAuthFlows: [ALLOW_USER_SRP_AUTH, ALLOW_REFRESH_TOKEN_AUTH]` |
| `RailfrostHttpApi` | `AWS::Serverless::HttpApi` | Managed by SAM | `StageName: '$default'`, `ThrottlingBurstLimit: 20`, `ThrottlingRateLimit: 10`, JSON access logs to `HttpApiAccessLogGroup`, `OperatorJwtAuthorizer` bound to `OperatorUserPool` issuer + `OperatorUserPoolClient` audience |
| `CommandExecutionRole` | `AWS::IAM::Role` | `railfrost-${EnvironmentName}-command-role` | Least-privilege inline policy `RailfrostCommandLeastPrivilege` |
| `WorkerExecutionRole` | `AWS::IAM::Role` | `railfrost-${EnvironmentName}-worker-role` | Least-privilege inline policy `RailfrostWorkerLeastPrivilege` |
| `CommandFunction` | `AWS::Serverless::Function` | `railfrost-${EnvironmentName}-command` | Handler `railfrost.api.lambda_handler.lambda_handler`; 4 public GET/POST routes + 2 JWT-protected `/v1/operator/*` routes |
| `WorkerFunction` | `AWS::Serverless::Function` | `railfrost-${EnvironmentName}-worker` | Handler `railfrost.events.worker_handler.lambda_handler`; `ScenarioQueueTrigger` (`BatchSize: 5`, `ReportBatchItemFailures`) + `ScenarioDlqTrigger` (`BatchSize: 5`, `ReportBatchItemFailures`) |

## 4. Observability & Conditional Resources

| Logical ID | AWS Resource Type | Name / Condition | Key Configuration |
| :--- | :--- | :--- | :--- |
| `HttpApiAccessLogGroup` | `AWS::Logs::LogGroup` | `/aws/apigateway/railfrost-${EnvironmentName}-httpapi` | 7-day retention |
| `CommandFunctionLogGroup` | `AWS::Logs::LogGroup` | `/aws/lambda/railfrost-${EnvironmentName}-command` | 7-day retention |
| `WorkerFunctionLogGroup` | `AWS::Logs::LogGroup` | `/aws/lambda/railfrost-${EnvironmentName}-worker` | 7-day retention |
| `DlqVisibleMessagesAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-dlq-nonempty` | `AWS/SQS ApproximateNumberOfMessagesVisible >= 1` (`Period: 60`, `EvaluationPeriods: 1`, `TreatMissingData: notBreaching`) |
| `CommandFunctionErrorsAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-command-errors` | `AWS/Lambda Errors >= 1` on `CommandFunction` |
| `WorkerFunctionErrorsAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-worker-errors` | `AWS/Lambda Errors >= 1` on `WorkerFunction` |
| `ScenarioDlqExhaustedAlarm` | `AWS::CloudWatch::Alarm` | `railfrost-${EnvironmentName}-dlq-exhausted` | `RAILFROST ScenarioDlqExhausted >= 1` (`service=railfrost-worker`) |
| `OperatorAlertTopic` | `AWS::SNS::Topic` | Conditional: `IsSnsDispatchEnabled` | **Not created** under default `EnableSnsDispatch='false'` |

## 5. Out-of-Template Frontend Delivery Service

- **AWS Amplify Hosting (Manual/Console Setup on Approval):** Builds static assets from [frontend/](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/frontend) (`npm ci && npm run build`) into CDN hosting, receiving only non-secret public CloudFormation outputs (`VITE_RAILFROST_API_BASE_URL`, `VITE_RAILFROST_AWS_REGION`, `VITE_RAILFROST_COGNITO_USER_POOL_ID`, `VITE_RAILFROST_COGNITO_CLIENT_ID`).

## 6. Excluded / Prohibited Services Verification

Confirmed **absent** from both [infrastructure/template.yaml](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/template.yaml) and application code: NAT Gateway, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, Provisioned DynamoDB, SMS, and WhatsApp dispatch.
