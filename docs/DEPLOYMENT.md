# Deployment Guide — RAILFROST (`ap-south-1`)

> [!IMPORTANT]
> **Pre-Deployment Gate:** Deployment has **NOT** occurred (`FINAL_AWS_DEPLOYMENT_APPROVAL.md` pending sign-off). Follow the complete 17-step Windows walkthrough in [`AWS_CONSOLE_DEPLOYMENT_GUIDE.md`](AWS_CONSOLE_DEPLOYMENT_GUIDE.md) when authorized.

## Judge Workspace Deployment Status

The Judge Workspace implementation is locally tested but has not been deployed or verified against AWS. SAM CLI is unavailable in this session, so the latest Judge template has not been validated or built here; the workflow's plan job runs those checks before creating any change set. Do **not** add Judge isolation to `railfrost-demo` by modifying the existing integrated template. Deploy `infrastructure/judge-template.yaml` only as the separate `railfrost-judge-prod` stack.

Use the plan-first GitHub Actions OIDC workflow below for Judge deployment; it does not require local AWS credentials or a Windows terminal. Do not claim production availability until the reviewed change set is executed and live verification is complete.

The Judge CLI (`scripts/request_judge_access.py`) only opens `/judge/workspace` in a browser; it does not issue credentials or access AWS. The route requires the Judge deployment and Amplify SPA fallback to be published first.

### GitHub Actions OIDC deployment (no long-lived AWS keys)

GitHub only permits `workflow_dispatch` when the workflow file is present on the repository's default branch. Merge `.github/workflows/deploy-judge.yml` to `main` through the repository's normal review process before dispatching it with `feature/judge-workspace-final-stages` selected as the run ref. That merge does not execute a deployment.

The workflow is `workflow_dispatch` only and its jobs run only from `feature/judge-workspace-final-stages`. Its default `deploy_backend=false` path validates, builds, packages, creates a CloudFormation change set, and publishes the full resource-change list as a run summary and artifact. It never executes that change set. A deployment dispatch is rejected unless a successful workflow run for the same commit already exists, enforcing an initial plan-only run. To deploy, dispatch a later run with `deploy_backend=true` and the exact reviewed change-set ARN from that prior run. The workflow rejects a change set for another stack, commit, changes to resources whose logical IDs are not prefixed `Judge`, or any resource removal/replacement. A required-reviewers GitHub environment gate named `production` is required separately for backend execution and frontend publication.

Configure these **repository variables** (no AWS keys or Cognito secrets):

| Variable | Value |
|---|---|
| `AWS_JUDGE_DEPLOY_ROLE_ARN` | ARN of the dedicated OIDC role described below |
| `AWS_REGION` | `ap-south-1` |
| `JUDGE_FIXTURES_BUCKET` | Existing private fixture bucket used by `railfrost-demo` |
| `SAM_ARTIFACT_BUCKET` | Existing private S3 bucket for packaged Lambda and frontend ZIP artifacts |
| `AMPLIFY_APP_ID` | Existing app ID `d30gviqwdgrf16` |
| `AMPLIFY_PRODUCTION_BRANCH` | Exact existing Amplify production branch name |

Set up the GitHub `production` environment with at least one required reviewer and restrict its deployment branches to `feature/judge-workspace-final-stages`. Configure the environment **before** dispatching any run with `deploy_backend=true`. The approval jobs do not request AWS OIDC tokens; the actual AWS jobs use branch-scoped OIDC.

#### AWS OIDC provider and role trust

Create the IAM OIDC provider for `https://token.actions.githubusercontent.com` with audience `sts.amazonaws.com` (provider ARN `arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com`). The dedicated deployment role trust policy must be:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {
      "Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"
    },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "repo:NAENSTUDIOS/RAILFROST:ref:refs/heads/feature/judge-workspace-final-stages"
      }
    }
  }]
}
```

Do not use a wildcard subject. The trust admits only this repository and branch. The workflow also has a branch guard, `permissions: id-token: write`, and uses `aws-actions/configure-aws-credentials`; no static AWS access key is stored in GitHub.

#### Deployment-role permissions

Attach a narrowly scoped policy to the OIDC role. Substitute the placeholders with the account, artifact bucket, and Amplify app values. API Gateway API creation and Cognito pool creation require wildcard resources before those service-generated identifiers exist. The IAM role and `PassRole` resources below are exact because the SAM template names those three execution roles:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "JudgeStackChangeSets",
      "Effect": "Allow",
      "Action": [
        "cloudformation:CreateStack",
        "cloudformation:CreateChangeSet",
        "cloudformation:UpdateStack",
        "cloudformation:DescribeChangeSet",
        "cloudformation:DescribeStacks",
        "cloudformation:DescribeStackEvents",
        "cloudformation:ExecuteChangeSet",
        "cloudformation:GetTemplate"
      ],
      "Resource": [
        "arn:aws:cloudformation:ap-south-1:<ACCOUNT_ID>:stack/railfrost-judge-prod/*",
        "arn:aws:cloudformation:ap-south-1:<ACCOUNT_ID>:changeSet/judge-*/*"
      ]
    },
    {
      "Sid": "JudgeDeploymentRoles",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:GetRole",
        "iam:GetRolePolicy",
        "iam:ListRolePolicies",
        "iam:PutRolePolicy",
        "iam:DeleteRolePolicy",
        "iam:DeleteRole",
        "iam:UpdateAssumeRolePolicy",
        "iam:TagRole",
        "iam:UntagRole"
      ],
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-api-role",
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-worker-role",
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-post-confirmation-role"
      ]
    },
    {
      "Sid": "PassOnlyJudgeRuntimeRoles",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": [
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-api-role",
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-worker-role",
        "arn:aws:iam::<ACCOUNT_ID>:role/railfrost-prod-judge-post-confirmation-role"
      ],
      "Condition": {
        "StringEquals": {
          "iam:PassedToService": "lambda.amazonaws.com"
        }
      }
    },
    {
      "Sid": "JudgeLambdaAndLogs",
      "Effect": "Allow",
      "Action": [
        "lambda:CreateFunction",
        "lambda:GetFunction",
        "lambda:GetFunctionConfiguration",
        "lambda:DeleteFunction",
        "lambda:UpdateFunctionCode",
        "lambda:UpdateFunctionConfiguration",
        "lambda:AddPermission",
        "lambda:RemovePermission",
        "lambda:GetPolicy",
        "lambda:CreateEventSourceMapping",
        "lambda:UpdateEventSourceMapping",
        "lambda:GetEventSourceMapping",
        "lambda:DeleteEventSourceMapping",
        "lambda:TagResource",
        "lambda:UntagResource",
        "logs:CreateLogGroup",
        "logs:DeleteLogGroup",
        "logs:PutRetentionPolicy",
        "logs:TagResource"
      ],
      "Resource": [
        "arn:aws:lambda:ap-south-1:<ACCOUNT_ID>:function:railfrost-prod-judge-*",
        "arn:aws:logs:ap-south-1:<ACCOUNT_ID>:log-group:/aws/lambda/railfrost-prod-judge-*",
        "arn:aws:logs:ap-south-1:<ACCOUNT_ID>:log-group:/aws/lambda/railfrost-prod-judge-*:*"
      ]
    },
    {
      "Sid": "JudgeLogGroupDiscovery",
      "Effect": "Allow",
      "Action": "logs:DescribeLogGroups",
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "aws:RequestedRegion": "ap-south-1"
        }
      }
    },
    {
      "Sid": "CreateJudgeCognitoPool",
      "Effect": "Allow",
      "Action": "cognito-idp:CreateUserPool",
      "Resource": "*"
    },
    {
      "Sid": "ManageJudgeCognitoResources",
      "Effect": "Allow",
      "Action": [
        "cognito-idp:DescribeUserPool",
        "cognito-idp:UpdateUserPool",
        "cognito-idp:DeleteUserPool",
        "cognito-idp:CreateUserPoolClient",
        "cognito-idp:DescribeUserPoolClient",
        "cognito-idp:UpdateUserPoolClient",
        "cognito-idp:DeleteUserPoolClient",
        "cognito-idp:CreateGroup",
        "cognito-idp:GetGroup",
        "cognito-idp:UpdateGroup",
        "cognito-idp:DeleteGroup",
        "cognito-idp:TagResource",
        "cognito-idp:UntagResource"
      ],
      "Resource": "arn:aws:cognito-idp:ap-south-1:<ACCOUNT_ID>:userpool/*"
    },
    {
      "Sid": "JudgeApiGatewayV2",
      "Effect": "Allow",
      "Action": [
        "apigateway:GET",
        "apigateway:POST",
        "apigateway:PUT",
        "apigateway:PATCH",
        "apigateway:DELETE"
      ],
      "Resource": "arn:aws:apigateway:ap-south-1::/apis/*"
    },
    {
      "Sid": "CreateJudgeApi",
      "Effect": "Allow",
      "Action": "apigateway:POST",
      "Resource": "arn:aws:apigateway:ap-south-1::/apis"
    },
    {
      "Sid": "JudgeStateTable",
      "Effect": "Allow",
      "Action": [
        "dynamodb:CreateTable",
        "dynamodb:DescribeTable",
        "dynamodb:UpdateTable",
        "dynamodb:DeleteTable",
        "dynamodb:UpdateTimeToLive",
        "dynamodb:TagResource",
        "dynamodb:ListTagsOfResource"
      ],
      "Resource": "arn:aws:dynamodb:ap-south-1:<ACCOUNT_ID>:table/railfrost-prod-judge-state"
    },
    {
      "Sid": "JudgeEventBusAndRule",
      "Effect": "Allow",
      "Action": [
        "events:CreateEventBus",
        "events:DescribeEventBus",
        "events:PutRule",
        "events:DescribeRule",
        "events:PutTargets",
        "events:ListTargetsByRule",
        "events:RemoveTargets",
        "events:DeleteRule",
        "events:DeleteEventBus",
        "events:TagResource"
      ],
      "Resource": [
        "arn:aws:events:ap-south-1:<ACCOUNT_ID>:event-bus/railfrost-prod-judge-events",
        "arn:aws:events:ap-south-1:<ACCOUNT_ID>:rule/railfrost-prod-judge-events/railfrost-prod-judge-scenario-requested"
      ]
    },
    {
      "Sid": "JudgeQueues",
      "Effect": "Allow",
      "Action": [
        "sqs:CreateQueue",
        "sqs:DeleteQueue",
        "sqs:GetQueueAttributes",
        "sqs:SetQueueAttributes",
        "sqs:GetQueueUrl",
        "sqs:TagQueue"
      ],
      "Resource": [
        "arn:aws:sqs:ap-south-1:<ACCOUNT_ID>:railfrost-prod-judge-processing",
        "arn:aws:sqs:ap-south-1:<ACCOUNT_ID>:railfrost-prod-judge-dlq"
      ]
    },
    {
      "Sid": "JudgeArtifactBucket",
      "Effect": "Allow",
      "Action": [
        "s3:GetBucketLocation",
        "s3:ListBucket"
      ],
      "Resource": "arn:aws:s3:::<ARTIFACT_BUCKET>"
    },
    {
      "Sid": "JudgeArtifactObjects",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:AbortMultipartUpload"
      ],
      "Resource": [
        "arn:aws:s3:::<ARTIFACT_BUCKET>/railfrost-judge/*",
        "arn:aws:s3:::<ARTIFACT_BUCKET>/railfrost-judge-frontend/*"
      ]
    },
    {
      "Sid": "ExistingAmplifyApp",
      "Effect": "Allow",
      "Action": [
        "amplify:GetApp",
        "amplify:GetBranch",
        "amplify:UpdateApp",
        "amplify:StartDeployment",
        "amplify:GetJob"
      ],
      "Resource": [
        "arn:aws:amplify:ap-south-1:<ACCOUNT_ID>:apps/<AMPLIFY_APP_ID>",
        "arn:aws:amplify:ap-south-1:<ACCOUNT_ID>:apps/<AMPLIFY_APP_ID>/branches/*"
      ]
    }
  ]
}
```

This is the deployment role policy, not a runtime role. The Judge Lambda roles created by the template separately restrict access to the Judge table, event bus/queues, and exact synthetic fixture prefix. Do not grant deployment-role `iam:CreateAccessKey`, IAM user administration, Cognito admin-user creation, Bedrock/SageMaker, SNS, broad DynamoDB, or access to `railfrost-demo-state`. AWS service authorization can require additional read-only `Describe` actions for CloudFormation resource providers; add only actions reported by a failed change set and scope them to the same Judge resources. Do not broaden to Operator/Passenger resources.

The workflow does not bootstrap the OIDC provider, deployment role, repository variables, or environment protection rules. Those must exist before its first run. It does not report deployment success unless CloudFormation reaches `CREATE_COMPLETE`/`UPDATE_COMPLETE` and Amplify returns a `SUCCEED` job status.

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
