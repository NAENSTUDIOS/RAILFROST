# ADR-0005: Cognito In-Memory SRP Auth, Zero PII & Access-Log Privacy Hardening

- **Status:** Proposed (`DEC-PROP-013`, `DEC-PROP-014`)
- **Date:** 2026-12-17

## Context
Browser SPAs cannot safely hold OAuth client secrets or persistent `localStorage` JWTs vulnerable to XSS exfiltration. Additionally, raw API Gateway access logs containing `$context.identity.sourceIp` introduce unnecessary client IP retention, and unauthenticated `POST /v1/scenarios` access would permit unauthenticated scenario-creation traffic against AWS compute and messaging.

## Decision
1. Configure Cognito `OperatorUserPoolClient` with `GenerateSecret: false`, `PreventUserExistenceErrors: ENABLED`, `ALLOW_USER_SRP_AUTH`, `ALLOW_REFRESH_TOKEN_AUTH`, and `AllowAdminCreateUserOnly: true` (`operator` group).
2. Implement browser authentication via `amazon-cognito-identity-js@10.0.3` backed by `inMemoryStorageAdapter` (memory-only tokens) with fail-closed validation at `OperatorJwtAuthorizer` + Python `_require_authenticated_jwt` on `POST /v1/scenarios` (requiring an authenticated, provisioned Cognito user) and `_require_operator_jwt` on `/v1/operator/*` (preserving public read access to `GET /v1/scenarios/{scenarioId}`, `GET /v1/corridors/{corridorId}`, and `GET /v1/stations/{stationId}/zones`).
3. Remove `$context.identity.sourceIp` from HTTP API `AccessLogSettings.Format`, enforce `27` `FORBIDDEN_PII_KEYS` / `15` `FORBIDDEN_PII_TOKENS`, and use a parameterized 4-step `AllowedCorsOrigins` cutover to the deployed Amplify HTTPS origin (zero `*` wildcards).

## Consequences
- **Positive:** Eliminates persisted browser tokens, secret leakage, user enumeration, and client IP log retention.
- **Trade-off:** Refreshing the browser tab signs out the Cognito operator session (acceptable security posture for a restricted operational console).
