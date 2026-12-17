# RAILFROST v2.0 — Final AWS Deployment Approval Sheet

> [!CAUTION]
> **Authorization Status:** `PENDING FOUNDER APPROVAL` (`DeploymentAuthorized: false`). No AWS resource, IAM role, S3 object, Cognito user, or Amplify app has been provisioned.

---

## 1. Local Development Cost vs. AWS Runtime Cost Separation

| Cost Category | Scope | Financial Impact |
| :--- | :--- | :--- |
| **Local Engineering & Validation (Phase 1–5)** | Python `3.12.10` `.venv`, `aws-lambda-powertools`, `boto3`, React/Vite/Vitest `@rollup/wasm-node`, local `sam validate` / `sam build`, Botocore `Stubber` tests | **$0.00 AWS cloud charge** (local workstation only) |
| **SAM Packaging Upload (`sam deploy --no-execute-changeset`)** | Uploads zipped Python Lambda build artifacts into AWS SAM CLI deployment S3 bucket | Minimal S3 storage (`~$0.01/mo`) — **triggers first AWS bucket write** |
| **CloudFormation Execution (`sam deploy` / Execute Change Set)** | Creates DynamoDB, S3, EventBridge, SQS/DLQ, Cognito, HTTP API, Lambdas, CloudWatch LogGroups & Alarms | **Billable AWS resources created** under pay-as-you-go metering (`ap-south-1`) |
| **Amplify App Creation & Hosting** | Builds & hosts `frontend/dist` Vite SPA on AWS CDN | **Billable Amplify build/hosting minutes & egress** beyond Free Tier |

---

## 2. Exact AWS Resource Approval Table (`ap-south-1`)

| Resource (Qty) | Configuration Summary | IAM / Security Scope | Data Retention |
| :--- | :--- | :--- | :--- |
| `RailfrostTable` (`1` DynamoDB Table) | `PAY_PER_REQUEST`, `PK`/`SK` keys, SSE enabled | Accessed via exact Table ARN only (no `Scan`) | **7 days** TTL (`expires_at`) on all ephemeral items & indexes |
| `RailfrostFixturesBucket` + Policy (`1` Bucket + `1` Policy) | Private, all 4 Public Access Blocks `true`, Versioning `Enabled`, `AES256`, TLS-only `Deny` policy | Lambdas hold `s3:GetObject` strictly on `${DatasetVersion}/*` | Retained object versions until explicitly emptied/deleted |
| `ScenarioBus` + `ScenarioRequestedRule` (`1` Bus + `1` Rule) | Custom bus `railfrost-${env}-scenarios`, matches `railfrost.command` / `ScenarioRequested` | `CommandExecutionRole` only `PutEvents` to Bus ARN | Transient event routing |
| `ScenarioProcessingQueue` + Policy + `ScenarioProcessingDLQ` (`2` Queues + `1` Policy) | `VisibilityTimeout: 120s`, `maxReceiveCount: 3`, SSE enabled | EventBridge `sqs:SendMessage` gated by `aws:SourceArn`; Worker consumes SQS | **7 days** (`604800s`) SQS message retention |
| `OperatorUserPool` + `operator` Group + Client (`1` Pool + `1` Group + `1` Client) | `AllowAdminCreateUserOnly: true`, `GenerateSecret: false`, `PreventUserExistenceErrors: ENABLED`, `USER_SRP_AUTH` | JWT verified at HTTP API + Python `_require_operator_jwt` | Operator account records until deleted |
| `RailfrostHttpApi` (`1` HTTP API) | `$default` stage, `10 rps` / `20 burst` throttle, parameterized `AllowedCorsOrigins` | 4 public routes + 2 JWT-protected `/v1/operator/*` routes | HTTP access logs retained **7 days** |
| `CommandFunction` + `CommandExecutionRole` (`1` Lambda + `1` Role) | Python 3.12, `arm64`, 256 MB, `20s` | Scoped DynamoDB, `PutEvents`, `GetObject`, DLQ `GetQueueAttributes`, LogGroup | Execution logs retained **7 days** |
| `WorkerFunction` + `WorkerExecutionRole` (`1` Lambda + `1` Role) | Python 3.12, `arm64`, 256 MB, `20s`, `BatchSize: 5`, `ReportBatchItemFailures` | Scoped SQS queue/DLQ consume, DynamoDB state/idempotency, `GetObject`, LogGroup | Execution logs retained **7 days** |
| CloudWatch LogGroups (`3`) & Alarms (`4`) | API Gateway + Command + Worker LogGroups; Alarms for DLQ visible, DLQ exhausted, Command errors, Worker errors | Scoped log group ARNs | Log retention **7 days** |
| `OperatorAlertTopic` (`0` created by default) | Conditional `IsSnsDispatchEnabled` (`EnableSnsDispatch='false'`) | Omitted unless explicitly enabled later | N/A |
| Amplify Hosting App (`1` external SPA app) | Static SPA build (`frontend/dist`), zero backend runtime SSR | Receives public endpoints & pool IDs only (zero secrets) | Build artifacts until app deleted |

---

## 3. Cost Estimates, Ongoing Charges & Public Endpoint Implications

| Usage Profile (`ap-south-1`, ex-18% GST) | Volume Assumptions | Gross Pre-Free-Tier Cost | Effective Monthly Estimate |
| :--- | :--- | :--- | :--- |
| **Low / Demo (Scenario A)** | 50 scenarios/mo, 500 API reqs, 2 MAUs, 0.05 GB logs | `~$1.83 / mo` | **`~$0.01–$0.20 / mo`** |
| **Hackathon Usage (Scenario B)** | 3,000 scenarios/mo, 20k API reqs, 10 MAUs, 0.3 GB logs | `~$3.46 / mo` | **`~$0.09–$1.03 / mo`** *(up to ~$3.46 if account CW Free Tier consumed)* |
| **Higher Usage (Scenario C)** | 100k scenarios/mo, 600k API reqs, 250 MAUs, 10 GB logs | `~$23.77 / mo` | **`~$10.40–$12.65 / mo`** |

- **Possible Ongoing Charges After Demo:** Even with zero traffic, **4 CloudWatch Alarms (`$0.10`/alarm above 10-alarm free tier)** and **retained Amplify builds/S3 versions (`$0.023–$0.025/GB-mo`)** incur minor monthly fees until torn down cleanly.
- **Public Endpoint Implications:** API Gateway endpoints `POST /v1/scenarios`, `GET /v1/scenarios/{id}`, `GET /v1/corridors/{id}`, and `GET /v1/stations/{id}/zones` are unauthenticated so guests/judges can view Split Live Demo & Passenger Mobile. Abuse is mitigated via HTTP API throttling (`10 rps / 20 burst`), `64 KB` body cap, PII rejection, and synthetic-only `demo-corridor-v1` fixtures. `/v1/operator/*` endpoints fail closed (`401`/`403`) without a Cognito `operator` JWT.

## 4. Deployment Sequence, Rollback & Residual Risks

1. **Sequence:** Follow Steps 1–17 in [AWS_CONSOLE_DEPLOYMENT_GUIDE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/AWS_CONSOLE_DEPLOYMENT_GUIDE.md) (`sam validate --lint` -> `sam build` -> Change Set review -> Execute -> upload 5 `demo-corridor-v1` JSON fixtures to S3 -> create Cognito `operator` user -> configure Amplify static app -> lock `AllowedCorsOrigins`).
2. **Rollback Plan:** Execute [DEPLOYMENT_ROLLBACK.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/DEPLOYMENT_ROLLBACK.md) (redeploy prior Amplify build / revert CloudFormation change set / empty versioned S3 bucket prior to full stack deletion).
3. **Residual Risks & Conditions:**
   - AWS Budget alerts do not impose hard spending caps.
   - Missing S3 fixture upload causes `DATASET_OBJECT_MISSING` failures until the 5 files are uploaded cleanly.
   - Unauthenticated `POST /v1/scenarios` throttling (`10 rps`) protects against high bursts, while sustained bots below threshold could increment DynamoDB/Lambda metering unless monitored.

---

## 5. Founder Sign-Off Decision Gate

- [ ] **APPROVED** — Founder authorizes `sam deploy` & AWS Console execution under parameters above.
- [ ] **REJECTED / HOLD** — Keep local-only until revisions noted below are resolved.

**Reviewer:** ___________________________  **Date (UTC/IST):** ___________________
