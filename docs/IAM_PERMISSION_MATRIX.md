# RAILFROST v3.0 — IAM Least-Privilege Permission Matrix (Corrected & Verified)

> [!IMPORTANT]
> **CloudFormation Capability Requirement (`CAPABILITY_NAMED_IAM`):** Because [infrastructure/template.yaml](../infrastructure/template.yaml) assigns explicit `RoleName` values (including the Command, Worker, Simulation Controller, passenger/Judge PostConfirmation, operator auth, and conditional SageMaker roles), every `sam deploy` / CloudFormation execution **must specify `--capabilities CAPABILITY_NAMED_IAM`**. Zero Lambda execution roles attach `AdministratorAccess`, `PowerUserAccess`, `AWSLambdaBasicExecutionRole`, region-wide Cognito wildcards, or global `bedrock:*` foundation-model wildcards.

## 1. Command Lambda (`CommandExecutionRole`)

Role Name: `railfrost-${EnvironmentName}-command-role` | Trust Principal: `lambda.amazonaws.com`

| Statement SID | Actions Granted | Scoped Resource ARN / Condition | Functional Justification | Explicitly Denied / Absent |
| :--- | :--- | :--- | :--- | :--- |
| `CommandCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | `arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/railfrost-${EnvironmentName}-command:*` | Pre-provisioned 7-day log group writes via Powertools `Logger` & `Metrics` | No `logs:CreateLogGroup`, no `*` log group ARN |
| `DynamoCommandAccess` | `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:Query`, `dynamodb:TransactWriteItems` | `!GetAtt RailfrostTable.Arn` (`PK`/`SK` only — **0 GSIs exist**) | Existing scenario/operator/passenger flows plus `JUDGE#<sub>` ownership queries, atomic judge idempotency, per-judge/global daily counts, and concurrency slots | No `dynamodb:Scan`, no `dynamodb:DeleteItem`, no `/index/*` GSI needed (`0` GSIs) |
| `EventBridgeScenarioPut` | `events:PutEvents` | `!GetAtt ScenarioBus.Arn` | Publish validated `ScenarioRequested` events & authenticated operator replay/recovery events | No default bus `*`, no `events:PutRule` |
| `S3VersionedFixtureReadApi` | `s3:GetObject` | `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*` and `${RailfrostFixturesBucket.Arn}/demo-corridor-v2/*` | Read corridor/zone/metadata JSON + `demo-corridor-v2` 20-template / 500-cohort fixtures | No `s3:PutObject`, no `s3:DeleteObject`, no `s3:ListBucket` |
| `SqsDlqAttributeRead` | `sqs:GetQueueAttributes` | `!GetAtt ScenarioProcessingDLQ.Arn` | Live queue depth visibility in `GET /v1/operator/overview` | No `sqs:ReceiveMessage`, no `sqs:DeleteMessage` |
| `SqsSimulationCycleEnqueue` | `sqs:SendMessage` | `!GetAtt SimulationCycleQueue.Arn` | Enqueue Cycle 1 / resumed cycle upon authenticated operator request | Scoped strictly to `SimulationCycleQueue.Arn` |

## 2. Worker Lambda (`WorkerExecutionRole`)

Role Name: `railfrost-${EnvironmentName}-worker-role` | Trust Principal: `lambda.amazonaws.com`

| Statement SID | Actions Granted | Scoped Resource ARN / Condition | Functional Justification | Explicitly Denied / Absent |
| :--- | :--- | :--- | :--- | :--- |
| `WorkerCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | `arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/railfrost-${EnvironmentName}-worker:*` | Powertools structured JSON logs & EMF metrics emission | No `logs:CreateLogGroup`, no `*` log group ARN |
| `SqsWorkerConsume` | `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility`, `sqs:GetQueueAttributes` | `!GetAtt ScenarioProcessingQueue.Arn`, `!GetAtt ScenarioProcessingDLQ.Arn` | **Required by two implemented Lambda SQS EventSourceMappings (`ScenarioQueueTrigger` + `ScenarioDlqTrigger`):** `WorkerFunction` explicitly implements `_is_dlq_record` / `_process_dlq_record` ([worker_handler.py](../backend/src/railfrost/events/worker_handler.py)) and already runs `WorkerFunctionScenarioDlqTrigger` live in `railfrost-demo` to archive exhausted SQS & EventBridge DLQ records into `INDEX#DLQ` (`ScenarioProcessingQueue` `VisibilityTimeout=120s`, `maxReceiveCount=5`) | No `sqs:SendMessage`, no `sqs:PurgeQueue`, no wildcard queues |
| `DynamoWorkerStateAndIdempotency` | `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:DeleteItem`, `dynamodb:TransactWriteItems` | `!GetAtt RailfrostTable.Arn` | Existing worker result writes and Powertools lock cleanup; transactionally mark a Judge execution slot released once when the worker reaches a terminal state | No `dynamodb:Scan`, no `dynamodb:Query`, no wildcard table ARN |
| `S3VersionedFixtureRead` | `s3:GetObject` | `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*` | Load immutable v2 JSON files during coupled engine execution | No `s3:PutObject`, no `s3:DeleteObject` |
| `OptionalOperatorSnsPublish` *(Conditional)* | `sns:Publish` | `!Ref OperatorAlertTopic` (**ONLY** if `EnableSnsDispatch == 'true'`) | Future operator SNS fanout after explicit Founder cost approval | Completely omitted from synthesized IAM policy under default `EnableSnsDispatch='false'` |

## 2B. Simulation Controller, Auth Triggers & SageMaker Serverless Roles (v3.0)

| IAM Resource | Statement SID | Actions Granted | Exact Scoped Resource ARN / Condition | Least-Privilege Verification |
| :--- | :--- | :--- | :--- | :--- |
| `SimulationControllerRole` (`railfrost-${Env}-sim-controller-role`) | `SimControllerCloudWatchLogs`, `SimCycleSqsConsumeAndSchedule`, `SimControllerDynamoAtomicState`, `SimControllerS3CorridorV2Read`, `SimControllerBedrockBoundedConverse`, Conditional `SimControllerSageMakerInvoke` | `logs:CreateLogStream`, `logs:PutLogEvents`; `sqs:ReceiveMessage/DeleteMessage/ChangeMessageVisibility/GetQueueAttributes/SendMessage`; `dynamodb:Get/Put/Update/Delete/Query/TransactWriteItems`; `s3:GetObject`; `bedrock:InvokeModel`; `sagemaker:InvokeEndpoint` *(if `EnableSageMakerEndpoint='true'`)* | Strictly scoped to: `SimulationCycleQueue.Arn` (`VisibilityTimeout=540s` = `6×90s`, `maxReceiveCount=5`), `RailfrostTable.Arn` (`DeleteItem` preserved for Powertools idempotency), `demo-corridor-v2/*`, exact `apac.amazon.nova-lite-v1:0` inference profile ARN + **exact 6 verified APAC destination region model ARNs** (`ap-south-1`, `ap-southeast-1`, `ap-southeast-2`, `ap-northeast-1`, `ap-northeast-2`, `ap-northeast-3`), and `DelayForecast` endpoint | Zero `bedrock:*` global wildcard, zero `dynamodb:Scan`, zero `ScenarioProcessingDLQ` access, zero Cognito/S3 write rights |
| `PassengerPostConfirmationRole` (`railfrost-${Env}-pax-postconf-role`) | `PostConfCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | Exact log group `/aws/lambda/railfrost-${Env}-pax-postconf:*` | Separated from Cognito policy to break CFN cycle cleanly |
| `JudgePostConfirmationRole` (`railfrost-${Env}-judge-postconf-role`) | `PostConfCloudWatchLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | Exact log group `/aws/lambda/railfrost-${Env}-judge-postconf:*` | No scenario, operator, or passenger data access |
| `JudgePostConfirmationGroupPolicy` *(Standalone `AWS::IAM::Policy`)* | `AssignJudgeGroupOnly` | `cognito-idp:AdminAddUserToGroup` | Exact `!GetAtt JudgeUserPool.Arn` | Judge-only trigger enforces email verification and constant group name `judge` |
| `PassengerPostConfirmationGroupPolicy` *(Standalone `AWS::IAM::Policy`)* | `AssignPassengerGroupOnly` | `cognito-idp:AdminAddUserToGroup` | Exact **`!GetAtt PassengerUserPool.Arn`** *(eliminates `userpool/${AWS::Region}_*` wildcard while avoiding circular dependency)* | Handler (`cognito_triggers.py`) ignores non-`ConfirmSignUp` triggers and forces `GroupName='passenger'` strictly |
| `OperatorAuthBasicRole` (`railfrost-${Env}-op-auth-basic-role`) | `OpAuthChallengeLogs` | `logs:CreateLogStream`, `logs:PutLogEvents` | Exact log groups `...-op-define-auth:*` & `...-op-create-auth:*` | Zero DynamoDB, Cognito admin, S3, SQS, or AI permissions |
| `OperatorVerifyAuthRole` (`railfrost-${Env}-op-verify-auth-role`) | `OpVerifyLogs`, `DynamoOperatorAuthCodeVerifyOnly` | `logs:CreateLogStream`, `logs:PutLogEvents`; `dynamodb:GetItem`, `dynamodb:UpdateItem` | `!GetAtt RailfrostTable.Arn` **WITH IAM Condition** `ForAllValues:StringLike dynamodb:LeadingKeys: ["OP_AUTH#*"]` | Matches `OPERATOR_CODE_PK_PREFIX = "OP_AUTH#CODE#"` in `dynamo_keys.py` (`PK="OP_AUTH#CODE#CURRENT"`); trigger cannot read/write any other partition |
| `SageMakerExecutionRole` *(Conditional `IsSageMakerEnabled`)* | `SageMakerLogs`, `SageMakerReadModelTarball`, `SageMakerPullSklearnContainer`, `SageMakerEcrAuthToken` | CloudWatch endpoint logs; `s3:GetObject`; ECR pull; `ecr:GetAuthorizationToken` | `/aws/sagemaker/Endpoints/railfrost-${Env}-delay-forecast*`, `${RailfrostFixturesBucket.Arn}/ml/*`, `720646828776:repository/sagemaker-scikit-learn` (`*` required by AWS for `ecr:GetAuthorizationToken` only) | Scale-to-zero Serverless inference container (`2048 MB`, `MaxConcurrency: 2`), omitted when disabled |

## 3. Service-to-Service Resource Policies & Cognito Invoke Permissions

| Resource | Principal | Action & Exact Condition | Purpose |
| :--- | :--- | :--- | :--- |
| `ScenarioProcessingQueuePolicy` | `events.amazonaws.com` | `sqs:SendMessage` on `ScenarioProcessingQueue` WHERE **`aws:SourceArn = ScenarioRequestedRule.Arn` AND `aws:SourceAccount = !Ref AWS::AccountId`** | Dual confused-deputy defense on EventBridge target delivery |
| `ScenarioProcessingDlqPolicy` | `events.amazonaws.com` | `sqs:SendMessage` on `ScenarioProcessingDLQ` WHERE **`aws:SourceArn = ScenarioRequestedRule.Arn` AND `aws:SourceAccount = !Ref AWS::AccountId`** | Dual confused-deputy defense on EventBridge `DeadLetterConfig` delivery |
| `PassengerPostConfirmationPermission` | `cognito-idp.amazonaws.com` | `lambda:InvokeFunction` on `PassengerPostConfirmationFunction` WHERE `aws:SourceArn = PassengerUserPool.Arn` | Authorizes Passenger pool `PostConfirmation` trigger only |
| `JudgePostConfirmationPermission` | `cognito-idp.amazonaws.com` | `lambda:InvokeFunction` on `JudgePostConfirmationFunction` WHERE `aws:SourceArn = JudgeUserPool.Arn` | Authorizes the separate Judge pool confirmation trigger only |
| `OperatorDefineAuthPermission`, `OperatorCreateAuthPermission`, `OperatorVerifyAuthPermission` | `cognito-idp.amazonaws.com` | `lambda:InvokeFunction` on each auth Lambda WHERE `aws:SourceArn = OperatorUserPool.Arn` | Authorizes Operator pool `CUSTOM_AUTH` triggers strictly from `OperatorUserPool` |
| `RailfrostFixturesBucketPolicy` | `*` *(Deny rule)* | `Deny s3:*` on Bucket & `/*` WHERE `aws:SecureTransport = false` | Blocks unencrypted HTTP access across all principals |
| SAM `HttpApi` Lambda Invoke Permissions | `apigateway.amazonaws.com` | `lambda:InvokeFunction` scoped per API route ARN | Managed by `AWS::Serverless::Function` `HttpApi` event mappings |

## 4. Separation of Duties: Deployment Principal vs. Runtime Roles

- **Runtime Roles:** Defined solely in [infrastructure/template.yaml](../infrastructure/template.yaml) with zero CloudFormation, IAM, or S3 write/PutObject privileges.
- **Human / Founder Deployment Principal (External):** Used strictly during authorized `sam deploy` / fixture & model upload / Cognito admin setup / operator OTP issuance (`scripts/issue_operator_access_code.py`). Root account credentials must never be used; zero IAM keys reside in the repository or browser bundle.
