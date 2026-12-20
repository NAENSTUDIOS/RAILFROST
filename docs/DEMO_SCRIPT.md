# RAILFROST - Three-Minute Hackathon Demo Script (v3.2 Verified Flow)

All synthetic data disclosures (SYNTHETIC / IN_APP_ONLY) remain visible throughout.

## Verified 3-Minute Sequence
1. **Synthetic Passenger Service (~15s):** Open Passenger Portal (https://production.d30gviqwdgrf16.amplifyapp.com/), sign in as the synthetic passenger, and view corridor services (DEMO-SVC-101, DEMO-STN-01 -> DEMO-STN-02).
2. **Saved Passenger Journey (~15s):** Save the synthetic journey; note server-side JWT sub ownership (PASSENGER#<sub>) and index registration.
3. **Operator Sign-In (~15s):** Sign out and sign in as the authorised operator.
4. **Create Synthetic Disruption (~15s):** Submit a winter-fog disruption targeting DEMO-SVC-101 / DEMO-STN-01 via POST /v1/scenarios (HTTP 202).
5. **AWS Event Lifecycle (~20s):** Show API Gateway -> Command Lambda -> EventBridge -> SQS -> Worker Lambda -> DynamoDB.
6. **Five-Engine Results (~25s):** Inspect FOGCAST, FOGBRIDGE, PLATFORMFLOW, JOURNEYGUARD, and ALERT_GATE outputs (including freshness/limitations or NOT_APPLICABLE).
7. **Server-Side Journey Resolution (~15s):** Explain that Worker resolves intersecting saved journeys from PASSENGER_JOURNEY_INDEX via GetItem (no Scan, least-privilege IAM).
8. **ALERT_GATE Decision (~15s):** Show the deterministic policy decision (PASSENGER_INFO / STATUS_ONLY / REVIEW_REQUIRED / SUPPRESS); note AI/ML is advisory-only.
9. **Idempotent Persistence (~15s):** Highlight persist_passenger_notifications_idempotent (AVAILABLE_IN_PORTAL, IN_APP_ONLY, SHA-256 dedupe on SQS replay).
10. **Return to Passenger Account (~10s):** Sign back in as the passenger and refresh.
11. **Persisted Passenger Notification (~15s):** Open notifications (GET /v1/passenger/notifications) showing the canonical persisted alert bound to the passenger's sub.
12. **Evidence & Audit (~10s):** Show evidence refs (SCENARIO#<id>#ENGINE#ALERT_GATE, RESULT#SUMMARY) and synthetic disclosure.

## Alternative Narration (Non-Actionable Outcomes)
- **If REVIEW_REQUIRED:** Explain that stale/conflicting evidence triggered REVIEW_REQUIRED; the operator audit retains the decision while unverified actionable advice is withheld from passengers.
- **If SUPPRESS:** Explain that ALERT_GATE returned SUPPRESS, so the worker skipped notification persistence and the Passenger Portal shows no fabricated alert.
