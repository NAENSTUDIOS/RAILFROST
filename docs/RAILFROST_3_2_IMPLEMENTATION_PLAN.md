# RAILFROST 3.2 Implementation Plan

**Planning snapshot:** 2026-12-18
**Repository:** `main` at the local RAILFROST workspace; configured remote `origin` points to `NAENSTUDIOS/RAILFROST`.
**Scope:** Planning only. No application source changes, AWS calls, deployments, resource changes, dataset uploads, commits, or pushes were performed for this plan.

## 1. Source-of-Truth Status

The requested locked specification, `C:\Users\nasir\Downloads\RAILFROST_3_2_FINAL_LOCKED_PRODUCT_AND_BUILD_SPEC.md`, was not present at that path. The Downloads listing contains `RAILFROST_3_2_FINAL_ANTIGRAVITY_IMPLEMENTATION_PROMPT.md`, and the user supplied its 3.2 requirements excerpt in the request, but that is not the named locked specification. A workspace search also found no copy of the locked file.

This plan uses the supplied 3.2 prompt excerpt as a provisional target and records where the actual repository and local deployment snapshots stand. **Read and reconcile the complete locked specification before implementation begins.** Any requirement in that file supersedes this provisional interpretation.

## 2. Executive Assessment

RAILFROST already has a substantial deterministic simulation platform, a timetable/network simulation model, an asynchronous AWS design, passenger and operator Cognito flows, and extensive local test suites. It is not yet the requested real-data-first railway intelligence platform:

- The operational network and both checked-in datasets are explicitly synthetic/demo data. The default topology and much of the service-day data are hard-coded in `backend/src/railfrost/network/timetable_engine.py`.
- The repository contains no HMRL GTFS feed, parser/ingestion adapter, OSM adapter, configured IMD client, or authorised realtime rail feed. No source authorization, credentials, or reuse/attribution evidence was found locally.
- Current network types include `ScheduledService`, `TimetableStop`, and `TrainRun`, but not the requested distinct `ScheduledTrip`, service-date `TripInstance`, canonical `StopTime`, `Vehicle/Trainset`, and passenger `JourneyLeg` model set.
- There are passenger identity-scoped DynamoDB journey records, but a separate passenger Journey Access Code generation/hash/index/join flow remains active in backend, API, tests, and UI. Operator authentication codes are separate and must be preserved unless an independently approved login migration changes them.
- The current SPA exposes five modes (split demo, passenger, operations, AI, simulation studio), rather than exactly the two requested experiences.
- Existing autonomous simulation still accepts a template ID, loads a fixed incident-template catalogue, and offers bounded Bedrock/SageMaker paths. This is not equivalent to observation-triggered, relationship-driven autonomous processing.

The repo has a broad dirty working tree before this planning task. All those user/local changes must be preserved and understood before future implementation edits.

## 3. Repository State and Evidence Quality

### Working tree

- Branch: `main`.
- Remote: `origin` is configured for the GitHub repository; no fetch was performed.
- `git status` showed many modified and untracked files across backend, frontend, infrastructure, datasets, scripts, and documentation. `docs/RAILFROST_3_2_IMPLEMENTATION_PLAN.md` did not exist before this task.
- An oddly named untracked root entry beginning `s -ExecutionPolicy RemoteSigned)...` appears in status. Treat it as pre-existing user data and investigate before any cleanup; do not remove it as part of implementation.
- Only `.env.example` was found at repository root; no root `.env*` secret-bearing file was listed. No environment values were read. `.gitignore` excludes `.env`, local AWS state, build outputs, and selected local parameter files.

### Conflicting maturity/deployment claims

The local record is inconsistent and must not be used as live AWS proof:

- `README.md` says V2 is live and V3 locally built/pending approval.
- `MASTER_PROGRESS.md` describes V2/V3 components as deployed and AWS-verified, while other sections describe later changes as local-only.
- `docs/ARCHITECTURE.md` and `docs/DEPLOYMENT_READINESS.md` describe the stack as not deployed; `docs/DEPLOYMENT.md` also says deployment has not occurred.
- `docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md` and `aws-baseline/live-stack.json` claim a `railfrost-demo` stack in `ap-south-1` reached `UPDATE_COMPLETE` on 2026-12-17; local snapshots record stack resources and endpoints. These are repository files, not a current AWS inspection. Their drift status is not checked and the snapshot may be stale.

Accordingly, the current deployed resource state, quotas, permissions, account/region configuration, and actual cost exposure are **unverified in this task**. No AWS APIs or production endpoints were invoked.

## 4. Current Implementation vs. 3.2 Target

| Area                  | Observed local implementation                                                                                                                                                                                                                       | 3.2 target / gap                                                                                                                                                                                                                                                                                                                                                                                                       |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Data and provenance   | `demo-corridor-v1` and `demo-corridor-v2` contain synthetic stations, schedules, baselines, passenger cohorts, and incident templates. Provenance/freshness helpers exist.                                                                          | Ingest actual HMRL static GTFS only after validating feed contents and current license/reuse/attribution terms. Preserve source IDs, external IDs, received/observed times, freshness, schema version, content hash, and raw evidence reference. Display schedule-only mode.                                                                                                                                           |
| Realtime status       | No GTFS-RT or authorized rail feed adapter was found. Existing scenario/simulation state must not be interpreted as live running status.                                                                                                            | Rail running status is `UNAVAILABLE` unless an authorized realtime source is configured and fresh. Never infer on-time from absent updates or treat static schedules as live observations.                                                                                                                                                                                                                             |
| Domain identity       | `ScheduledService`, `TimetableStop`, `TrainRun`, and synthetic hard-coded network data exist.                                                                                                                                                       | Introduce distinct schedule, trip, service-date instance, stop-time, vehicle/trainset, passenger itinerary, and journey-leg concepts. A trip instance is canonical for one service-date departure and shared by passengers on board; legs identify board/alight stops and stop sequences.                                                                                                                              |
| Connection analysis   | Existing FOGBRIDGE and passenger advisory logic provide deterministic transfer assessment for current scenario contracts.                                                                                                                           | Evaluate predicted arrival, next departure, minimum transfer, timezone, platform, walking path, source freshness, and uncertainty. Unknown or stale inputs remain unknown/review states.                                                                                                                                                                                                                               |
| Autonomous processing | Scenario/event worker, simulation controller, idempotency, state versioning, DLQ handling, and five engines exist. Current autonomous start path selects an initial incident template from a fixed catalogue; Bedrock/SageMaker capabilities exist. | Trigger from actual source observations and audited operator reports; compare changes with versioned canonical state; dynamically compose affected candidates; run FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE and persist each outcome, evidence, version, status, and explicit `NOT_APPLICABLE` reason. Deterministic rules remain authoritative; AI is optional investigator/explainer only. |
| Passenger identity    | Passenger Cognito pool/group and `PASSENGER#<sub>` keying exist. Code-based join is still exposed and used by the UI.                                                                                                                               | Persist journeys under Cognito `sub`; remove every passenger journey access-code generator, hash/index, API, contract, fixture, UI, and active-document reference. Preserve operator auth code until its separate migration is tested.                                                                                                                                                                                 |
| Product UI            | React/TypeScript SPA has five view modes and existing passenger/operations/network/AI/simulation components.                                                                                                                                        | Exactly two experiences: unified railway team dashboard and separate mobile-first passenger journey app. Team interface is read-only for demo; show source mode/freshness, five-engine outcomes, event timeline, impact, alternatives, source health, approvals, and unknown/stale/unavailable/error states.                                                                                                           |
| Authentication        | Separate passenger/operator pools and role groups are in the SAM template; operator one-time code flow and passenger pool are present.                                                                                                              | Require admin-provisioned team identities, MFA, and RBAC; passengers use individual Cognito accounts. Demo identities must be isolated from real private records and mutation/approval APIs. Current template does not visibly configure mandatory MFA; verify before designing the migration.                                                                                                                         |
| Cloud foundation      | SAM template describes API Gateway, Lambda, EventBridge, SQS/DLQ, DynamoDB, S3, CloudWatch, Cognito, and optional/conditional ML-related resources.                                                                                                 | Reuse existing foundation where verified. Avoid replacements/removals and avoid Step Functions, AgentCore, Neptune, MSK, or EKS absent an approved blocker/cost review. Add only the minimum source/event/evidence capacity needed.                                                                                                                                                                                    |

## 5. Data Source Availability and Authorization

| Source                      | Local availability                                                                                                  | Authorization/terms status                                                                                                                                  | Planned treatment                                                                                                                                                                 |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| HMRL static GTFS            | No feed, source adapter, URL, or credentials found in repository.                                                   | Not established. Obtain and document source ownership, current reuse terms, attribution, update cadence, and permission before ingestion or redistribution. | First real-data adapter after approval; validate ZIP/CSV schemas, referential integrity, dates, timezone, IDs, stop sequences, and content hash. Never present it as live status. |
| OSM geography               | No OSM import/provider adapter or local OSM extract found.                                                          | Not established. Provider policy, rate limits, attribution, and permitted caching are unknown.                                                              | Separate optional geography adapter; comply with selected provider and attribution requirements. Do not scrape public infrastructure indiscriminately.                            |
| IMD weather                 | No configured IMD adapter or credentials found.                                                                     | No API access evidence or credentials found.                                                                                                                | Defer until a valid API contract and securely provisioned credentials exist. Missing weather remains unavailable/unknown.                                                         |
| GTFS-Realtime / CRIS / NTES | No adapter or authorized feed found. Current docs explicitly prohibit scraping/probing restricted railway services. | No authorization evidence.                                                                                                                                  | Do not connect or scrape. Running status remains `UNAVAILABLE` until a specifically authorized feed/API is documented, configured, and validated.                                 |
| Current datasets            | Both checked-in corridor datasets are explicitly marked synthetic/demo.                                             | Available for isolated automated tests only under the 3.2 policy.                                                                                           | Do not route these fixtures through deployed runtime paths or use them as evidence of real operations. Retain only for appropriately isolated tests/docs.                         |

No external source was contacted during this planning task. Authorization gaps are open blockers, not implied permissions.

## 6. Proposed Change Surface

The following paths are likely owners based on current code; exact edits and additions depend on the complete locked spec and approved feed contract.

### Backend and data model

- `backend/src/railfrost/network/models.py`, `network/timetable_engine.py`, `network/conflict_engine.py`: replace synthetic default topology assumptions in production paths; add canonical schedule/trip-instance/stop-time/vehicle/journey-leg entities and deterministic connection feasibility.
- `backend/src/railfrost/schemas/`, `domain/`, and `provenance/`: versioned feed/event/journey contracts, source provenance, freshness and uncertainty validation, and migration-safe identifiers.
- New source adapter package under `backend/src/railfrost/` for HMRL GTFS parsing/validation and later separately gated OSM/IMD/realtime adapters. Keep parsing isolated from API/runtime control paths.
- `backend/src/railfrost/repositories/s3_fixtures.py`, `repositories/dynamo_keys.py`, `repositories/dynamo_repo.py`, `repositories/simulation_repo.py`: persist canonical versioned network state, raw-evidence references, journey-leg records under Cognito `sub`, idempotency/version guards, and remove passenger-code index behavior without deleting unrelated operator auth code.
- `backend/src/railfrost/api/lambda_handler.py`, `events/contracts.py`, `events/publisher.py`, `events/worker_handler.py`, `events/simulation_controller.py`: source intake, audited operator reports, event envelopes, dynamic affected-entity processing, five persisted engine outcomes and unavailable/not-applicable statuses, passenger journey reads/updates, and removal of passenger-code routes.
- `backend/src/railfrost/ai/` and `backend/src/railfrost/ml/`: put Bedrock/SageMaker behind optional interfaces/config checks; preserve deterministic fallback and ensure outages do not block deterministic processing.

### Frontend

- `frontend/src/app/App.tsx`: consolidate five view modes into the two requested product experiences and keep team demo read-only.
- `frontend/src/api/client.ts`, `api/contracts.ts`, `api/errorMessages.ts`: source, canonical-trip, journey, freshness, alternatives, auth, and unavailable-state contracts; remove passenger code API types and error handling.
- `frontend/src/pages/OperationsCommandPage.tsx`, `NetworkControlBoard.tsx`, `AiIntelligencePage.tsx`, `SimulationStudioPage.tsx`, and existing engine panels: compose the required unified team dashboard and demote/remove template-driven simulation as a normal autonomous workflow.
- `frontend/src/pages/PassengerMobilePage.tsx`, `components/PassengerAuthCard.tsx`, `components/CognitoAuthCard.tsx`: account-scoped journey search/details, immutable passenger itinerary choice, connection margin, alternatives, facilities/accessibility, notifications, and empty/stale/unknown/unavailable/error states.
- `frontend/tests/`: update contract, component, auth, accessibility, and journey-flow coverage; remove code-based passenger fixtures.

### Infrastructure and configuration

- `infrastructure/template.yaml`, `infrastructure/parameters/*.json`, `backend/src/requirements.txt`, and possibly `backend/pyproject.toml`: only approved adapter/runtime configuration, IAM, event triggers, API routes, and permissions. Avoid resource replacement, destructive data migration, production Cognito changes, or unreviewed new services.
- `datasets/`: do not add a real feed until its terms, provenance, and storage/distribution rules are cleared. Any automated test feed belongs only in isolated test fixtures and must be named as test data.
- `scripts/`: add deterministic local feed validation/import tooling only if repository conventions require it; do not upload datasets or invoke AWS from this planning scope.

### Documentation and active references

- Update `README.md`, `MASTER_PROGRESS.md`, `docs/ARCHITECTURE.md`, `API_CONTRACTS.md`, `DATA_PROVENANCE.md`, `DATA_HANDLING.md`, `SECURITY_REVIEW.md`, `TESTING.md`, deployment/resource/cost docs, demo docs, and relevant `docs/ADR/` records after behavior is implemented and verified.
- Remove active passenger Journey Access Code references from docs/contracts/UI/fixtures. Preserve references to the unrelated operator authentication code where still accurate.
- Reconcile deployment claims using fresh approved evidence; do not rewrite historical snapshots as if they were current.

## 7. Dependency Order and Gates

1. **Recover the controlling spec and freeze scope.** Obtain/read the complete locked 3.2 specification and reconcile any differences from the prompt excerpt. No implementation can be declared spec-compliant before this gate.
2. **Authorize and validate source inputs.** Obtain HMRL feed, terms, attribution, ownership, cadence, and permitted storage/redistribution. Decide safe update frequency and data retention. No feed means no runtime ingest implementation beyond parser scaffolding/tests.
3. **Define versioned canonical contracts.** Agree IDs, service date/timezone semantics, stop sequence semantics, source envelope, content hash, raw evidence reference, freshness/uncertainty, and schema evolution before persistence/API work.
4. **Build static GTFS ingestion and schedule-only presentation.** Validate feeds locally, persist versioned canonical data, and prove no schedule-only data is described as real-time.
5. **Add authenticated observations and deterministic processing.** Establish event idempotency/order/state-version rules; source-backed observation or audited operator report triggers impact expansion and candidate composition. Execute and persist all five engine outcomes, including `NOT_APPLICABLE` reasons.
6. **Migrate passenger itinerary persistence.** Store selected canonical trip instances/journey legs under `sub`; remove passenger code mechanisms across backend, tests, UI, and active docs. Keep legacy records non-destructively until an approved retention/migration decision. Test tenant isolation and code removal before any auth rollout.
7. **Consolidate UI and auth controls.** Implement the two product experiences, read-only team demo, MFA/RBAC and isolated demo identity policy. Any deployed Cognito change requires a separately approved, tested migration.
8. **Review additive infrastructure and cost/region limits.** Compare current SAM template with the actual AWS stack only after explicit approval for read-only inspection; produce a change set before any deploy approval. Confirm service availability, quotas, IAM scope, polling, retention, cost and rollback.
9. **Run local verification, then staged end-to-end proof only with authorization.** Do not conflate local mocks/build success with live AWS or real-feed verification.

## 8. AWS Resource Impact and Operational Boundaries

### Existing template foundation

The current SAM template includes or describes a DynamoDB table, private versioned S3 bucket, API Gateway HTTP API, command/worker/simulation Lambda functions, EventBridge bus/rule, SQS processing and simulation queues plus DLQ, Cognito operator and passenger pools/clients, IAM roles/policies, CloudWatch log groups/alarms/dashboard, and conditional SageMaker resources. Bedrock permissions/model identifiers and SageMaker endpoint/model configuration are also present in the current template/docs. The local parameter/docs target `ap-south-1` (Mumbai), but live region/configuration was not checked.

### Likely impact to review, not execute

- Reuse existing API, event, queue, table, evidence bucket, auth pools, logging, and alert foundation if actual resource state and IAM support it.
- Likely additive code/config/API changes: source-ingestion and provenance paths, event schemas/routing, DynamoDB entity/key patterns and indexes only if required by query patterns, source/evidence references in S3, metrics/alarms, and secure configuration for authorized feed access.
- A separate scheduled ingestion Lambda/queue or other AWS resource may be justified by feed cadence, retry/isolation, or payload limits. Prefer existing resources where safe; quantify cost and IAM impact before proposing it. No Step Functions, AgentCore, Neptune, MSK, or EKS by default.
- Do not remove/replace existing Cognito pools, IAM roles, queues, Lambda functions, DynamoDB tables, or S3 buckets. Any schema migration must be additive, versioned, replayable, and separately reviewed.
- Existing cost documents describe older simulation/Bedrock/SageMaker assumptions. Recalculate for actual source polling, feed size, S3 versioning/retention, DynamoDB evidence writes, queue traffic, logs/metrics, and any model use. No quota, pricing, or spend estimate was verified live for this plan.
- No production resource invocation, AWS deployment, dataset upload, IAM/Cognito mutation, or cost-increasing action occurred. Future deployment and any production identity change require explicit approval.

## 9. Security, Privacy, and Safety Risks

| Risk                                      | Current evidence / impact                                                                                                                 | Required control before release                                                                                                                                                               |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Unlicensed or unauthorized source data    | No HMRL/OSM/IMD/realtime source authorization was found.                                                                                  | Written terms/permission, attribution, provider limits, data retention and redistribution review; keep unavailable sources disabled.                                                          |
| Synthetic/live data confusion             | Current datasets and hard-coded network are synthetic; several existing pages/docs use demo/simulation language.                          | Distinct `SCHEDULE_ONLY`, `DEMO`, and `UNAVAILABLE` states; no fake operational values in deployed runtime; source/mode labels and UI tests.                                                  |
| Passenger identity and privacy            | PII filtering exists, passenger journeys already use `PASSENGER#<sub>`, but code-based join remains and is not the target identity model. | Enforce ownership from verified Cognito `sub`, least-privilege endpoints, no PNR/contact/GPS collection, remove all passenger code paths/references, test cross-user denial.                  |
| Authentication/migration                  | Separate pools and groups exist in template; mandatory MFA is not visible in the reviewed operator-pool definition.                       | Verify actual pool settings only when authorized; enforce team MFA/RBAC and isolated demo group/pool; stage and test auth migration without deleting/replacing existing pools.                |
| AI overreach                              | Current Bedrock director and SageMaker inference are in code/template; templates and AI are part of existing simulation.                  | Optional bounded read/query/evaluation only; deterministic constraints own decisions; no self-approval, invented facts, or railway commands; LLM outage cannot stop deterministic processing. |
| Event replay/order and evidence integrity | Idempotency, state versioning, outbox/DLQ patterns already exist, but new source/event types expand the trust boundary.                   | Signed/validated source provenance, content hashes, idempotency, sequence/version checks, correlated evidence, explicit DLQ handling and immutable audit records.                             |
| Demo credentials/secrets                  | `.gitignore` excludes common local env files; this task did not inspect secret values or run a publishable-source secret scan.            | Run targeted secret scan before release without printing values; rotate any exposed shared demo credentials; never ship demo passwords in source/docs/frontend variables/logs.                |
| AWS IAM/cost/region assumptions           | Existing docs contain specific `ap-south-1`, Bedrock model/ARN, quotas and cost claims; no live inspection performed.                     | Validate service/region/quota and least privilege before proposing deployment; use feature/config gates and cost review; no production mutation without approval.                             |

## 10. Verification Strategy

### Local test matrix to add/update

- GTFS ingestion: valid and invalid archives; schema/encoding; unique IDs and foreign-key references; service calendars/exceptions; timezone and times beyond midnight; ordered stop sequences; deterministic normalization; attribution and hash/provenance.
- Identity/domain: one canonical trip instance per service/date departure; multiple passengers share the instance; journey legs use canonical IDs and board/alight stop IDs/sequences; service-date and timezone boundaries.
- Connections: predicted arrival + next departure - minimum transfer; platform changes, walking path, timezone, stale/missing inputs, uncertainty bounds, and unknown outcomes.
- Source state: static schedule remains schedule-only; no realtime feed reports `UNAVAILABLE`; stale/missing feed cannot imply on-time; provenance and raw evidence references survive persistence.
- Autonomous pipeline: observation -> versioned network diff -> affected network/passenger graph -> dynamic candidate composition -> all five engines in order; record `NOT_APPLICABLE` and evidence; deterministic fallback on AI outage; idempotency, replay, out-of-order versions, SQS retry and DLQ.
- Passenger security: Cognito `sub` isolation, journey create/read/update authorization, immutable itinerary choice unless passenger changes it, removed access-code APIs/index/generation, and preservation of unrelated operator-auth tests.
- Frontend: only two experiences; source freshness/status labels; unknown/stale/unavailable/error/empty states; mobile journey flow; no fabricated KPIs/charts; no silent itinerary replacement; demo read-only behavior.
- Infrastructure: SAM template contract/permissions, additive resource diff, no accidental stateful resource replacement, optional Bedrock/SageMaker disabled by default, and CORS/auth routes.

### Existing local validation commands documented in `docs/TESTING.md`

These commands are proposed gates; **they were not run for this planning task**. Existing docs report prior results of 131 backend tests, 26 frontend tests, and successful local builds, but those counts do not validate the current dirty tree or 3.2 changes.

```powershell
$env:PYTHONPATH = "backend/src"
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
.\.venv\Scripts\python.exe scripts/validate_phase1.py
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
git diff --check
```

Also run a targeted secret scan of publishable source, excluding vendor/build outputs, with findings redacted. Do not run deployment or live AWS tests as part of local verification.

### Release acceptance proof

The critical end-to-end acceptance proof is a genuine, authorized, source-backed observation through AWS event processing, all five recorded engine outcomes, evidence-backed connection analysis, and a persisted identity-scoped passenger update. A local fixture, unit test, build, old baseline snapshot, or synthetic simulation cannot substitute for that proof. It can only be attempted after authorization, confirmed source access, and an approved deployment/test environment.

## 11. Open Decisions and Blockers

1. Provide the complete locked product/build spec at the requested path or attach it so it can be read in full and this plan reconciled.
2. Obtain and validate HMRL GTFS source URL/files, feed terms, attribution, permission to persist/cache, update cadence, and any redistribution restrictions.
3. Confirm whether HMRL static GTFS represents the intended service/corridor and whether schedule records can be used without implying live operations.
4. Confirm any authorized OSM/IMD/realtime provider and credentials separately. Until confirmed, those adapters remain disabled and their statuses unavailable.
5. Resolve conflicting local deployment/maturity records through approved read-only AWS inspection before infrastructure changes; current snapshot files are not proof of present-day state.
6. Define passenger journey retention/migration for existing code-indexed records without destructive cleanup; preserve operator access-code authentication during the initial journey migration.
7. Decide whether current operator Cognito pool can meet mandatory MFA and RBAC without replacing or disrupting existing identities; no live Cognito change is authorized by this plan.
8. Re-estimate AWS costs, regional service support, and quotas using the selected ingestion cadence, storage policy, and model feature flags.

## 12. Planning Boundary

This deliverable records an implementation route only. It does not certify the complete locked spec was read (it was unavailable), does not certify current AWS state, does not claim source authorization or end-to-end integration, and does not authorize implementation actions that would mutate production. The only file created for this first task is this plan.
