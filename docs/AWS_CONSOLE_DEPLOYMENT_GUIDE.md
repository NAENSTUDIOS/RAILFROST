# RAILFROST v2.0 — Windows AWS Console & SAM Deployment Guide (`ap-south-1`)

> [!IMPORTANT]
> **Pre-Deployment Gate:** No live AWS commands have been run by engineering tools. Follow these 17 Windows PowerShell & AWS Console steps **only after** the Founder signs [FINAL_AWS_DEPLOYMENT_APPROVAL.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md). Never commit account IDs, IAM access keys, or Cognito secrets into Git.

> [!NOTE]
> **Infrastructure Source of Truth:** [infrastructure/template.yaml](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/template.yaml) provisions DynamoDB, S3, EventBridge, SQS, DLQ, Cognito User Pool/Group/Client, HTTP API Gateway, Lambdas, IAM roles, Log Groups, and Alarms via CloudFormation. **Do not manually create duplicate copies of these backend resources in the AWS Console.**

---

## Step 1 — Verify Your AWS Account & Non-Root Principal
1. Sign in to the AWS Management Console as a least-privilege administrative IAM User / IAM Identity Center role (avoid everyday root-user usage).
2. Click your account badge in the top-right navigation bar to confirm you are inside the intended personal or hackathon AWS account. Do not paste account IDs or credentials into shared files.

## Step 2 — Open AWS Billing and Cost Management
1. In the Console search bar, open **Billing and Cost Management**.
2. Inspect the **Bills** and **Cost Explorer** pages for any active charges from unrelated projects before launching RAILFROST.

## Step 3 — Review Current Spending & Free Tier Consumption
1. Check **Free Tier** under Billing and Cost Management.
2. Confirm whether the account is within its first 12 months (HTTP API, S3, Amplify 12-month allowances) or running solely on Always-Free quotas (Lambda, SQS, CloudWatch base tier, Cognito 10k MAU).
3. Remember: Always-Free tiers are shared across your entire AWS account/organization.

## Step 4 — Review or Create AWS Budgets Alerts
1. Open **Budgets** in Billing and Cost Management.
2. Verify an active **Zero-Spend Budget** or **Monthly Cost Budget** (e.g., `$5 USD` warning alert + `$10 USD` threshold) notifying your Founder email.
3. **Important Limitation:** AWS Budget alerts send notifications only — they do **not** act as a hard AWS spending cap or shut off traffic automatically.

## Step 5 — Confirm Service Availability in `ap-south-1`
Verify that your account permits these services in Mumbai (`ap-south-1`): API Gateway HTTP APIs, AWS Lambda (`arm64` Graviton2), EventBridge, SQS, DynamoDB On-Demand, S3, Cognito, CloudWatch Logs/Alarms, AWS CloudFormation, and AWS Amplify Hosting.

## Step 6 — Select the Mumbai Region (`ap-south-1`)
In the top-right Region selector of the AWS Console, select **Asia Pacific (Mumbai) `ap-south-1`**. Ensure your local PowerShell AWS CLI profile (`aws configure`) also targets `ap-south-1` so Console views and CloudFormation stacks align.

## Step 7 — Inspect Your Local SAM / IAM Deployment Permissions
Confirm your authenticated PowerShell session (`aws sts get-caller-identity`) holds CloudFormation, SAM managed S3 deployment artifact upload, API Gateway, Lambda, EventBridge, SQS, DynamoDB, S3, Cognito, CloudWatch, and scoped `iam:CreateRole`/`iam:PassRole` permissions for stack creation.

## Step 8 — Prepare Your Deployment Parameter File Locally
1. Inspect [infrastructure/parameters/dev-ap-south-1.json](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/parameters/dev-ap-south-1.json) and [infrastructure/parameters/demo-ap-south-1.template.json](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/infrastructure/parameters/demo-ap-south-1.template.json).
2. Confirm these exact locked values:
   - `EnvironmentName`: `dev` or `demo`
   - `EngineBundleVersion`: `2.0.0`
   - `DatasetVersion`: `demo-corridor-v1`
   - `EnableSnsDispatch`: `false` (SNS remains disabled)
   - `LogRetentionDays`: `7`
   - `EphemeralTtlDays`: `7`
   - `AllowedCorsOrigins`: initially `http://localhost:5173`, then updated to include `https://<your-amplify-domain>.amplifyapp.com` once Amplify provides your app URL.
3. Keep any private local overrides (or `samconfig.toml`) ignored via [.gitignore](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/.gitignore).

## Step 9 — Validate & Build the SAM Application Locally (No AWS Charges)
Open PowerShell at the repository root `C:\Users\nasir\OneDrive\Desktop\RAILFROST` and run:

```powershell
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
```

Confirm `.aws-sam\build\` compiles `CommandFunction` and `WorkerFunction` cleanly with [backend/src/requirements.txt](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/requirements.txt).

## Step 10 — Generate & Review the CloudFormation Change Set *(Creates Billable Pipeline When Executed)*
Run the guided SAM deployment **with `--no-execute-changeset` first** (in PowerShell) so AWS prepares the exact Change Set for your Console review before creating resources:

```powershell
# WARNING: Uploading the SAM deployment package creates S3 artifact objects in your SAM bucket.
# Executing the resulting Change Set creates the live RAILFROST AWS stack in ap-south-1.
sam deploy --guided --no-execute-changeset --region ap-south-1 --template-file .aws-sam/build/template.yaml
```

Alternatively, once configured in your local untracked `samconfig.toml`:
```powershell
sam deploy --no-execute-changeset --region ap-south-1 --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=http://localhost:5173
```

## Step 11 — Inspect Exact Resources in AWS CloudFormation Console
1. Open **CloudFormation -> Stacks -> `<your-stack-name>` -> Change sets** in `ap-south-1`.
2. Verify all planned additions match [AWS_RESOURCE_INVENTORY.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/AWS_RESOURCE_INVENTORY.md): `RailfrostTable`, `RailfrostFixturesBucket` + Policy, `ScenarioBus`, `ScenarioRequestedRule`, `ScenarioProcessingQueue` + Policy, `ScenarioProcessingDLQ`, `OperatorUserPool` + Group + Client, `RailfrostHttpApi`, `CommandExecutionRole`, `WorkerExecutionRole`, `CommandFunction`, `WorkerFunction`, 3 Log Groups, and 4 CloudWatch Alarms.
3. Confirm `OperatorAlertTopic` (`AWS::SNS::Topic`) is **absent** while `EnableSnsDispatch=false`.

## Step 12 — Inspect IAM Role Changes in the Change Set
1. Verify `CAPABILITY_NAMED_IAM` acknowledgement matches only `railfrost-<env>-command-role` and `railfrost-<env>-worker-role`.
2. Confirm no unexpected `AdministratorAccess`, wildcard data-plane ARNs, or SNS permissions appear.

## Step 13 — Final Pre-Execution Cost Sanity Check
Cross-check expected monthly run rates in [COST_ESTIMATE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/COST_ESTIMATE.md): Scenario A (`~$0.01–$0.20/mo`), Scenario B (`~$0.09–$1.03/mo`), Scenario C (`~$10.40–$12.65/mo` + 18% GST). Confirm zero NAT Gateways, EC2, RDS, or Provisioned DynamoDB items exist in the Change Set.

## Step 14 — Execute the Approved Deployment
Click **Execute change set** in the CloudFormation Console (or run `sam deploy` without `--no-execute-changeset` in PowerShell). **This step provisions live AWS resources.**

## Step 15 — Monitor Stack Progress & Upload S3 Corridor Fixtures
1. Watch the CloudFormation **Events** tab until stack status reaches `CREATE_COMPLETE`.
2. Open the **Outputs** tab and record: `PlannedHttpApiEndpoint`, `PlannedFixturesBucketName`, `PlannedUserPoolId`, `PlannedUserPoolClientId`, `PlannedTableName`, `PlannedQueueUrl`, and `PlannedDlqUrl`.
3. **Required S3 Fixture Upload (`demo-corridor-v1`):** Worker and Command Lambdas fail closed unless all 5 JSON files exist in S3 under `demo-corridor-v1/`. Upload them from [datasets/demo-corridor-v1](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/datasets/demo-corridor-v1) using the S3 Console (`Upload` into folder `demo-corridor-v1/`) or PowerShell:

```powershell
$Bucket = "<PlannedFixturesBucketName_from_Stack_Outputs>"
aws s3 cp datasets/demo-corridor-v1/dataset_metadata.json "s3://$Bucket/demo-corridor-v1/dataset_metadata.json" --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/stations.json         "s3://$Bucket/demo-corridor-v1/stations.json"         --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/services.json         "s3://$Bucket/demo-corridor-v1/services.json"         --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/station_graphs.json   "s3://$Bucket/demo-corridor-v1/station_graphs.json"   --region ap-south-1
aws s3 cp datasets/demo-corridor-v1/baseline_counts.json  "s3://$Bucket/demo-corridor-v1/baseline_counts.json"  --region ap-south-1
```

Confirm all 5 files match `s3_fixtures.py` `REQUIRED_DATASET_FILES` (`dataset_version: "demo-corridor-v1"`).

## Step 16 — Create Operator User, Connect Amplify Hosting & Verify All Services
1. **Cognito Operator Account (Console):** Open **Cognito -> User Pools -> `railfrost-<env>-operators`** -> **Users -> Create user** (remember self-signup is disabled). Add the user to the **`operator`** group.
2. **Backend Smoke Verification:** Call `GET <PlannedHttpApiEndpoint>/v1/corridors/DEMO-FOG-CORRIDOR-1` and `POST <PlannedHttpApiEndpoint>/v1/scenarios`; confirm HTTP `202`, EventBridge delivery, Worker completion in `/aws/lambda/railfrost-<env>-worker`, and DynamoDB `SCENARIO#*` + `ENGINE#*` + `RESULT#SUMMARY` items. Confirm `GET /v1/operator/overview` without a JWT returns HTTP `401` and with a non-operator user returns `403`.
3. **Amplify Hosting (Static Frontend):** Connect the frontend (`frontend/`) in **AWS Amplify Console (`ap-south-1`)** using build root `frontend`, `npm ci && npm run build`, artifact directory `dist`, and set public environment variables (zero secrets):
   - `VITE_RAILFROST_API_BASE_URL=<PlannedHttpApiEndpoint>`
   - `VITE_RAILFROST_AWS_REGION=ap-south-1`
   - `VITE_RAILFROST_COGNITO_USER_POOL_ID=<PlannedUserPoolId>`
   - `VITE_RAILFROST_COGNITO_CLIENT_ID=<PlannedUserPoolClientId>`
4. **Update CORS Origin:** Once Amplify assigns `https://<branch>.<id>.amplifyapp.com`, update `AllowedCorsOrigins` via `sam deploy` to include that exact HTTPS origin (removing wildcard behavior).

## Step 17 — Roll Back or Tear Down Safely
Follow [DEPLOYMENT_ROLLBACK.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/DEPLOYMENT_ROLLBACK.md) immediately if an update fails or once the hackathon concludes (emptying S3 object versions first before deleting the CloudFormation stack).
