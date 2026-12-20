# System Architecture - RAILFROST (v3.2 Deployed Release)

## 1. End-to-End Deployed Architecture (ap-south-1)

    Passenger Portal / Operator Command Center (Amplify: d30gviqwdgrf16)
      -> Cognito JWT (passenger vs. operator group)
      -> Amazon API Gateway HTTP API (zz4srbb37j.execute-api.ap-south-1.amazonaws.com)
      -> Command Lambda (railfrost-demo-command)
         - Passenger APIs: PASSENGER#<sub> partition + PASSENGER_JOURNEY_INDEX (GetItem-readable)
         - Operator Command (/v1/scenarios): SCENARIO#<id> META -> EventBridge (ScenarioRequested)
      -> Amazon EventBridge -> Amazon SQS (+ DLQ)
      -> Worker Lambda (railfrost-demo-worker)
         1. Validate event & Powertools idempotency lock
         2. Five Engines: FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE
         3. Persist ENGINE#* + RESULT#SUMMARY to DynamoDB
         4. Resolve affected saved journeys via GetItem(PASSENGER_JOURNEY_INDEX)
         5. Apply canonical ALERT_GATE eligibility (SUPPRESS never persists)
         6. Persist PASSENGER_NOTIFICATION idempotently via conditional PutItem
         7. Complete SQS record only after durable writes succeed
      -> Amazon DynamoDB (RailfrostTable)
      -> Passenger API (GET /v1/passenger/notifications, strictly JWT sub-scoped)
      -> Passenger Portal (AVAILABLE_IN_PORTAL / IN_APP_ONLY)

## 2. Canonical Records, Ownership & Deduplication
- **Scenario & Engine Records:** PK="SCENARIO#<id>" (META, ENGINE#*, RESULT#SUMMARY). Statuses (OK, UNKNOWN, REVIEW_REQUIRED, SUPPRESS, NOT_APPLICABLE, ERROR) are persisted verbatim.
- **Passenger Ownership Boundary:** Journeys and notifications live under PK="PASSENGER#<cognito_sub>". Ownership is derived server-side from JWT sub and persisted journey records, never from client-supplied owner IDs.
- **Least-Privilege Worker Resolution:** WorkerExecutionRole allows GetItem/PutItem/UpdateItem/DeleteItem only (no Query/Scan). Saving a journey updates PK="PASSENGER_JOURNEY_INDEX", SK="ACTIVE" so Worker resolves affected journeys via GetItem with zero IAM or GSI changes.
- **Idempotency & Retry:** SHA-256(passenger_sub|journey_id|scenario_id|cycle_id|decision)[:32] with ConditionExpression="attribute_not_exists(PK)" prevents duplicates on SQS replay. Persistence errors propagate to SQS batchItemFailures.

## 3. Trust Boundaries & Guardrails
- **Cognito Isolation:** Passenger endpoints enforce passenger group + client ID; operator endpoints enforce operator group (401 unauthenticated, 403 cross-role).
- **Synthetic Data & AI Boundary:** All records carry data_mode="SYNTHETIC". Bedrock/SageMaker outputs are advisory-only; deterministic ALERT_GATE is the sole notification authority.
