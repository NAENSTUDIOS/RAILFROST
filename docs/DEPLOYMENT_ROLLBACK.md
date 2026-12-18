# RAILFROST v2.0 — Deployment & Post-Demo Rollback Plan

> [!CAUTION]
> **CloudFormation Cleanup Note:** CloudFormation cannot delete a non-empty or versioned S3 bucket (`RailfrostFixturesBucket`). Any clean teardown must empty all S3 object versions before deleting the CloudFormation stack.

## 1. Frontend Rollback (AWS Amplify Hosting)

1. Open **AWS Amplify Console** in `ap-south-1` and select the RAILFROST frontend application.
2. Select the active branch (`main`), inspect deployment history, and choose the previously verified build artifact -> **Redeploy this version** (atomic CloudFront/CDN cutover; backend data remains untouched).
3. If public traffic must be halted immediately without tearing down AWS resources, delete or pause public access on the Amplify custom domain/app hosting branch.

## 2. Backend Stack Rollback (AWS SAM / CloudFormation)

- **Case A — Initial Deployment Fails (`ROLLBACK_COMPLETE`):**
  1. CloudFormation automatically rolls back partial resources. Inspect the **Events** tab in CloudFormation Console for the first `CREATE_FAILED` reason.
  2. Delete the failed stack cleanly via CloudFormation Console (or `sam delete`) before re-attempting deployment.
- **Case B — Incremental Update Fails (`UPDATE_ROLLBACK_COMPLETE`):**
  1. CloudFormation automatically restores prior Lambda code, API routes, queues, and IAM roles. DynamoDB `RailfrostTable` data and S3 `RailfrostFixturesBucket` versions remain intact.
- **Case C — Bad Code Succeeded Deployment (Manual Revert):**
  1. Check out the previous clean Git commit locally (`git checkout <good-sha>`), re-run `sam build`, and run `sam deploy` against the existing stack to restore prior Lambda bundles and template definitions without losing DynamoDB state or changing API URLs.

## 3. Complete Post-Demo Teardown (To Eliminate All Ongoing Charges)

Follow this exact sequence in `ap-south-1` when the hackathon or demo concludes:

1. **Delete Amplify App:** Remove the Amplify Hosting application first so no stray builds or static CDN egress remain.
2. **Empty Versioned S3 Fixtures Bucket:** Resolve the CloudFormation-generated bucket name from stack output `PlannedFixturesBucketName` (`CloudFormation -> railfrost-demo -> Outputs`), open that bucket in the S3 Console, toggle **Show versions**, select all objects + delete markers, and run **Empty bucket** cleanly (required because `VersioningConfiguration: Enabled` retains prior versions).
3. **Purge / Retain Review on DynamoDB & Logs:** Deleting the CloudFormation stack deletes `RailfrostTable`, `ScenarioProcessingQueue`, `ScenarioProcessingDLQ`, `ScenarioBus`, `RailfrostHttpApi`, `OperatorUserPool`, both Lambdas, IAM roles, CloudWatch alarms, and explicit LogGroups cleanly (`DeletionPolicy` defaults to `Delete`).
4. **Verify Billing Zero-Out:** After `DELETE_COMPLETE`, confirm zero remaining active stacks in CloudFormation (`ap-south-1`), zero buckets in S3, and zero log groups in CloudWatch under `/aws/*/railfrost-*`.
