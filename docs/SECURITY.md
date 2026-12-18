# Security Architecture — RAILFROST v2.0

This document consolidates the security design verified locally across [`infrastructure/template.yaml`](../infrastructure/template.yaml), [`lambda_handler.py`](../backend/src/railfrost/api/lambda_handler.py), [`worker_handler.py`](../backend/src/railfrost/events/worker_handler.py), [`s3_fixtures.py`](../backend/src/railfrost/repositories/s3_fixtures.py), [`dynamo_repo.py`](../backend/src/railfrost/repositories/dynamo_repo.py), and [`cognitoAuth.ts`](../frontend/src/api/cognitoAuth.ts). Detailed pre-deployment audit findings and permission tables live in [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) and [`IAM_PERMISSION_MATRIX.md`](IAM_PERMISSION_MATRIX.md).

---

## 1. Identity, Authentication & Authorization (`Zero Trust` / Defense in Depth)

- **Cognito User Pool (`OperatorUserPool`):**
  - `AllowAdminCreateUserOnly: true` blocks arbitrary public self-registration.
  - `OperatorUserPoolGroup` defines the privileged `operator` role group.
  - `OperatorUserPoolClient` sets `GenerateSecret: false` (no secret in public browser JS), `PreventUserExistenceErrors: ENABLED`, and `ExplicitAuthFlows: [ALLOW_USER_SRP_AUTH, ALLOW_REFRESH_TOKEN_AUTH]`.
- **Fail-Closed Browser Auth ([`cognitoAuth.ts`](../frontend/src/api/cognitoAuth.ts)):**
  - Uses `amazon-cognito-identity-js@10.0.3` with `inMemoryStorageAdapter` (`0` tokens written to `localStorage` or `sessionStorage`).
  - Parses Cognito `cognito:groups` strictly client-side only for UI gating, failing closed cleanly (`403` / guest lock) when `operator` group membership is absent or env IDs are empty.
- **API Gateway + Backend Dual Verification:**
  - Single Cognito User Pool (`OperatorUserPool`, `AllowAdminCreateUserOnly: true`) and single HTTP API `OperatorJwtAuthorizer` (`issuer` matching `https://cognito-idp.${AWS::Region}.amazonaws.com/${OperatorUserPool}`, `audience` matching `OperatorUserPoolClient`).
  - `POST /v1/scenarios` attaches `OperatorJwtAuthorizer` at API Gateway and verifies JWT `sub` presence in `_require_authenticated_jwt` (`401` on anonymous/missing JWT). Any admin-provisioned Cognito user can submit scenarios; public self-signup remains disabled.
  - `GET /v1/operator/overview` and `POST /v1/operator/scenarios/{id}/acknowledge` attach `OperatorJwtAuthorizer` at API Gateway and enforce `"operator" in cognito:groups` in Python `_require_operator_jwt` (`401`/`403` fail-closed).
  - Read-only `GET /v1/scenarios/{scenarioId}`, `GET /v1/corridors/{corridorId}`, and `GET /v1/stations/{stationId}/zones` remain public.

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
