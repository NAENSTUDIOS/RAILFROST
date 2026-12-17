# RAILFROST v2.0 — Operations Runbook

## 1. Operational Baseline (`ap-south-1`)

- **Runtime:** Python 3.12 (`arm64`), 256 MB RAM, `20s` timeout (`CommandFunction` & `WorkerFunction`).
- **SQS Buffering:** `ScenarioProcessingQueue` `VisibilityTimeout = 120s` (`6x` Worker timeout), `BatchSize = 5`, `maxReceiveCount = 3`, `ReportBatchItemFailures = true`, 7-day (`604800s`) retention on queue & DLQ.
- **Data Retention:** 7-day CloudWatch Logs retention on all 3 log groups; 7-day DynamoDB `expires_at` TTL across scenarios, results, API idempotency, Worker idempotency, `INDEX#SCENARIOS`, and `INDEX#DLQ`.
- **SMS / SNS Dispatch:** Disabled by default (`EnableSnsDispatch='false'`). Alert Gate always emits `dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"` and `delivered = False`.

## 2. CloudWatch Alarm Triage

| Alarm Name | Trigger Condition | Immediate Operator Triage Steps |
| :--- | :--- | :--- |
| `railfrost-<env>-dlq-nonempty` | `AWS/SQS ApproximateNumberOfMessagesVisible >= 1` on DLQ | Open **Operations Command** (`GET /v1/operator/overview`) and check `dlq_status`; inspect Worker logs filtering by `scenario_id`/`event_id` for root `failure_reason_code`. |
| `railfrost-<env>-dlq-exhausted` | `RAILFROST ScenarioDlqExhausted >= 1` (Worker consumed DLQ record) | Confirm scenario row shows `FAILED` + `dlq_archived: true` in `INDEX#DLQ`. Identify systemic cause (e.g., missing S3 fixture vs transient outage). After root cause fix, use `REPROCESS_FAILED_SCENARIO`. |
| `railfrost-<env>-worker-errors` | `AWS/Lambda Errors >= 1` on `WorkerFunction` | Inspect `/aws/lambda/railfrost-<env>-worker` CloudWatch logs; verify private S3 bucket objects (`demo-corridor-v1/*`) exist and DynamoDB table throttling isn't occurring. |
| `railfrost-<env>-command-errors` | `AWS/Lambda Errors >= 1` on `CommandFunction` | Inspect `/aws/lambda/railfrost-<env>-command` and `/aws/apigateway/railfrost-<env>-httpapi` access logs for 5xx root cause (EventBridge PutEvents, S3, or DynamoDB permissions). |

## 3. Controlled Operator Actions (`POST /v1/operator/scenarios/{id}/acknowledge`)

All operator actions require valid Cognito User Pool JWT membership in the `operator` group.

1. **`ACKNOWLEDGE`:** Appends an immutable operator review note to `SCENARIO#<id> / META` (`operator_acknowledgements`) without altering lifecycle state or dispatching external alerts.
2. **`REPLAY_DUPLICATE_EVENT`:** Re-publishes the stored `ScenarioRequested` event to EventBridge preserving the **original `event_id`** to verify Powertools DynamoDB idempotency cleanly drops/short-circuits duplicate logical effects on `COMPLETE` scenarios.
3. **`REPROCESS_FAILED_SCENARIO`:** Permitted **only** when `META.state == FAILED`. Transitions `META` & `INDEX#SCENARIOS` back to `ACCEPTED` with `dlq_archived = false`, **mints a fresh `event_id`** so Powertools treats it as a new logical recovery attempt, and publishes `ScenarioRequested`.

## 4. Common Incident Resolution

- **Missing S3 Dataset (`DATASET_OBJECT_MISSING`):** Upload missing JSON file(s) from [datasets/demo-corridor-v1](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/datasets/demo-corridor-v1) to `s3://<fixtures-bucket>/demo-corridor-v1/`, then run `REPROCESS_FAILED_SCENARIO` on affected `FAILED` scenarios.
- **CORS Rejection in Browser (`403` / Missing ACAO Header):** Verify the Amplify domain (`https://<branch>.<app-id>.amplifyapp.com`) matches `AllowedCorsOrigins` in the deployed CloudFormation parameters (update via SAM parameter override cleanly).
- **Cognito `403 OPERATOR_GROUP_REQUIRED`:** Confirm the operator user was explicitly assigned to the Cognito User Pool group named `operator`.
