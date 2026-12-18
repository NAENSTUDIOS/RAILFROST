# Verification Evidence & Redaction Checklist — RAILFROST

> [!IMPORTANT]
> **Current Evidence Status (`2026-12-17`):**
> **Zero live AWS screenshots or live CloudWatch exports exist in this repository** because AWS deployment (`sam deploy`, Amplify Hosting, S3 upload, Cognito creation) has **not yet been approved or executed**.  
> All currently verified claims correspond strictly to **`LOCALLY TESTED`** checks documented with reproducible commands in [`../TESTING.md`](../TESTING.md).

---

## Required Live Evidence Checklist (Collect Only After Approved Deployment)

Once the Founder deploys to `ap-south-1` following [`../DEPLOYMENT.md`](../DEPLOYMENT.md) and verifies real execution (`AWS-VERIFIED`), store redacted artifacts cleanly here:

1. **`01-cfn-outputs.txt / .png`**: CloudFormation `CREATE_COMPLETE` status and parameter verification (`EnableSnsDispatch=false`, `LogRetentionDays=7`).
2. **`02-s3-private-fixtures.png`**: S3 console verifying `Block all public access = On`, `Versioning = Enabled`, TLS policy, and all 5 `demo-corridor-v1/*.json` objects uploaded into the CloudFormation-generated bucket named by `PlannedFixturesBucketName`.
3. **`03-cognito-operator-group.png`**: Cognito User Pool confirming self-signup disabled, provisioned demo/operator user(s), and `operator` group membership active.
4. **`04-live-scenario-e2e.png`**: Deployed Amplify SPA confirming anonymous `POST /v1/scenarios` is rejected (`401`), public `GET` reads work without login, and authenticated submission reaches `COMPLETE` (`AWS_LIVE` telemetry timestamps, `AT_RISK`, `UNKNOWN` capacity/lift preserved, `NOT_DISPATCHED_POLICY_ONLY`).
5. **`05-duplicate-replay-and-stale.png`**: Operator `REPLAY_DUPLICATE_EVENT` proving Powertools idempotency + `STALE` telemetry `SUPPRESS` outcome.
6. **`06-cloudwatch-dashboard-and-logs.png`**: `RAILFROST-Operations-Dashboard` + IP-free HTTP API access logs (`requestId`, `routeKey`, `status`, `latencyMs` only) + Worker JSON logs.
7. **`07-billing-budget-and-teardown.png`**: Active AWS Budget alert + Billing check + post-hackathon teardown `DELETE_COMPLETE` verification.

---

## Mandatory Pre-Publication Screenshot Sanitization Rules

Before committing any screenshot or log export to a public GitHub repository:

- **Redact or blur all 12-digit AWS Account IDs** across Console headers, ARNs (`arn:aws:...:<REDACTED>:...`), and S3 bucket names if sensitive.
- **Redact all Cognito passwords, JWT `Authorization` headers, ID/Access/Refresh tokens**, API keys, email addresses, and personal usernames.
- **Verify zero client IP addresses or browser URLs containing session query parameters** appear in any image or `.txt` export.
- **Never commit raw `.aws/` files, `.env` files, or `.pem`/`.key` credentials.**
