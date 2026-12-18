# Changelog — RAILFROST

All notable engineering milestones in `NAENSTUDIOS/RAILFROST` are recorded below.

## [3.1.0-rc1] — Product Transformation, Atomic Lifecycle & DLQ Recovery Hardening (2026-12-18)

### Reliability & Backend Hardening
- Added monotonic `state_version`, `schema_version="3.1.0"`, and `persisted_at` across `SIM_RUN_META`, `SIM_INDEX`, and `SIM_CYCLE_META` in `simulation_repo.py`.
- Enforced strict DynamoDB conditional lifecycle guards (`current_cycle`, `state_version`, `#state`, `stop_requested`) on `atomic_persist_cycle_results` with non-redundant concurrent Pause/Emergency Stop reconciliation.
- Implemented durable outbox-style `pending_next_dispatch` persistence + reconciliation for both sequential cycle scheduling (`simulation_controller.py`) and atomic `resume_simulation_run` (`POST /v1/operator/simulations/{runId}/resume`), using deterministic `cyc_<sha256[:16]>` event IDs.
- Fixed out-of-order future cycle handling (`OUT_OF_ORDER_FUTURE_CYCLE` returned in `batchItemFailures` for SQS retry instead of silent ack) while safely acknowledging completed duplicates and obsolete `stateVersion` events.
- Implemented shared DLQ classification (`SCENARIO_DLQ`, `SIMULATION_CYCLE_DLQ`, `MALFORMED_DLQ`) in `worker_handler.py` & `dynamo_repo.py`, plus authenticated operator recovery (`RECOVER_DLQ_CYCLE` / `stop` audit resolution) without new AWS resources.
- Fixed `corridor_sim.py` dataset provenance consistency (`demo-corridor-v2` across all 5 engines) and canonical accessibility projection (`STEP_FREE_VERIFIED` never auto-promoted from generic `ROUTE_FOUND`).
- Redacted plaintext `journey_access_code` from DynamoDB `SIM_RUN_META` and operator `GET` catalog/detail projections.

### Frontend Design System & Role-Appropriate Shells
- Switched default theme to light enterprise transportation palette (Navy, White, Mist, Teal) with coordinated optional Dark Mode toggle (`tokens.css`, `App.tsx`).
- Sanitized `Split Live Demo` (`PublicSplitDemo.tsx`) to remove operator login, simulator controls, and raw IDs; moved operator scenario submission into `Operations Command`.
- Added Passenger Portal section tabs (`My Journeys`, `Journey History`, `Help & Preferences`), verified route timelines, and stale-response version protection (`state_version`).
- Added Simulation Cycle DLQ recovery controls in `SimulationStudioPage.tsx` and transient one-time Journey Access Code display.

### Verification (Local Release Candidate)
- `131/131` backend `unittest` cases passing (`0` failures, `0` errors, `0` skips), including 7-part fault-injection suite (`test_reliability_fault_injection.py`).
- `26/26` frontend `Vitest` cases passing across `5` files, `tsc --noEmit` passing, `vite build` clean, `sam validate --lint` & `sam build` succeeded.

## [2.0.0-rc1] — Pre-Deployment & GitHub Release Preparation (2026-12-17)

### Documentation, Governance & Hygiene
- Created publication-grade root documentation (`README.md`, `CHANGELOG.md`, `MASTER_PROGRESS.md`, `SECURITY.md`).
- Added comprehensive architecture, pipeline, engine, reliability, security, data handling, testing, deployment, teardown, hackathon submission, and judge demo documentation under `docs/`.
- Formalized six Architectural Decision Records under `docs/ADR/` and pre-deployment AWS screenshot capture/redaction rules in `docs/evidence/README.md`.
- Hardened `.gitignore` against local AWS profiles (`.aws/`), local SQLite DB files, log files, Amplify outputs, and `*.local.json` parameter files.

### Pre-Deployment Engineering Hardening
- Added Cognito `OperatorJwtAuthorizer` + Python `_require_authenticated_jwt` enforcement on `POST /v1/scenarios` (requiring an admin-provisioned Cognito user while keeping read `GET` routes public and preserving `operator` group RBAC on `/v1/operator/*`), plus shared `<CognitoAuthCard />` UI submission feedback.
- Switched `RailfrostFixturesBucket` in `infrastructure/template.yaml` to CloudFormation-generated unique bucket naming (`!Ref RailfrostFixturesBucket` / `PlannedFixturesBucketName` output), updating fixture upload and teardown instructions to resolve the stack output dynamically.
- Scrubbed `$context.identity.sourceIp` from HTTP API `AccessLogSettings.Format` in `infrastructure/template.yaml` so logs record strictly `requestId`, `routeKey`, `status`, and `latencyMs`.
- Added EventBridge-to-SQS target delivery failure protection on `ScenarioRequestedRule` (`RetryPolicy`, `DeadLetterConfig` -> `ScenarioProcessingDLQ`, `ScenarioProcessingDlqPolicy` conditioned on `aws:SourceArn`).
- Extended `worker_handler.py` (`_extract_eventbridge_dlq_metadata`) and `dynamo_repo.py` (`mark_worker_dlq_exhausted`) + frontend `DlqArchiveItem` display to distinguish `EVENTBRIDGE_TARGET_DELIVERY` from `SQS_WORKER_REDRIVE`.
- Added `AWS::CloudWatch::Dashboard` (`RAILFROST-Operations-Dashboard`) graphing 26 actual AWS and `RAILFROST` custom metrics across 6 widgets.
- Added `PreventUserExistenceErrors: ENABLED` on `OperatorUserPoolClient`.
- Recalculated `ap-south-1` FinOps cost estimates incorporating the 12 exact `(RAILFROST, service, MetricName)` custom metric combinations, 4 alarm metrics, 1 dashboard, 1-week vs 30-day windows, Free Tier sharing caveats, and 18% GST.

### Phase 3B — React 18 TypeScript SPA & Cognito Integration (Local Build)
- Implemented responsive 3-mode React 18 + TypeScript SPA (`Split Live Demo`, `Passenger Mobile`, `Operations Command`) with Scenario Lab, server-confirmed pipeline telemetry strip, 7-field provenance banner (IST display + UTC contracts), 4 engine panels, and Alert Gate panel.
- Implemented `RailfrostApiClient` wired to `VITE_RAILFROST_API_BASE_URL` across all 6 backend endpoints and `CognitoOperatorAuthClient` using `amazon-cognito-identity-js@10.0.3` (`USER_SRP_AUTH`, `inMemoryStorageAdapter`, fail-closed `operator` role check).
- Resolved Windows Application Control block on Rollup native addons via version-matched `@rollup/wasm-node@4.71.1` npm override (`DEC-PROP-013`).
- Verified `npm run typecheck`, `vitest run` (`12/12` tests), and `vite build`.

### Phase 3A — AWS Serverless Backend Adapters & Reliability (Local Stubber / Emulators)
- Implemented `railfrost.api.lambda_handler` (HTTP API v2 ingress, size/PII/version validation, `Idempotency-Key` support, DynamoDB initial write, EventBridge publish verification, Cognito JWT `operator` group check).
- Implemented `railfrost.events.worker_handler` (Powertools v3.42.1 `Logger`, `Metrics`, `BatchProcessor`, `DynamoDBPersistenceLayer` idempotency, strict S3 loading via `S3FixtureRepository`, nonterminal `RETRY_PENDING` vs DLQ exhaustion archive `INDEX#DLQ`, and controlled operator recovery `REPROCESS_FAILED_SCENARIO`).
- Defined single-table `PAY_PER_REQUEST` DynamoDB, TLS/AES256/versioned S3 bucket, EventBridge, SQS + DLQ, Cognito User Pool/Group/Client, IAM roles, 7-day LogGroups, and 4 CloudWatch Alarms in `infrastructure/template.yaml`.

### Phase 2 — Deterministic Intelligence Engines & Orchestrator (Pure Python 3.12)
- Implemented `FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, `Alert Gate`, and sequential `run_coupled_engines` orchestrator with zero AWS SDK or external dependencies.
- Aligned `FOGCAST` propagation formula (`propagation_factor` applied only to downstream legs) and strict `PLATFORMFLOW` validation for capacity, baseline, group size, and exits alongside arrival/departure event key deduplication.

### Phase 1 & 1.5 — Repository Foundation, Contracts & `demo-corridor-v1`
- Initialized `RAILFROST` (`engine_bundle_version: "2.0.0"`, `dataset_version: "demo-corridor-v1"`, Python `3.12.10`, `ap-south-1`).
- Established immutable `ScenarioContext`, `EngineResult`, `ProvenanceEnvelope`, canonical SHA-256 `input_hash`, UTC freshness engine, `27` PII key + `15` token blocker, synthetic `demo-corridor-v1` JSON fixtures, and initial documentation.
