# RAILFROST v3.0 — Windows AWS Console & SAM Deployment Guide (`ap-south-1`)

> [!IMPORTANT]
> **Pre-Deployment Gate:** No live AWS commands have been run by engineering tools. Follow these steps **only after** the Founder signs [FINAL_AWS_DEPLOYMENT_APPROVAL.md](FINAL_AWS_DEPLOYMENT_APPROVAL.md). Never commit account IDs, IAM access keys, or Cognito secrets into Git.

> [!NOTE]
> **Infrastructure Source of Truth:** [infrastructure/template.yaml](../infrastructure/template.yaml) provisions DynamoDB, S3, EventBridge, SQS, shared DLQ + EventBridge DLQ policy, Cognito User Pool/Group/Client, HTTP API Gateway, Lambdas, named IAM roles, Log Groups, 4 Alarms, and `RAILFROST-Operations-Dashboard` via CloudFormation. **Do not manually create duplicate copies of these resources in the AWS Console.**

---

## Step 1 — Verify Your AWS Account & Non-Root Principal
1. Sign in to the AWS Management Console as a least-privilege administrative IAM User / IAM Identity Center role (never use root-user access keys).
2. Confirm you are inside the intended AWS account. Never paste account IDs or credentials into shared files.

## Step 2 — Open AWS Billing and Cost Management
Inspect **Bills** and **Cost Explorer** for any active charges from unrelated stacks before launching RAILFROST.

## Step 3 — Check Free Tier & Credit Balance
1. Check **Free Tier** and **Credits** in Billing and Cost Management.
2. Note: Always-Free tiers (`10` CW custom metrics, `10` alarms, `3` dashboards, `5 GB` logs, `1M` Lambda/SQS reqs) and 12-month Free Tiers are shared **account/organization-wide** across all active AWS services.

## Step 4 — Review or Create AWS Budgets Alerts
Verify an active **Zero-Spend Budget** or **Monthly Cost Budget** (`$5` warning / `$10` threshold). **Important:** AWS Budget alerts send notifications only — they are **not** hard AWS spending caps.

## Step 5 — Confirm Service Availability in `ap-south-1`
Confirm availability in Mumbai (`ap-south-1`): API Gateway HTTP API, AWS Lambda (`arm64`), EventBridge, SQS, DynamoDB On-Demand, S3, Cognito, CloudWatch Logs/Alarms/Dashboards, CloudFormation, and AWS Amplify Hosting.

## Step 6 — Select the Mumbai Region (`ap-south-1`)
Select **Asia Pacific (Mumbai) `ap-south-1`** in both AWS Console and your local PowerShell AWS CLI config.

## Step 7 — Separate Deployment Principal vs. Runtime IAM Permissions
- Confirm your PowerShell deployer (`aws sts get-caller-identity`) holds **deployment** permissions (`cloudformation:*`, SAM managed S3 bucket writes, scoped `iam:CreateRole`/`PassRole` for `railfrost-*`, initial S3 fixture `PutObject`, Cognito admin user creation, and Amplify Hosting setup).
- Runtime Lambda roles (`railfrost-<env>-command-role` and `railfrost-<env>-worker-role`) stay strictly isolated inside `template.yaml` and require **`CAPABILITY_NAMED_IAM`** acknowledgement during deployment.

## Step 8 — Review Parameters & Parameter Caveat
Inspect [dev-ap-south-1.json](../infrastructure/parameters/dev-ap-south-1.json) and [demo-ap-south-1.template.json](../infrastructure/parameters/demo-ap-south-1.template.json):
- Locked template parameters (`7` total): `EnvironmentName`, `EngineBundleVersion=2.0.0`, `DatasetVersion=demo-corridor-v1`, `EnableSnsDispatch=false`, `LogRetentionDays=7`, `EphemeralTtlDays=7`, `AllowedCorsOrigins`.
- **Critical Clarification:** `"DeploymentAuthorized": false` and `"Region": "ap-south-1"` in those JSON files are governance documentation metadata — **NOT enforced CloudFormation/SAM template parameters**. Pass only the `7` SAM parameters via `--parameter-overrides` cleanly.

## Step 9 — Validate & Build Locally (No AWS Charges)
```powershell
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
```

## Step 10 — Stage Initial Backend Deployment with Change-Set Preview (`CAPABILITY_NAMED_IAM`)
Verify that no `samconfig.toml` file exists locally (preventing unintended overrides), then prepare a Change Set **without executing** first (`--resolve-s3` creates/reuses the separate `aws-sam-cli-managed-default` S3 artifact stack in `ap-south-1`). **When updating live `railfrost-demo`, ALWAYS preserve `AllowedCorsOrigins=https://railfrost.amplify.app` (never reset to `http://localhost:5173`):**

```powershell
sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-demo --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --no-execute-changeset --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false EnableSageMakerEndpoint=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=https://railfrost.amplify.app DesignatedOperatorUsername=railfrost-command-operator BedrockModelId=apac.amazon.nova-lite-v1:0
```

## Step 11 — Inspect Exact CloudFormation Change Set Resources
Open **CloudFormation -> Stacks -> `railfrost-demo` -> Change sets** in `ap-south-1` and verify all resources match [AWS_RESOURCE_INVENTORY.md](AWS_RESOURCE_INVENTORY.md), including:
- `ScenarioRequestedRule` (`RetryPolicy` + `DeadLetterConfig` -> `ScenarioProcessingDLQ`)
- `ScenarioProcessingDlqPolicy`
- `OperationsDashboard` (`RAILFROST-Operations-Dashboard`)
- Absence of `OperatorAlertTopic` (`EnableSnsDispatch=false`).

## Step 12 — Verify `CAPABILITY_NAMED_IAM` Changes
Confirm CloudFormation provisions ONLY scoped least-privilege named runtime roles (`railfrost-demo-command-role`, `railfrost-demo-worker-role`, `railfrost-demo-sim-controller-role`, `railfrost-demo-pax-postconf-role`, `railfrost-demo-op-auth-basic-role`, `railfrost-demo-op-verify-auth-role`, plus conditional `railfrost-demo-sagemaker-role` when enabled) with zero `AdministratorAccess`.

## Step 13 — Pre-Execution Cost Verification
Cross-check [COST_ESTIMATE.md](COST_ESTIMATE.md): existing V2 recurring baseline (`~$3.80–$4.35/mo` gross / `~$0.02–$0.25/mo` clean FT), V3 bounded incremental AI/ML (`~$0.003–$0.004` per 6-cycle run, `~$0.039/day` max cap), and combined V2+V3 monthly exposure (`~$5.20–$9.15/mo` gross / `~$0.45–$2.35/mo` clean FT), plus `18%` GST.

## Step 14 — Execute Initial Backend Stack *(Creates Billable Pipeline)*
Click **Execute change set** in CloudFormation Console (or run the exact `sam deploy` command from Step 10 without `--no-execute-changeset`). Record stack Outputs (`PlannedHttpApiEndpoint`, `PlannedFixturesBucketName`, `PlannedUserPoolId`, `PlannedUserPoolClientId`, `PlannedDashboardName`). `RailfrostFixturesBucket` omits `BucketName`, so CloudFormation generates a unique bucket name exported verbatim in `PlannedFixturesBucketName`.

## Step 15 — Upload Required 5 S3 Fixtures (`demo-corridor-v1/`) Using Stack Output
Resolve the actual CloudFormation-generated bucket name from `PlannedFixturesBucketName` before uploading:
```powershell
$Bucket = aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/dataset_metadata.json "s3://$Bucket/demo-corridor-v1/dataset_metadata.json" --profile nasir-admin --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/stations.json         "s3://$Bucket/demo-corridor-v1/stations.json"         --profile nasir-admin --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/services.json         "s3://$Bucket/demo-corridor-v1/services.json"         --profile nasir-admin --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/station_graphs.json   "s3://$Bucket/demo-corridor-v1/station_graphs.json"   --profile nasir-admin --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/baseline_counts.json  "s3://$Bucket/demo-corridor-v1/baseline_counts.json"  --profile nasir-admin --region ap-south-1
```

## Step 16 — Create Provisioned Cognito User(s), Deploy Amplify & Complete Production CORS Procedure
Follow this exact 4-stage production CORS sequence (never leave production restricted to `localhost`-only and never set `*`):
1. **Existing live stack / initial deploy:** Preserve live `AllowedCorsOrigins=https://railfrost.amplify.app` when updating `railfrost-demo` (use `http://localhost:5173` only on an isolated `dev` stack before Amplify setup).
2. **Provision Cognito user(s) + Deploy Amplify Hosting (`ap-south-1`):**
   - In **Cognito -> `railfrost-demo-operators`**, admin-create provisioned user account(s) (`AllowAdminCreateUserOnly: true`) and assign operational staff to group **`operator`**. Note: Scenario submission (`POST /v1/scenarios`) requires an authenticated, provisioned Cognito user (`OperatorJwtAuthorizer`); operator command routes additionally require `"operator"` group membership.
   - In **AWS Amplify Hosting (`ap-south-1`)**, connect `frontend/` (`npm ci && npm run build`, output `dist`) with public Stack Outputs (`VITE_RAILFROST_API_BASE_URL`, `VITE_RAILFROST_AWS_REGION=ap-south-1`, `VITE_RAILFROST_COGNITO_USER_POOL_ID`, `VITE_RAILFROST_COGNITO_CLIENT_ID`).
   - Record the assigned HTTPS Amplify origin: `https://<branch>.<app-id>.amplifyapp.com`.
3. **Update CloudFormation CORS parameter to exact Amplify origin:**
   ```powershell
   sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-demo --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=https://<branch>.<app-id>.amplifyapp.com
   ```
   *(Note for PowerShell: if passing multiple comma-separated CORS origins, wrap full pairs in single outer quotes `'ParameterKey=AllowedCorsOrigins,ParameterValue="https://<app>.amplifyapp.com,https://<custom-domain>"'` so PowerShell does not split commas.)*
4. **Final Browser-to-API & CloudWatch Verification:**
   - Open `https://<branch>.<app-id>.amplifyapp.com`, confirm anonymous `POST /v1/scenarios` fails with HTTP `401` (UI prompts for Cognito sign-in), verify public `GET /v1/corridors/DEMO-FOG-CORRIDOR-1`, `GET /v1/stations/DEMO-STN-03/zones`, and `GET /v1/scenarios/{scenarioId}` return `200` without authentication, sign in with the provisioned Cognito user (`ALLOW_USER_SRP_AUTH`) to submit one synthetic scenario (`202` -> `COMPLETE`), confirm browser preflight returns `Access-Control-Allow-Origin: https://<branch>.<app-id>.amplifyapp.com` (and zero `Access-Control-Allow-Origin: *`), verify `GET /v1/operator/overview` returns `401` unauthenticated / `403` for non-operator users / `200` with `operator` JWT, confirm API Gateway access logs contain `requestId`/`routeKey`/`status`/`latencyMs` with **zero client IPs**, and verify live graphs populate inside **CloudWatch -> Dashboards -> `RAILFROST-Operations-Dashboard`**.

## Step 17 — Roll Back or Tear Down Safely
Follow [DEPLOYMENT_ROLLBACK.md](DEPLOYMENT_ROLLBACK.md) immediately if an update fails or once hackathon judging ends (emptying all versioned objects from S3 before deleting the CloudFormation stack).
