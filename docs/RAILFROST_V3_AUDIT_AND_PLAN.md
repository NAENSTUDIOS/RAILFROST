# RAILFROST 3.0 — Phase 0 Engineering Audit & Implementation Plan

> [!IMPORTANT]
> **Status (`2026-12-17`):** Phase 0 Live AWS Read-Only Audit + Complete Local RAILFROST v3.0 Engineering Build. **Zero AWS deployments, IAM modifications, Cognito production edits, SageMaker endpoint creations, Bedrock runtime charges, or Git commits/pushes were performed.**

---

## 0. Verified Read-Only Live AWS Stack & DynamoDB Evidence (`ap-south-1` — `railfrost-demo`)

Read-only inspection via `--profile nasir-admin` and [aws-baseline/stack.json](../aws-baseline/stack.json) / [resources.json](../aws-baseline/resources.json) verified:
1. **34 Live CloudFormation Resources (`UPDATE_COMPLETE`):** `RailfrostTable` (`railfrost-demo-state`), `RailfrostFixturesBucket` (`railfrost-demo-railfrostfixturesbucket-mrfjsyzt6xuz`), `ScenarioBus` (`railfrost-demo-scenarios`), `ScenarioRequestedRule`, `ScenarioProcessingQueue`, `ScenarioProcessingDLQ`, `OperatorUserPool` (`ap-south-1_7UjRG9BL3`), `OperatorUserPoolClient` (`4s2miumif68tqmfjtvnff9m2mp`), `OperatorUserPoolGroup` (`operator`), `RailfrostHttpApi` (`zz4srbb37j`, CORS `https://railfrost.amplify.app`), `CommandFunction` (`railfrost-demo-command`), `WorkerFunction` (`railfrost-demo-worker`), `RAILFROST-Operations-Dashboard`, `3` LogGroups (7-day retention), `4` Alarms.
2. **Live `scn_432dc7cd7c664b26` DynamoDB Query Reconciliation (7 + 2 = 9 items):**
   - Query `PK = SCENARIO#scn_432dc7cd7c664b26` returned all **7 expected records**: `ENGINE#ALERT_GATE`, `ENGINE#FOGBRIDGE`, `ENGINE#FOGCAST`, `ENGINE#JOURNEYGUARD`, `ENGINE#PLATFORMFLOW`, `META` (`state=COMPLETE`, `alert_gate_decision=SUPPRESS`, `event_id=evt_36720d16d0154d61`), and `RESULT#SUMMARY` (`COMPLETE`, `SUPPRESS`).
   - Query `PK = INDEX#SCENARIOS` returned `SK = 2026-12-17T13:47:44.741134Z#scn_432dc7cd7c664b26` (`entity_type=SCENARIO_INDEX`, `state=COMPLETE`).
   - Query `PK = EVENT#IDEMPOTENCY` returned `SK = ScenarioRequested#387da860c15722b257dbd11c6d4740bad684b9723acfe028fc827ec5aaaea596` (`idempotency_status=COMPLETED`).
3. **Live `ap-south-1` Bedrock Inference Profile Check (`list_inference_profiles`):** `apac.amazon.nova-micro-v1:0`, `apac.amazon.nova-lite-v1:0`, and `apac.amazon.nova-pro-v1:0` confirmed **ACTIVE** in Mumbai (`ap-south-1`).

---

---

## 1. Resolution of the DynamoDB Seven-Record vs. Direct Scan Discrepancy

Direct inspection of [`dynamo_keys.py`](../backend/src/railfrost/repositories/dynamo_keys.py), [`dynamo_repo.py`](../backend/src/railfrost/repositories/dynamo_repo.py), [`worker_handler.py`](../backend/src/railfrost/events/worker_handler.py), and installed `aws_lambda_powertools==3.42.1` [`DynamoDBPersistenceLayer`](../.venv/Lib/site-packages/aws_lambda_powertools/utilities/idempotency/persistence/dynamodb.py) reconciles the exact cause of the mismatch between the **7 records** reported for the first successful scenario and a **direct DynamoDB table `Scan`**:

| # | `PK` | `SK` | Producer Method | `entity_type` Attr | Top-Level `scenario_id` Attr |
| :- | :--- | :--- | :--- | :--- | :--- |
| 1 | `SCENARIO#<scenario_id>` | `META` | `create_initial_scenario` -> updated by Command & Worker | `SCENARIO_META` | Yes |
| 2 | `SCENARIO#<scenario_id>` | `ENGINE#FOGCAST` | `persist_execution_results` | `ENGINE_RESULT` | Yes |
| 3 | `SCENARIO#<scenario_id>` | `ENGINE#FOGBRIDGE` | `persist_execution_results` | `ENGINE_RESULT` | Yes |
| 4 | `SCENARIO#<scenario_id>` | `ENGINE#PLATFORMFLOW` | `persist_execution_results` | `ENGINE_RESULT` | Yes |
| 5 | `SCENARIO#<scenario_id>` | `ENGINE#JOURNEYGUARD` | `persist_execution_results` | `ENGINE_RESULT` | Yes |
| 6 | `SCENARIO#<scenario_id>` | `ENGINE#ALERT_GATE` | `persist_execution_results` | `ENGINE_RESULT` | Yes |
| 7 | `SCENARIO#<scenario_id>` | `RESULT#SUMMARY` | `persist_execution_results` | `RESULT_SUMMARY` | Yes |
| 8 | `INDEX#SCENARIOS` | `<occurred_at>#<scenario_id>` | `create_initial_scenario` + status updates | `SCENARIO_INDEX` | Yes |
| 9 | `EVENT#IDEMPOTENCY` | `ScenarioRequested#<sha256(event_id)>` | Powertools `DynamoDBPersistenceLayer` | **Missing** | **Missing** *(stored only inside serialized JSON string `idempotency_data`)* |
| 10 | `IDEMPOTENCY#API#<client_key>` *(when UI/caller sends `Idempotency-Key`)* | `REQUEST` | `reserve_api_idempotency` | **Missing** | Yes |

### Root Causes Identified
1. **Partition Query (`7`) vs. Full Table Scan (`9` or `10`):** `GET /v1/scenarios/{scenarioId}` runs `Query(PK="SCENARIO#<scenario_id>")` via `get_scenario_bundle`, returning exactly the `7` items inside that scenario partition (`META`, `RESULT#SUMMARY`, and `5 x ENGINE#*`), whereas an unfiltered DynamoDB `Scan` counts all table partitions (`9` without `Idempotency-Key`, `10` with `Idempotency-Key`).
2. **Missing Uniform Scan Attributes:**
   - `IDEMPOTENCY#API#<key>` lacks `entity_type`.
   - Powertools `EVENT#IDEMPOTENCY` lacks both `entity_type` and top-level `scenario_id`, so neither `FilterExpression: attribute_exists(entity_type)` (`8` items) nor `FilterExpression: scenario_id = :id` (`8` or `9` items) reconciles cleanly to `7` or to total table count.
   - `ENGINE#*` items lack `event_id` and `occurred_at` attributes.
3. **Non-Atomic Multi-Item Writes:** Both `create_initial_scenario` (`2` `PutItem` calls) and `persist_execution_results` (`6` `PutItem` + `2` `UpdateItem` calls) execute sequentially without `TransactWriteItems` and without a persisted `record_manifest` cardinality count on `META`.

### Mandatory Fixes Implemented Before Extending Persistence
1. Attach explicit `entity_type = "API_IDEMPOTENCY"` on `IDEMPOTENCY#API#<key>`, preserve `event_id` + `occurred_at` across cycle/engine records, and document `PK="EVENT#IDEMPOTENCY"` as Powertools-managed.
2. Persist a deterministic `record_manifest` on `SCENARIO#<id> / META` and on each v3.0 `CYCLE#<nn>#META` item (`partition_item_count`, `external_index_count`, `idempotency_items_expected`).
3. Use atomic DynamoDB `TransactWriteItems` for v3.0 coupled cycle saves (note: requires `dynamodb:ConditionCheckItem` in IAM if `ConditionCheck` entries are used alongside `Put`/`Update`).

---

## 2. Reusable v2.0 Assets vs. Exact v3.0 Upgrade Changes

- **Preserved Intact:** All v2.0 domain guardrails (`FORBIDDEN_PII_KEYS`/`TOKENS`, `DataMode`, `FreshnessStatus`, `UNKNOWN_VALUE`), canonical SHA-256 `input_hash`, the 5 pure Python `3.12` deterministic engines (`FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE` with locked `V2_6_PRIORITY_LOCKED` safety table and `NOT_DISPATCHED_POLICY_ONLY`), `demo-corridor-v1` dataset + 102 existing backend unit/contract/integration tests, existing 6 v2.0 HTTP routes, single-table DynamoDB pattern (`PAY_PER_REQUEST`, 7-day TTL), TLS-only versioned S3 bucket, 7-day CloudWatch retention, and `EnableSnsDispatch='false'`.
- **Upgraded for v3.0:**
  1. **Dual Isolated Cognito Authentication & Authorizers:**
     - **Passenger Pool (`PassengerUserPool` + `PassengerAppClient` + `PassengerJwtAuthorizer`):** Self-signup enabled (`AllowAdminCreateUserOnly: false`), email verification required, `USER_SRP_AUTH` + `PostConfirmation` Lambda assigning strictly group `"passenger"`, isolated `PK="PASSENGER#<sub>"` data partition, and optional `Journey Access Code` joining for published simulation runs (`POST /v1/passenger/journeys/join`, `GET /v1/passenger/journeys`). Zero ability to create or escalate to `operator`.
     - **Operator Command Center (`OperatorUserPool` + `OperatorCommandClient` + `OperatorJwtAuthorizer`):** `AllowAdminCreateUserOnly: true`, single designated operator identity, `ALLOW_CUSTOM_AUTH` (`DefineAuthChallenge`, `CreateAuthChallenge`, `VerifyAuthChallengeResponse`), code-only UI input (no email or password inputs), 128-bit cryptographically random one-time access code (`secrets.token_bytes(16)`), 10-minute TTL, single-use conditional DynamoDB redemption, 5-attempt lockout, salted SHA-256 hash stored only (never plaintext).
  2. **Open-Ended Scenario Intelligence Engine + Multi-Train / 2-Platform / 500-Passenger Foundation (`demo-corridor-v2` + `railfrost.simulation`):**
     - Treat the `20` disruption templates (`TPL-01..TPL-20`) strictly as **initial seed examples**, not a ceiling: Bedrock Scenario Director supports `composition_mode = "DYNAMIC_COMPOSED"` (`DYN-...`) synthesizing unseen compound/cascading/conflicting/recovery challenges (`CycleIncidentPlan.compose_dynamic`) bounded by strict schema validation, PII screening, and `structure_signature` non-repetition.
     - `5` repeating train services, `2` shared railway platforms (`ZONE-PF-1`, `ZONE-PF-2`), and `500` non-PII aggregated synthetic passenger cohorts (`total = 500`, extensible architecture with zero per-passenger cloud calls).
     - Executes all `5` pure deterministic engines per cycle (`Baseline` + conditionally matched `Candidate` simulation-only pass), storing **both** `VALIDATED` and `REJECTED_NO_GAIN` outcomes in Railway Intelligence Memory with `applicable_conditions` verification (no blind replay).
  3. **SageMaker Serverless Delay Forecaster + Amazon Bedrock (`ap-south-1`):**
     - Genuine offline-trained quantile GBDT regressor (`train_delay_forecaster.py`, pure Python 3.12 JSON tree ensemble -> zero `pickle` RCE risk, hosted via AWS SageMaker Scikit-Learn Serverless Inference `2048 MB`, `MaxConcurrency: 2`, scale-to-zero, 1 batched 5-train call per cycle, measuring MAE/RMSE/coverage with `"SYNTHETIC_DATA_MODEL_LIMITATION"` label).
     - Bounded `1` Bedrock `Converse` call per completed cycle (`apac.amazon.nova-lite-v1:0` ACTIVE in `ap-south-1`; strict JSON schema validation + PII check + dynamic composition + deterministic fallback on schema reject/throttle).
     - `SimulationControllerFunction` (`arm64`, `512 MB`, `90s` timeout) coupled with `SimulationCycleQueue` (`DelaySeconds >= 60`, `6`-cycle default, `20`-cycle hard cap, singleton `SIM#ACTIVE_LOCK`, full **Start / Pause / Resume / Emergency Stop** lifecycle).
  4. **Four Enterprise Workspaces (`frontend/src/`):**
     - `Passenger` (email/password signup, verify, SRP login, Journey Access Code, human-safe advisory free of AWS/AI/ML/undefined/null/NaN), `Operations` (code-only login, 5 engines, Alert Gate, DLQ monitor, expandable diagnostics), `AI Intelligence` (SageMaker batch forecast/errors, Bedrock evidence & uncertainty explanations, validated playbooks, baseline vs. candidate deltas), and `Simulation Studio` (20 templates, 5 trains / 2 platforms / 500 passengers, auto-refreshing `6`-default/`20`-max autonomous cycle loop, synchronized split view).

---

## 3. Verification Matrix & Cost Boundaries

- **All local tests run via `.venv\Scripts\python.exe -m unittest` and `npm --prefix frontend run typecheck | test | build` + `sam validate --lint` + `sam build` before any staging request.**
- **Estimated Incremental Usage Cost (`ap-south-1`, ex-18% GST):**
  - Per 6-cycle run: `~$0.0028` Bedrock Nova Lite + `~$0.0006` SageMaker Serverless (`2048 MB`) + `<$0.002` Lambda/SQS/DynamoDB = **`~$0.005` per 6-cycle run** (`~$0.017` per max 20-cycle run), `$0.00` compute/endpoint cost when idle (`Scale-to-zero`). Existing v2 CloudWatch Dashboard/Alarms (`$3.40/mo` if account Free Tier exhausted) remain unchanged baseline.
