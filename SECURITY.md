# Security Policy — RAILFROST

## Supported Scope

RAILFROST v2.0 is a pre-deployment decision-support engineering prototype under active preparation for `NAENSTUDIOS/RAILFROST`. No live AWS deployment or public endpoint exists at this stage.

For detailed architectural controls, see [`docs/SECURITY.md`](docs/SECURITY.md) and [`docs/IAM_PERMISSION_MATRIX.md`](docs/IAM_PERMISSION_MATRIX.md).

---

## Non-Negotiable Data & Operational Safeguards

1. **Zero Passenger PII:** Input validation across HTTP ingestion, `ScenarioContext`, S3 datasets, EventBridge/SQS envelopes, and UI forms actively rejects `27` forbidden keys (`FORBIDDEN_PII_KEYS`) and `15` token substrings (`FORBIDDEN_PII_TOKENS`), including names, phone numbers, emails, PNRs, tickets, Aadhaar/government IDs, exact GPS coordinates, face IDs, and medical/disability diagnoses.
2. **Access-Log & Application-Log Privacy:** API Gateway HTTP access logs record only `requestId`, `routeKey`, `status`, and `latencyMs` (`$context.identity.sourceIp` removed). Lambdas log strictly correlation IDs, stage names, durations, and sanitized error codes — never `Authorization` headers, JWTs, or user secrets.
3. **Fail-Closed Cognito Authentication:** Cognito User Pool disables self-signup (`AllowAdminCreateUserOnly: true`), sets `PreventUserExistenceErrors: ENABLED`, embeds zero client secrets (`GenerateSecret: false`), and stores tokens strictly in browser memory (`inMemoryStorageAdapter`). Scenario submission (`POST /v1/scenarios`) enforces `OperatorJwtAuthorizer` + Python `_require_authenticated_jwt` (`401` anonymous; any provisioned Cognito user allowed), public `GET` read routes remain open, and `/v1/operator/*` enforces `"operator"` group membership via `_require_operator_jwt` (`403`).
4. **Private Storage & Least-Privilege IAM:** `RailfrostFixturesBucket` uses CloudFormation-generated unique bucket naming (`!Ref RailfrostFixturesBucket` / `PlannedFixturesBucketName` output), enables all four Public Access Block settings, `AES256` encryption, Object Versioning, and a TLS-only `Deny` bucket policy (`aws:SecureTransport: false`). Lambda execution roles attach explicit ARN-scoped inline policies requiring `CAPABILITY_NAMED_IAM` and contain zero wildcard data-plane resources.
5. **No External Railway Endpoint Probing:** Code never connects to NTES, CRIS, or external rail APIs and never issues signalling, dispatch, or platform-allocation instructions.

---

## Reporting a Vulnerability or Secret Exposure

- Never post AWS account IDs, Cognito tokens, API keys, or private credentials in public GitHub issues or pull requests.
- Contact maintainer identity **NAENSTUDIOS** (`naenstudios@gmail.com`) privately if you observe a repository hygiene concern, IAM boundary weakness, or input validation bypass.
