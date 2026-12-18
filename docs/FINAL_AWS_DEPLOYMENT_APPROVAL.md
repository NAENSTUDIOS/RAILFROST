# RAILFROST v3.0 — Final AWS Deployment Approval Sheet

> [!CAUTION]
> **Authorization Status:** **V2 `railfrost-demo` Live Preserved | V3 Upgrade `PENDING FOUNDER APPROVAL`** (`DeploymentAuthorized: false`). Note that `DeploymentAuthorized` inside JSON parameter files is **governance documentation only — not an enforced SAM template parameter**. No v3 CloudFormation update, Cognito pool addition, SageMaker endpoint creation, or Git commit/push has been executed.

---

## 1. Existing Live Baseline Preservation & Resource Diff (`railfrost-demo` in `ap-south-1`)

Read-only baseline inspection (`aws-baseline/stack.json` & `resources.json`) confirms **`34` live `CREATE_COMPLETE`/`UPDATE_COMPLETE` resources**:
- **Preserved In-Place (Zero Replacement Risk):** `RailfrostTable` (`railfrost-demo-state` + live `scn_432dc7cd7c664b26` data), `RailfrostFixturesBucket` (`railfrost-demo-railfrostfixturesbucket-mrfjsyzt6xuz`), `ScenarioBus`, `ScenarioProcessingDLQ`, `ScenarioRequestedRule`, `RailfrostHttpApi` (`zz4srbb37j`), **`OperatorUserPool` (`ap-south-1_7UjRG9BL3` + existing operator identity/group)**, `OperatorUserPoolClient` (`4s2miumif68tqmfjtvnff9m2mp`), existing LogGroups/Alarms/Dashboard, and Amplify domain `https://railfrost.amplify.app`.
- **Cognito Identity Decision:** Reuse existing `OperatorUserPool` (`ap-south-1_7UjRG9BL3`) **in-place** by attaching `CUSTOM_AUTH` `LambdaConfig` (`DefineAuthChallenge`, `CreateAuthChallenge`, `VerifyAuthChallengeResponse`) + `OperatorCommandClient` (does **NOT** replace `OperatorUserPool` or delete the existing V2 operator user), alongside adding an isolated `PassengerUserPool` (`AllowAdminCreateUserOnly: false`) + `PassengerJwtAuthorizer`.
- **Modified Live Resources:** `CommandFunction`, `WorkerFunction` (`RAILFROST_SQS_MAX_RECEIVE_COUNT=5`), `ScenarioProcessingQueue` (`maxReceiveCount=5`), `ScenarioProcessingQueuePolicy`/`DlqPolicy` (`+aws:SourceAccount`), `RailfrostHttpApi` (`+PassengerJwtAuthorizer`), `OperatorUserPool` (`+LambdaConfig`), and `OperationsDashboard` (`+v3 simulation & quota widgets`).
- **New v3 Resources (`EnableSageMakerEndpoint=false` default):** `SimulationCycleQueue` (`VisibilityTimeout=540s` = `6×90s`, `maxReceiveCount=5`), `SimulationControllerFunction` + Role + LogGroup, `PassengerUserPool` + Group + Client + `PassengerPostConfirmationFunction`/`Role`/`GroupPolicy`/`Permission`, `OperatorCommandClient`, `OperatorDefine/Create/VerifyAuthFunction` + 2 Roles + 3 LogGroups + 3 Permissions, and *(only when toggled `true` after S3 upload)* `DelayForecastModel`/`EndpointConfig`/`Endpoint` + Role/LogGroup.

---

## 2. Exact Corrected AWS Security, Timeout & FinOps Summary (`ap-south-1`)

| Layer | Verified Setting in `infrastructure/template.yaml` & Backend | Status |
| :--- | :--- | :--- |
| **Worker & Simulation SQS Timing** | `WorkerFunction` Timeout=`20s`, Batch=`5`, Window=`0s` -> `ScenarioProcessingQueue` `VisibilityTimeout=120s` (`6×20s`). `SimulationControllerFunction` Timeout=`90s`, Batch=`1`, Window=`0s` -> `SimulationCycleQueue` **`VisibilityTimeout=540s` (`6×90s`)**. Both queues set **`maxReceiveCount: 5`**. | FIXED & VERIFIED |
| **IAM Scope & Conditions** | `PassengerPostConfirmationGroupPolicy` extracted to standalone `AWS::IAM::Policy` on exact `!GetAtt PassengerUserPool.Arn` (zero `userpool/${AWS::Region}_*` wildcard); `OperatorVerifyAuthRole` enforces `LeadingKeys: ["OP_AUTH#*"]` matching `dynamo_keys.py` (`OP_AUTH#CODE#CURRENT`); `SimulationControllerRole` Bedrock `InvokeModel` scoped strictly to exact `6` APAC destination model ARNs + profile ARN; `aws:SourceArn` + `aws:SourceAccount` on queue policies; `WorkerExecutionRole` retains `ScenarioProcessingDLQ` strictly for implemented `ScenarioDlqTrigger`. | FIXED & VERIFIED |
| **Atomic Cumulative AI Caps** | DynamoDB `QUOTA#DAILY#<YYYY-MM-DD>` & `QUOTA#MONTHLY#<YYYY-MM>` enforce `10` runs/day, `60` cycles/day, `60` AI calls/day, `300` cycles/mo, `300` AI calls/mo atomically BEFORE SageMaker/Bedrock calls; exceeding cap stops safely (`ABORTED`, `SIM#ACTIVE_LOCK` released, `0` AI calls). | IMPLEMENTED & VERIFIED |
| **Production CORS** | Parameter `AllowedCorsOrigins` in staged `deploy` commands & [demo-ap-south-1.template.json](../infrastructure/parameters/demo-ap-south-1.template.json) explicitly preserves `https://railfrost.amplify.app` (never overwriting live production with `http://localhost:5173` or `*`). | FIXED & VERIFIED |
| **FinOps Exposure (ex-18% GST)** | `apac.amazon.nova-lite-v1:0` (`$0.071/1M` in, `$0.284/1M` out in Mumbai) + SageMaker `2048 MB` (`$0.00004/s`; `2`-mo conditional FT) + `~125–130` DynamoDB TransactWRUs/cycle = `~$0.003–$0.004` per 6-cycle run, `~$0.039/day` cap; combined V2+V3 monthly max **`~$5.20–$9.15/mo` gross / `~$0.45–$2.35/mo` clean FT**. Full breakdown in [COST_ESTIMATE.md](COST_ESTIMATE.md). | VERIFIED |

---

## 3. Recommended Ordered Deployment Sequence (Preserving Live Stack)

1. **Preflight Local Validation (`$0.00`):** Run `unittest`, `validate_phase1.py`, Vitest/Vite build, `sam validate --lint`, and `sam build`.
2. **Stage 1 — Update CloudFormation Stack Without Enabling SageMaker (`--no-execute-changeset` preview first):**
   ```powershell
   sam build --template-file infrastructure/template.yaml
   sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-demo --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --no-execute-changeset --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false EnableSageMakerEndpoint=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=https://railfrost.amplify.app DesignatedOperatorUsername=railfrost-command-operator BedrockModelId=apac.amazon.nova-lite-v1:0
   ```
   Verify in AWS Console Change Set that `RailfrostTable`, `RailfrostFixturesBucket`, and `OperatorUserPool` (`ap-south-1_7UjRG9BL3`) show **Modify (`Replacement: False`)** — abort immediately if any stateful resource shows `Replacement: True`.
3. **Upload `demo-corridor-v2` Fixtures + Trained ML Tarball to `$PlannedFixturesBucket`:**
   Upload `datasets/demo-corridor-v2/*` into `s3://<PlannedFixturesBucketName>/demo-corridor-v2/` and `.aws-sam/ml-artifacts/rf-delay-gbdt-v3.0.1/model.tar.gz` into `s3://<PlannedFixturesBucketName>/ml/rf-delay-gbdt-v3.0.1/model.tar.gz` **before** enabling SageMaker (never overwrite archived `ml/rf-delay-gbdt-v3.0.0/model.tar.gz`).
4. **Stage 2 — Conditional SageMaker Serverless Activation (Optional):**
   Confirm `DelayForecastModel` sets `SAGEMAKER_PROGRAM=inference.py`, `SAGEMAKER_SUBMIT_DIRECTORY=/opt/ml/model/code`, `SAGEMAKER_CONTAINER_LOG_LEVEL=20`, and `SAGEMAKER_REGION=!Ref AWS::Region`, and `DelayForecastEndpointLogGroup` uses `DeletionPolicy: Retain` + `UpdateReplacePolicy: Retain` (so CloudWatch logs persist across rollback; verify `/aws/sagemaker/Endpoints/railfrost-demo-delay-forecast` does not already exist before CloudFormation `CREATE`). Re-run with `EnableSageMakerEndpoint=true` once `ml/rf-delay-gbdt-v3.0.1/model.tar.gz` is verified in S3.
5. **Operator Access Code Issuance & Amplify Env Cutover:**
   Verify existing `railfrost-command-operator` remains intact in `OperatorUserPool`, mint temporary 128-bit OTPs via `scripts/issue_operator_access_code.py --table-name railfrost-demo-state --operator-username railfrost-command-operator` (`--revoke` for immediate invalidation), configure Amplify env vars (`PlannedOperatorCommandClientId`, `PlannedPassengerUserPoolId`, `PlannedPassengerUserPoolClientId`, preserving `https://railfrost.amplify.app`), and execute live AWS verification (`POST /v1/scenarios` auth, 1 bounded simulation cycle, Passenger signup isolation).
6. **Rollback Plan:** Follow [DEPLOYMENT_ROLLBACK.md](DEPLOYMENT_ROLLBACK.md) (`UPDATE_ROLLBACK_COMPLETE` automatic on failed update without losing DynamoDB `RailfrostTable` or V2 operator pool; redeploy good commit if code regresses; empty versioned S3 objects before any full teardown).

---

## 4. Founder Sign-Off Gate

- [ ] **APPROVED FOR CHANGE-SET PREVIEW & STAGED `railfrost-demo` UPDATE**
- [ ] **HOLD / REVISE**

**Reviewer:** ___________________________  **Date (UTC/IST):** ___________________
