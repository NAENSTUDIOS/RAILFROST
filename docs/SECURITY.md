# Security Architecture — RAILFROST v2.0

This document consolidates the security design verified locally across [`infrastructure/template.yaml`](../infrastructure/template.yaml), [`lambda_handler.py`](../backend/src/railfrost/api/lambda_handler.py), [`worker_handler.py`](../backend/src/railfrost/events/worker_handler.py), [`s3_fixtures.py`](../backend/src/railfrost/repositories/s3_fixtures.py), [`dynamo_repo.py`](../backend/src/railfrost/repositories/dynamo_repo.py), and [`cognitoAuth.ts`](../frontend/src/api/cognitoAuth.ts). Detailed pre-deployment audit findings and permission tables live in [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) and [`IAM_PERMISSION_MATRIX.md`](IAM_PERMISSION_MATRIX.md).

---

## 1. Identity, Authentication & Authorization (`Zero Trust` / Defense in Depth)

- **Cognito User Pool (`OperatorUserPool`):**
  - `AllowAdminCreateUserOnly: true` blocks arbitrary public self-registration.
  - `OperatorUserPoolGroup` defines the privileged `operator` role group.
  - The Command Center uses its dedicated `OperatorCommandClient` with `ALLOW_CUSTOM_AUTH`; one-time access-code redemption is required. Password-based SRP is not the Command Center login flow.
- **Dedicated Judge User Pool (`JudgeUserPool`):**
  - Allows self-registration with verified email, a separate app client, and `ALLOW_USER_SRP_AUTH`.
  - Its own PostConfirmation trigger assigns only the `judge` group, using an IAM permission scoped to that Judge pool. It does not share the operator or passenger pool/session.
  - Judge tokens use `JudgeJwtAuthorizer`; backend handlers independently require the `judge` group, configured Judge client audience, and JWT `sub`.
- **Fail-Closed Browser Auth ([`cognitoAuth.ts`](../frontend/src/api/cognitoAuth.ts)):**
  - Uses `amazon-cognito-identity-js@10.0.3` with `inMemoryStorageAdapter` (`0` tokens written to `localStorage` or `sessionStorage`).
  - Parses Cognito `cognito:groups` strictly client-side only for UI gating, failing closed cleanly (`403` / guest lock) when `operator` group membership is absent or env IDs are empty.
- **API Gateway + Backend Dual Verification:**
  - `POST /v1/scenarios` and `/v1/operator/*` retain the operator `CUSTOM_AUTH`/`operator` group boundary; no Judge identity can use those routes.
  - `/v1/judge/*` attaches `JudgeJwtAuthorizer` and checks judge group, client ID/audience, and subject in the shared Command Lambda. This check is defense in depth after API Gateway validation; it does not provide IAM execution-role isolation.
  - Judge routes are limited to `POST /v1/judge/scenarios`, owner-scoped list/detail/results reads, and quota display. They do not expose operator, simulation, DLQ, administrative, Bedrock, or SageMaker actions.
  - Judge inputs are allowlisted to the configured synthetic fixture and deterministic engine version. Idempotency and per-judge daily (default 5), per-judge concurrency (default 2), and global daily (default 50) quotas are enforced atomically in DynamoDB. HTTP API throttling is 10 requests/second with a burst of 20.
  - Read-only `GET /v1/scenarios/{scenarioId}`, `GET /v1/corridors/{corridorId}`, and `GET /v1/stations/{stationId}/zones` remain public.

## Judge Data Isolation

- Judge scenario metadata carries server-assigned `owner_role="JUDGE"` and `owner_sub` derived from the authenticated JWT. History has a `JUDGE#<sub>` index partition and uses Query, never Scan; scenario metadata and engine results themselves currently use `SCENARIO#<id>` keys in the shared table.
- Every Judge detail/result request checks ownership. Another judge's records and Judge-owned records on the public legacy scenario GET route return not-found.
- Judge execution reuses the established EventBridge → SQS → Worker → deterministic-engine path. The Worker skips passenger notification persistence for Judge-owned scenarios and releases the active quota slot after success or terminal failure.
- Judge records, results, history, and quota/idempotency state use seven-day DynamoDB TTL. Existing operator CUSTOM_AUTH, passenger SRP, and passenger-owned records remain separate.
- `/judge` is a static precomputed synthetic preview; it makes no API/AWS calls and never creates an operator session. `/judge/workspace` uses only the separate Judge identity. The Judge additions are locally implemented and are not live-verified or deployed without Founder approval.

> **Deployment status:** The separate `infrastructure/judge-template.yaml` defines a dedicated Judge stack with its own Cognito pool/client/group, API Gateway, API/Worker/PostConfirmation roles, DynamoDB table, EventBridge bus, SQS queue and DLQ. The template passes SAM lint and build locally. It has not been deployed or live-verified, and the `nasir-admin` AWS profile is absent from this session.

## 2. API Edge, CORS & Log Privacy Controls

- **Throttling & Payload Bounds:** `RailfrostHttpApi` enforces `ThrottlingRateLimit: 10` requests/sec and `ThrottlingBurstLimit: 20`. `lambda_handler.py` validates strict `Content-Type: application/json`, UTF-8 decoding, `MAX_HTTP_PAYLOAD_BYTES = 65_536`, opaque ID regex rules, and returns sanitized `PublicErrorResponse` with zero stack traces or ARNs.
- **Parameterized 4-Stage CORS (Zero Wildcard `*`):** `AllowedCorsOrigins` starts at `http://localhost:5173` for initial API bring-up and switches strictly to `https://<branch>.<app-id>.amplifyapp.com` once Amplify Hosting is provisioned.
- **Privacy-Scrubbed Access & Lambda Logs:** HTTP API `AccessLogSettings.Format` emits only `{"requestId":"$context.requestId","routeKey":"$context.routeKey","status":$context.status,"latencyMs":$context.responseLatency}` (client `$context.identity.sourceIp` intentionally removed). Lambda logs never print JWTs, passwords, or full user payloads.

## 3. Data-Plane Protection (S3, DynamoDB & EventBridge/SQS)

- **Private S3 Fixtures Bucket (`RailfrostFixturesBucket`):** Omits explicit `BucketName` so CloudFormation generates a collision-free unique bucket name (exported via `PlannedFixturesBucketName` and referenced by Lambda `!Ref RailfrostFixturesBucket`). All 4 `PublicAccessBlockConfiguration` booleans remain enabled, `VersioningConfiguration: Enabled`, `AES256` SSE, and `RailfrostFixturesBucketPolicy` denying all `s3:*` calls over non-TLS (`aws:SecureTransport: false`). Reads strictly require `${DatasetVersion}/*` and never fall back to bundled files on AWS errors.
- **Queue Source-ARN Guard:** Both `ScenarioProcessingQueuePolicy` and `ScenarioProcessingDlqPolicy` constrain `events.amazonaws.com` `sqs:SendMessage` strictly to `aws:SourceArn = !GetAtt ScenarioRequestedRule.Arn`.
- **Single-Table Conditional Writes & TTL:** `dynamo_repo.py` enforces conditional state checks (`attribute_not_exists(PK)`, `#state <> :complete`, `#state <> :failed`, `input_hash = :ihash`), finite `Decimal` encoding (`NaN`/`Inf` rejected), `350_000`-byte ceiling, and 7-day `expires_at` TTL across ephemeral items.

## 4. IAM Least Privilege & Deployment Separation

- Both runtime roles (`railfrost-${EnvironmentName}-command-role` and `railfrost-${EnvironmentName}-worker-role`) carry scoped inline policies with zero wildcard data-plane ARNs (`--capabilities CAPABILITY_NAMED_IAM` required on deploy).
- Human/deployer permissions stay outside the template and separate from runtime Lambda roles. No AWS credentials exist in frontend assets or Git history.
