# RAILFROST v2.0 — Operations Runbook

## 1. Operational Baseline (`ap-south-1`)

- **Runtime:** Python 3.12 (`arm64`), 256 MB RAM, `20s` timeout (`CommandFunction` & `WorkerFunction`).
- **SQS Buffering:** `ScenarioProcessingQueue` `VisibilityTimeout = 120s` (`6x` Worker timeout), `BatchSize = 5`, `maxReceiveCount = 5`, `ReportBatchItemFailures = true`, 7-day (`604800s`) retention on queue & DLQ.
- **Data Retention & Dashboards:** 7-day CloudWatch Logs retention on all log groups (`requestId`, `routeKey`, `status`, `latencyMs` — client IPs excluded from HTTP API access logs); 7-day DynamoDB `expires_at` TTL across scenarios, results, API idempotency, Worker idempotency, Judge-owned history/quotas, `INDEX#SCENARIOS`, and `INDEX#DLQ`; CloudWatch **`RAILFROST-Operations-Dashboard`** monitors configured API/Lambda/SQS/DLQ/DynamoDB and `RAILFROST` metrics.
- **SMS / SNS Dispatch:** Disabled by default (`EnableSnsDispatch='false'`). Alert Gate always emits `dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"` and `delivered = False`.

## 2. CloudWatch Alarm Triage

| Alarm Name | Trigger Condition | Immediate Operator Triage Steps |
| :--- | :--- | :--- |
| `railfrost-<env>-dlq-nonempty` | `AWS/SQS ApproximateNumberOfMessagesVisible >= 1` on DLQ | Open **Operations Command** (`GET /v1/operator/overview`) and check `dlq_status`; inspect Worker logs filtering by `scenario_id`/`event_id` for root `failure_reason_code`. |
| `railfrost-<env>-dlq-exhausted` | `RAILFROST ScenarioDlqExhausted >= 1` (Worker consumed DLQ record) | Confirm `dlq_origin` in Operations Command `INDEX#DLQ`: `SQS_WORKER_REDRIVE` (worker failed past 3 receives) vs `EVENTBRIDGE_TARGET_DELIVERY` (EventBridge-to-SQS delivery failed past `RetryPolicy`; inspect sanitized `eventbridge_failure` `error_code`/`rule_arn`). Fix root cause, then run `REPROCESS_FAILED_SCENARIO`. |
| `railfrost-<env>-worker-errors` | `AWS/Lambda Errors >= 1` on `WorkerFunction` | Inspect `/aws/lambda/railfrost-<env>-worker` CloudWatch logs; verify private S3 bucket objects (`demo-corridor-v1/*`) exist and DynamoDB table throttling isn't occurring. |
| `railfrost-<env>-command-errors` | `AWS/Lambda Errors >= 1` on `CommandFunction` | Inspect `/aws/lambda/railfrost-<env>-command` and `/aws/apigateway/railfrost-<env>-httpapi` access logs for 5xx root cause (EventBridge PutEvents, S3, or DynamoDB permissions). |

## 3. Maintainer-only: Issue Command Center Access Code

This command is for the authorized project maintainer, **not judges**. It requires the existing Python virtual environment, AWS credentials with appropriate DynamoDB permissions, and access to the deployed `railfrost-demo-state` table.

```powershell
$env:PYTHONPATH = "backend\src"
$env:AWS_REGION = "ap-south-1"

.\.venv\Scripts\python.exe scripts\issue_operator_access_code.py `
  --table-name railfrost-demo-state `
  --operator-username railfrost-command-operator
```

The command generates a 128-bit, single-use Command Center access code. The code expires after 10 minutes and allows a maximum of five attempts. Only its salted SHA-256 hash is stored in DynamoDB.

The plaintext code is displayed once and must be shared privately with an authorized evaluator when needed. Never commit, publish, screenshot, or embed a generated access code in GitHub, README, video, or public submission materials.

The existing `--revoke` option can invalidate the active code:

```powershell
.\.venv\Scripts\python.exe scripts\issue_operator_access_code.py `
  --table-name railfrost-demo-state `
  --operator-username railfrost-command-operator `
  --revoke
```

This revoke invocation is documented only; do not execute it unless a maintainer intentionally needs to revoke the active code.

## 4. Judge Preview and Self-Service Workspace

- **`/judge`:** Public, read-only view over a curated precomputed synthetic snapshot. It does not create an authenticated session or call the API/AWS.
- **`/judge/workspace`:** Separate Judge Cognito pool; self-registration requires email confirmation, and sign-in uses SRP. Judge sessions have no operator or passenger privileges.
- Judge requests use only `/v1/judge/*`; the backend requires the `judge` group, expected client audience, and JWT subject. Scenario/result/history reads are owner-scoped; judge records remain hidden from the public legacy scenario GET route.
- Default limits are 5 new scenarios per judge per UTC day, 2 concurrent executions per judge, and 50 total judge scenarios per UTC day. Configuration ceilings are 10, 3, and 250 respectively. Results and quota/idempotency records expire through the seven-day DynamoDB TTL.
- Processing reuses EventBridge → SQS → Worker and the deterministic engines. Judge executions do not invoke Bedrock/SageMaker, send passenger notifications, start simulations, or expose operator/DLQ recovery controls.
- These routes, Cognito resources, authorizer, and quotas are implemented locally and require a separately approved deployment. Do not claim production availability until deployment and live verification are authorized.

## 5. Controlled Operator Actions (`POST /v1/operator/scenarios/{id}/acknowledge`)

All Command Center `/v1/operator/*` actions require valid Cognito User Pool JWT membership in the `operator` group. The JWT is obtained only after one-time `CUSTOM_AUTH` access-code redemption for the designated operator; password-based `USER_SRP_AUTH` is not the Command Center login mechanism. Scenario creation (`POST /v1/scenarios`) also requires authorization via `OperatorJwtAuthorizer` (while `GET` read endpoints remain public).

1. **`ACKNOWLEDGE`:** Appends an immutable operator review note to `SCENARIO#<id> / META` (`operator_acknowledgements`) without altering lifecycle state or dispatching external alerts.
2. **`REPLAY_DUPLICATE_EVENT`:** Re-publishes the stored `ScenarioRequested` event to EventBridge preserving the **original `event_id`** to verify Powertools DynamoDB idempotency cleanly drops/short-circuits duplicate logical effects on `COMPLETE` scenarios.
3. **`REPROCESS_FAILED_SCENARIO`:** Permitted **only** when `META.state == FAILED`. Transitions `META` & `INDEX#SCENARIOS` back to `ACCEPTED` with `dlq_archived = false`, **mints a fresh `event_id`** so Powertools treats it as a new logical recovery attempt, and publishes `ScenarioRequested`.

## 6. Common Incident Resolution

- **Missing S3 Dataset (`DATASET_OBJECT_MISSING`):** Resolve the actual CloudFormation-generated fixtures bucket from stack output `PlannedFixturesBucketName` (`aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1`), upload missing JSON file(s) from [datasets/demo-corridor-v1](../datasets/demo-corridor-v1) to `s3://<PlannedFixturesBucketName>/demo-corridor-v1/`, then run `REPROCESS_FAILED_SCENARIO` on affected `FAILED` scenarios.
- **Unauthenticated Scenario Submission (`401`):** Because `POST /v1/scenarios` attaches `OperatorJwtAuthorizer`, callers must use an authorized Cognito session. Command Center access requires a valid, temporary one-time access code redeemed through `CUSTOM_AUTH`; never self-signup or use the password-based SRP flow for Command Center access.
- **CORS Rejection in Browser (`403` / Missing ACAO Header):** Verify the Amplify domain (`https://<branch>.<app-id>.amplifyapp.com`) matches `AllowedCorsOrigins` in the deployed CloudFormation parameters (update via SAM parameter override cleanly).
- **Cognito `403 OPERATOR_GROUP_REQUIRED`:** Confirm the operator user was explicitly assigned to the Cognito User Pool group named `operator`.
