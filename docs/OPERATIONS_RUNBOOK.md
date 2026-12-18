# RAILFROST v2.0 — Operations Runbook

## 1. Operational Baseline (`ap-south-1`)

- **Runtime:** Python 3.12 (`arm64`), 256 MB RAM, `20s` timeout (`CommandFunction` & `WorkerFunction`).
- **SQS Buffering:** `ScenarioProcessingQueue` `VisibilityTimeout = 120s` (`6x` Worker timeout), `BatchSize = 5`, `maxReceiveCount = 3`, `ReportBatchItemFailures = true`, 7-day (`604800s`) retention on queue & DLQ.
- **Data Retention & Dashboards:** 7-day CloudWatch Logs retention on all 3 log groups (`requestId`, `routeKey`, `status`, `latencyMs` — client IPs excluded from HTTP API access logs); 7-day DynamoDB `expires_at` TTL across scenarios, results, API idempotency, Worker idempotency, `INDEX#SCENARIOS`, and `INDEX#DLQ`; CloudWatch **`RAILFROST-Operations-Dashboard`** monitors live API/Lambda/SQS/DLQ/DynamoDB and `RAILFROST` metrics.
- **SMS / SNS Dispatch:** Disabled by default (`EnableSnsDispatch='false'`). Alert Gate always emits `dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"` and `delivered = False`.

## 2. CloudWatch Alarm Triage

| Alarm Name | Trigger Condition | Immediate Operator Triage Steps |
| :--- | :--- | :--- |
| `railfrost-<env>-dlq-nonempty` | `AWS/SQS ApproximateNumberOfMessagesVisible >= 1` on DLQ | Open **Operations Command** (`GET /v1/operator/overview`) and check `dlq_status`; inspect Worker logs filtering by `scenario_id`/`event_id` for root `failure_reason_code`. |
| `railfrost-<env>-dlq-exhausted` | `RAILFROST ScenarioDlqExhausted >= 1` (Worker consumed DLQ record) | Confirm `dlq_origin` in Operations Command `INDEX#DLQ`: `SQS_WORKER_REDRIVE` (worker failed past 3 receives) vs `EVENTBRIDGE_TARGET_DELIVERY` (EventBridge-to-SQS delivery failed past `RetryPolicy`; inspect sanitized `eventbridge_failure` `error_code`/`rule_arn`). Fix root cause, then run `REPROCESS_FAILED_SCENARIO`. |
| `railfrost-<env>-worker-errors` | `AWS/Lambda Errors >= 1` on `WorkerFunction` | Inspect `/aws/lambda/railfrost-<env>-worker` CloudWatch logs; verify private S3 bucket objects (`demo-corridor-v1/*`) exist and DynamoDB table throttling isn't occurring. |
| `railfrost-<env>-command-errors` | `AWS/Lambda Errors >= 1` on `CommandFunction` | Inspect `/aws/lambda/railfrost-<env>-command` and `/aws/apigateway/railfrost-<env>-httpapi` access logs for 5xx root cause (EventBridge PutEvents, S3, or DynamoDB permissions). |

## 3. Controlled Operator Actions (`POST /v1/operator/scenarios/{id}/acknowledge`)

All operator `/v1/operator/*` actions require valid Cognito User Pool JWT membership in the `operator` group. Scenario creation (`POST /v1/scenarios`) also requires an authenticated, admin-provisioned Cognito user JWT via `OperatorJwtAuthorizer` (while `GET` read endpoints remain public).

1. **`ACKNOWLEDGE`:** Appends an immutable operator review note to `SCENARIO#<id> / META` (`operator_acknowledgements`) without altering lifecycle state or dispatching external alerts.
2. **`REPLAY_DUPLICATE_EVENT`:** Re-publishes the stored `ScenarioRequested` event to EventBridge preserving the **original `event_id`** to verify Powertools DynamoDB idempotency cleanly drops/short-circuits duplicate logical effects on `COMPLETE` scenarios.
3. **`REPROCESS_FAILED_SCENARIO`:** Permitted **only** when `META.state == FAILED`. Transitions `META` & `INDEX#SCENARIOS` back to `ACCEPTED` with `dlq_archived = false`, **mints a fresh `event_id`** so Powertools treats it as a new logical recovery attempt, and publishes `ScenarioRequested`.

## 4. Common Incident Resolution

- **Missing S3 Dataset (`DATASET_OBJECT_MISSING`):** Resolve the actual CloudFormation-generated fixtures bucket from stack output `PlannedFixturesBucketName` (`aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1`), upload missing JSON file(s) from [datasets/demo-corridor-v1](../datasets/demo-corridor-v1) to `s3://<PlannedFixturesBucketName>/demo-corridor-v1/`, then run `REPROCESS_FAILED_SCENARIO` on affected `FAILED` scenarios.
- **Unauthenticated Scenario Submission (`401`):** Because `POST /v1/scenarios` attaches `OperatorJwtAuthorizer` and `AllowAdminCreateUserOnly: true` is enabled on `OperatorUserPool`, callers must sign in with an admin-provisioned Cognito account (never self-signup).
- **CORS Rejection in Browser (`403` / Missing ACAO Header):** Verify the Amplify domain (`https://<branch>.<app-id>.amplifyapp.com`) matches `AllowedCorsOrigins` in the deployed CloudFormation parameters (update via SAM parameter override cleanly).
- **Cognito `403 OPERATOR_GROUP_REQUIRED`:** Confirm the operator user was explicitly assigned to the Cognito User Pool group named `operator`.
