# Teardown & Zero-Billing Cleanup Guide — RAILFROST (`ap-south-1`)

> [!CAUTION]
> Leaving an idle deployed stack online retains monthly metering for `RAILFROST-Operations-Dashboard` (`$3.00/mo` if `>3` dashboards exist in your account), `4` CloudWatch Alarms (`$0.40/mo` if `>10` alarms exist), S3 object storage (`$0.025/GB-mo`), and Amplify Hosting artifacts (`$0.023/GB-mo`). Follow this sequence after judging concludes. See also [`DEPLOYMENT_ROLLBACK.md`](DEPLOYMENT_ROLLBACK.md).

---

## Safe Complete Teardown Order (`ap-south-1`)

1. **Delete AWS Amplify Hosting App:**
   - Open **AWS Amplify Console -> `ap-south-1`** and delete the RAILFROST frontend application so no webhook builds or CDN data egress remain active.
2. **Empty Versioned S3 Fixtures Bucket (Required Before Stack Delete):**
   - CloudFormation fails (`BucketNotEmpty`) if objects or previous object versions remain inside `RailfrostFixturesBucket` (`VersioningConfiguration: Enabled`).
   - Resolve the actual CloudFormation-generated bucket name from stack output `PlannedFixturesBucketName` (`aws cloudformation describe-stacks --stack-name railfrost-demo --query "Stacks[0].Outputs[?OutputKey=='PlannedFixturesBucketName'].OutputValue" --output text --profile nasir-admin --region ap-south-1`, or **CloudFormation Console -> `railfrost-demo` -> Outputs**), open that bucket in **S3 Console**, and select **Empty** (toggle **Show versions** -> delete all object versions & delete markers across `demo-corridor-v1/`).
3. **Delete the CloudFormation / SAM Stack:**
   - Run `sam delete --stack-name railfrost-demo --region ap-south-1 --profile nasir-admin` (or open **CloudFormation Console -> `railfrost-demo` -> Delete**).
   - Removes cleanly: `RailfrostTable`, `RailfrostFixturesBucket` + Policy, `ScenarioBus`, `ScenarioRequestedRule`, `ScenarioProcessingQueue` + Policy, `ScenarioProcessingDLQ` + Policy, `OperatorUserPool` + Group + Client, `RailfrostHttpApi`, both Lambdas + named IAM roles, all 3 LogGroups, all 4 Alarms, and `RAILFROST-Operations-Dashboard`.
4. **Clean Up `--resolve-s3` SAM Artifact Bucket (`aws-sam-cli-managed-default`):**
   - `sam delete` removes `railfrost-demo` objects, **while the managed stack `aws-sam-cli-managed-default` and its versioned S3 bucket (`aws-sam-cli-managed-default-samclisourcebucket-*`) persist independently across stacks**.
   - Identify it via **CloudFormation -> `aws-sam-cli-managed-default` -> Outputs (`SourceBucket`)**. If no other SAM apps in `ap-south-1` depend on it, toggle **Show versions**, empty all object versions + delete markers inside that bucket, and delete stack `aws-sam-cli-managed-default`.
5. **Confirm Zero Residual Resources in Console (`ap-south-1`):**
   - Verify CloudFormation shows `DELETE_COMPLETE`, CloudWatch shows zero `RAILFROST` dashboards/alarms/log groups (`/aws/*/railfrost-*`), and Billing -> Cost Explorer confirms zero ongoing resource accrual.
