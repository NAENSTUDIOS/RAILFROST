# RAILFROST v2.0 — IAM Least-Privilege Permission Matrix

> [!IMPORTANT]
> **Audit Principle:** Every runtime IAM policy in [infrastructure/template.yaml](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/template.yaml) uses custom inline policies scoped to explicit resource ARNs and prefixes. Neither Lambda execution role attaches AWS managed `AdministratorAccess`, `PowerUserAccess`, or wildcard `*` data-plane resource ARNs (`AWSLambdaBasicExecutionRole` is avoided in favor of log-group-scoped ARNs).

## 1. Command Lambda (`CommandExecutionRole`)

Role Name: `railfrost-${EnvironmentName}-command-role` | Trust Principal: `lambda.amazonaws.com`

| Statement SID | Actions Granted | Scoped Resource ARN / Condition | Functional Justification | Explicitly Denied / Absent |
| :--- | :--- | :--- | :--- | :--- |
| `CommandCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | `arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/railfrost-${EnvironmentName}-command:*` | Pre-provisioned 7-day log group writes via Powertools `Logger` & `Metrics` | No `logs:CreateLogGroup`, no `*` log group ARN |
| `DynamoCommandAccess` | `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:Query` | `!GetAtt RailfrostTable.Arn` | Reserve `IDEMPOTENCY#API#*`, create/read `SCENARIO#*` `META`/`ENGINE#*`/`RESULT#SUMMARY`, update `INDEX#SCENARIOS`, query `INDEX#SCENARIOS` / `INDEX#DLQ`, reopen failed scenarios | No `dynamodb:Scan`, no `dynamodb:DeleteItem`, no wildcard table ARN |
| `EventBridgeScenarioPut` | `events:PutEvents` | `!GetAtt ScenarioBus.Arn` | Publish validated `ScenarioRequested` events & authenticated operator replay/recovery events | No default bus `*`, no rule modification (`events:PutRule`) |
| `S3VersionedFixtureReadApi` | `s3:GetObject` | `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*` | Read corridor/zone/metadata JSON for `/v1/scenarios`, `/v1/corridors/*`, and `/v1/stations/*/zones` | No `s3:PutObject`, no `s3:DeleteObject`, no `s3:ListBucket` |
| `SqsDlqAttributeRead` | `sqs:GetQueueAttributes` | `!GetAtt ScenarioProcessingDLQ.Arn` | Live queue depth visibility in `GET /v1/operator/overview` | No `sqs:SendMessage`, no `sqs:ReceiveMessage`, no `sqs:DeleteMessage` |

**Security Finding (`CommandExecutionRole`):** All 5 statements are strictly necessary for implemented [lambda_handler.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/api/lambda_handler.py) operations. Prefix-scoped `s3:GetObject` (`${Bucket}/${DatasetVersion}/*`) blocks access to any other object prefix or bucket.

## 2. Worker Lambda (`WorkerExecutionRole`)

Role Name: `railfrost-${EnvironmentName}-worker-role` | Trust Principal: `lambda.amazonaws.com`

| Statement SID | Actions Granted | Scoped Resource ARN / Condition | Functional Justification | Explicitly Denied / Absent |
| :--- | :--- | :--- | :--- | :--- |
| `WorkerCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | `arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/railfrost-${EnvironmentName}-worker:*` | Powertools structured JSON logs & EMF metrics emission | No `logs:CreateLogGroup`, no `*` log group ARN |
| `SqsWorkerConsume` | `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility`, `sqs:GetQueueAttributes` | `!GetAtt ScenarioProcessingQueue.Arn`, `!GetAtt ScenarioProcessingDLQ.Arn` | AWS Lambda SQS event-source mapping polling, visibility heartbeats, partial-batch deletion across processing queue & DLQ exhaustion observation trigger | No `sqs:SendMessage` loop, no `sqs:PurgeQueue` |
| `DynamoWorkerStateAndIdempotency` | `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:DeleteItem` | `!GetAtt RailfrostTable.Arn` | `Put/Update` for `META`, 5 `ENGINE#*`, `RESULT#SUMMARY`, `INDEX#SCENARIOS`, `INDEX#DLQ`; `DeleteItem` specifically required by Powertools `DynamoDBPersistenceLayer` to clear failed/expired `EVENT#IDEMPOTENCY` locks | No `dynamodb:Scan`, no `dynamodb:Query`, no wildcard table ARN |
| `S3VersionedFixtureRead` | `s3:GetObject` | `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*` | Load 5 immutable JSON files during coupled engine execution | No `s3:PutObject`, no `s3:DeleteObject` |
| `OptionalOperatorSnsPublish` *(Conditional)* | `sns:Publish` | `!Ref OperatorAlertTopic` (**ONLY** if `EnableSnsDispatch == 'true'`) | Future operator SNS fanout after explicit Founder cost approval (`!If [IsSnsDispatchEnabled, ..., !Ref AWS::NoValue]`) | Completely omitted from synthesized IAM policy under default `EnableSnsDispatch='false'`; no SMS/WhatsApp permissions ever |

## 3. Service-to-Service Resource Policies

| Resource Policy | Principal | Action & Condition | Purpose |
| :--- | :--- | :--- | :--- |
| `ScenarioProcessingQueuePolicy` | `events.amazonaws.com` | `sqs:SendMessage` on `ScenarioProcessingQueue` WHERE `aws:SourceArn = ScenarioRequestedRule.Arn` | Prevents confused-deputy injection into processing queue from any other rule or bus |
| `RailfrostFixturesBucketPolicy` | `*` (Deny rule) | `Deny s3:*` on Bucket & `/*` WHERE `aws:SecureTransport = false` | Blocks unencrypted HTTP access to S3 objects across all principals |
| SAM `HttpApi` Lambda Invoke Permissions | `apigateway.amazonaws.com` | `lambda:InvokeFunction` scoped per API route ARN | Managed cleanly by `AWS::Serverless::Function` `HttpApi` event mappings |

## 4. Residual Wildcards & Separation of Duties Assessment

1. **Zero Data-Plane Wildcards:** DynamoDB, SQS, EventBridge, and SNS permissions reference exact single resource ARNs; S3 permissions use exact `${DatasetVersion}/*` key prefix; CloudWatch Log statements end in `:*` solely to match dynamic log stream names inside the explicit log group ARN (`log-group:/aws/lambda/railfrost-<env>-<fn>:*`).
2. **Event Loop Isolation:** Worker Lambda cannot call `events:PutEvents`, and Command Lambda cannot receive/delete SQS messages or invoke `WorkerFunction` synchronously, eliminating feedback loops and enforcing asynchronous decoupling.
3. **Human Deployment Principal (External):** Deployment requires an external administrative/CI IAM principal with CloudFormation, SAM deployment artifact bucket, IAM role creation, and initial S3 `PutObject` fixture upload permissions. Zero IAM keys exist anywhere in the repository or frontend bundle.
