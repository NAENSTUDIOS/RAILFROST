# RAILFROST - Release Notes (v3.2 Final Release Blocker Closure)

## 1. Worker Notification Integration
- Wired _dispatch_canonical_passenger_notifications into backend/src/railfrost/events/worker_handler.py after persist_execution_results.
- Added passenger_journey_index_key() in dynamo_keys.py and index/notification methods in simulation_repo.py so Worker resolves affected journeys via GetItem without IAM or GSI changes.
- Updated _handle_passenger_notifications in lambda_handler.py to return persisted PASSENGER_NOTIFICATION records strictly scoped to JWT sub.
- Added EngineStatus.NOT_APPLICABLE in constants.py to preserve non-applicable engine states verbatim.

## 2. Policy, SQS Idempotency & Security
- SUPPRESS never calls persist_passenger_notifications_idempotent; REVIEW_REQUIRED remains distinct and withholds unapproved guidance.
- SHA-256 dedupe key + conditional PutItem prevents duplicates on SQS replay; write failures propagate to SQS batchItemFailures.
- Verified cross-passenger sub isolation, 401 unauthenticated rejection, and 403 operator-to-passenger boundary.

## 3. Verification Summary
- **Backend pytest:** 218 passed (up from 209), including 9 new integration tests in test_worker_passenger_notifications.py.
- **Frontend:** tsc --noEmit (0 errors), 32/32 Vitest passed, vite build succeeded (index-Dlb3iSkt.js, index-DltK_sIE.css).
- **AWS / Production:** sam validate --lint passed; sam build succeeded; live API returns HTTP 401 without JWT; Amplify serves current build.

## 4. Known Limitations
- No Playwright/Cypress browser automation is installed; Scenarios A-E are verified as local integration tests.
- Notifications are in-app only (AVAILABLE_IN_PORTAL / IN_APP_ONLY); no external SMS/email/push delivery.
