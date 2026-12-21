# Deployment Guide — RAILFROST (`ap-south-1`)

> [!IMPORTANT]
> **Pre-Deployment Gate:** Deployment has **NOT** occurred (`FINAL_AWS_DEPLOYMENT_APPROVAL.md` pending sign-off). Follow the complete 17-step Windows walkthrough in [`AWS_CONSOLE_DEPLOYMENT_GUIDE.md`](AWS_CONSOLE_DEPLOYMENT_GUIDE.md) when authorized.

## Judge Workspace Deployment Status

The Judge Workspace implementation is locally tested but has not been deployed or verified against AWS. Do **not** add Judge isolation to `railfrost-demo` by modifying the existing integrated template. Deploy `infrastructure/judge-template.yaml` only as the separate `railfrost-judge-prod` stack.

```powershell
sam validate --lint --template-file infrastructure/judge-template.yaml
sam build --template-file infrastructure/judge-template.yaml
sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-judge-prod --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --no-execute-changeset --parameter-overrides ExistingFixturesBucketName=<existing-private-fixtures-bucket> AllowedCorsOrigin=https://production.d30gviqwdgrf16.amplifyapp.com
```

Inspect and deploy the change set only after confirming it creates only dedicated Judge resources and cannot replace or remove existing Passenger or Operator resources. Do not claim production availability until deployment and live end-to-end verification are complete.

The Judge CLI (`scripts/request_judge_access.py`) only opens `/judge/workspace` in a browser; it does not issue credentials or access AWS. The route requires the Judge deployment and Amplify SPA fallback to be published first.

---

## Summary Deployment Workflow

1. **Pre-Flight Local Build (Zero AWS Cost):**
   Verify no `samconfig.toml` exists in root/`infrastructure/` to avoid unexpected overrides, then run:
   ```powershell
   sam validate --lint --template-file infrastructure/template.yaml
   sam build --template-file infrastructure/template.yaml
   ```
2. **Stage 1 — CloudFormation Change-Set Preview & Initial Stack (`--profile nasir-admin` + `CAPABILITY_NAMED_IAM` Required):**
   - `infrastructure/template.yaml` creates named IAM roles (`railfrost-${EnvironmentName}-command-role`, `railfrost-${EnvironmentName}-worker-role`), so **`--capabilities CAPABILITY_NAMED_IAM` is mandatory**.
   - Always pass **`--profile nasir-admin`** explicitly so deployment never falls back to a default AWS CLI profile.
   - Governance flags (`DeploymentAuthorized: false`, `Region`) inside parameter JSON files are documentation metadata only — pass strictly the `7` SAM template parameters:
   ```powershell
   sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-demo --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --no-execute-changeset --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=http://localhost:5173
   ```
   Review Change Set additions in CloudFormation Console (`ScenarioRequestedRule` DLQ, `OperationsDashboard`, absence of `OperatorAlertTopic`) before executing (remove `--no-execute-changeset` when ready).
   - **SAM Artifact Bucket (`--resolve-s3`):** Uses or creates CloudFormation stack `aws-sam-cli-managed-default` and managed versioned S3 bucket `aws-sam-cli-managed-default-samclisourcebucket-*`, which persists independently of `railfrost-demo` until cleaned up manually per [`TEARDOWN.md`](TEARDOWN.md).
3. **Upload Required 5 S3 Fixtures (`demo-corridor-v1/`) Using Stack Output:**
   `RailfrostFixturesBucket` omits `BucketName` so CloudFormation generates a unique physical bucket name exposed in stack output `PlannedFixturesBucketName`. Worker and Command Lambdas fail closed unless all 5 JSON files exist under `demo-corridor-v1/`:
   ```powershell
   $Bucket = aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1
   aws s3 cp datasets/demo-corridor-v1/ "s3://$Bucket/demo-corridor-v1/" --recursive --exclude "*" --include "*.json" --profile nasir-admin --region ap-south-1
   ```
4. **Provision Admin Cognito User(s) & Deploy Amplify Frontend:**
   - Admin-create provisioned Cognito user(s) in `railfrost-demo-operators` (`AllowAdminCreateUserOnly: true`) and assign operational staff to group **`operator`**. Scenario submission (`POST /v1/scenarios`) requires an authenticated, provisioned Cognito user; operator actions (`/v1/operator/*`) additionally require `operator` group membership.
   - Connect `frontend/` in **AWS Amplify Hosting (`ap-south-1`)** using build artifact `dist/` and public outputs (`VITE_RAILFROST_API_BASE_URL`, `VITE_RAILFROST_AWS_REGION=ap-south-1`, `VITE_RAILFROST_COGNITO_USER_POOL_ID`, `VITE_RAILFROST_COGNITO_CLIENT_ID`).
5. **Stage 2 — Production CORS Cutover (Mandatory Non-Localhost Lock):**
   ```powershell
   sam deploy --template-file .aws-sam/build/template.yaml --region ap-south-1 --profile nasir-admin --stack-name railfrost-demo --resolve-s3 --capabilities CAPABILITY_NAMED_IAM --parameter-overrides EnvironmentName=demo EngineBundleVersion=2.0.0 DatasetVersion=demo-corridor-v1 EnableSnsDispatch=false LogRetentionDays=7 EphemeralTtlDays=7 AllowedCorsOrigins=https://<branch>.<app-id>.amplifyapp.com
   ```
   *(If passing multiple comma-separated `CommaDelimitedList` origins in PowerShell, quote with single outer quotes: `'ParameterKey=AllowedCorsOrigins,ParameterValue="https://...,http://..."'` using full `ParameterKey`/`ParameterValue` pairs for all 7 parameters.)*
6. **Verify Live Operations:** Confirm anonymous `POST /v1/scenarios` rejects (`401`), public `GET /v1/corridors/*` / `GET /v1/stations/*/zones` / `GET /v1/scenarios/*` return `200`, authenticated `POST /v1/scenarios` returns `202` -> `COMPLETE`, operator login (`200` with `operator` vs `401`/`403` without) succeeds, CORS preflight headers match, IP-free API logs appear, and `RAILFROST-Operations-Dashboard` populates.

Full governance checklist: [`FINAL_AWS_DEPLOYMENT_APPROVAL.md`](FINAL_AWS_DEPLOYMENT_APPROVAL.md).
