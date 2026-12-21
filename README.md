# RAILFROST

**One winter fog disruption. Five deterministic pure-Python decision-support modules. One freshness-aware AWS serverless pipeline.**

## Demo Video

Watch the complete 3-minute RAILFROST project walkthrough:

[![RAILFROST — AWS Project Demonstration](https://img.youtube.com/vi/ImGTCiWC6z8/maxresdefault.jpg)](https://youtu.be/ImGTCiWC6z8)

▶ **[Watch RAILFROST on YouTube](https://youtu.be/ImGTCiWC6z8)**

**Live Demo:** https://production.d30gviqwdgrf16.amplifyapp.com/

## Judge Quick Start

- **Production Demo:** https://production.d30gviqwdgrf16.amplifyapp.com/
- **Public Read-Only Preview:** https://production.d30gviqwdgrf16.amplifyapp.com/judge
- **Judge Workspace:** https://production.d30gviqwdgrf16.amplifyapp.com/judge/workspace
- **Repository:** https://github.com/NAENSTUDIOS/RAILFROST
- **Architecture:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Demo Guide:** [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md)

Start at `/judge` for a public, read-only synthetic preview. To open the Judge Workspace from a checkout:

```powershell
git clone https://github.com/NAENSTUDIOS/RAILFROST.git
cd RAILFROST
.\.venv\Scripts\python.exe scripts\request_judge_access.py
```

The CLI opens `/judge/workspace` in your browser. Register with an email address, verify it, and sign in there; the browser handles Judge authentication and the Judge API session. Scenarios and history are private to that judge identity and use bounded deterministic processing. The Judge Workspace does not grant operator permissions and the CLI does not issue Command Center access codes. The production routes require a separately approved deployment and have not been live-verified in this repository state.

The separate maintainer-only Command Center still requires a valid, temporary one-time access code. Judges may request one privately from the project maintainer when needed, but must **not** run AWS access-code issuance commands or attempt to generate a code themselves.

> [!IMPORTANT]
> **Deployment status:** The production demo link above is the existing entry point. The public Judge Preview and self-service Judge Workspace implementation are source additions; the separate `railfrost-judge-prod` SAM template is not deployed or live-verified. Deployment uses the plan-first GitHub Actions OIDC workflow and requires the OIDC role, repository variables, and protected `production` environment described in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

> **GitHub Actions deployment:** After the workflow is merged to the default branch, its default run only creates an unexecuted Judge change set. AWS OIDC setup, the protected production environment, required repository variables, review, execution, and Amplify publication are documented in [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).
> **Synthetic Data & Non-Railway Notice:** Corridor stations (`DEMO-STN-01`–`06`), train services (`DEMO-SVC-101`, `201`, `901`), capacities, and occupancy baselines in [`datasets/demo-corridor-v1/`](datasets/demo-corridor-v1/README.md) are **strictly synthetic (`DEMO_DATA` / `SIMULATED`)**. RAILFROST is **not** affiliated with Indian Railways, NTES, or CRIS, and never emits signalling, dispatch, speed, or platform-allocation commands.

---

## Architecture Overview

```mermaid
flowchart TD
    UI["React 18 + TypeScript SPA (Amplify Hosting target)"]
    COG["Operator Cognito (CUSTOM_AUTH one-time code)"]
    JUDGE["Dedicated Judge Cognito (verified email, SRP, judge-only group)"]
    APIGW["API Gateway HTTP API ($default, throttled, IP-free logs)"]
    CMD["Command Lambda (Python 3.12 / arm64)"]
    EB["EventBridge Custom Bus + ScenarioRequestedRule"]
    SQS["SQS Queues (Scenario: 120s vis / max 5; Cycle: 540s vis / max 5)"]
    DLQ["Shared SQS Dead-Letter Queue (7d retention)"]
    WKR["Worker Lambda (Python 3.12 / arm64 + Powertools v3.42.1)"]
    ENG["Coupled Pure-Python Core: FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE"]
    DDB["DynamoDB Single Table (PAY_PER_REQUEST, 7d TTL)"]
    S3["Private S3 Fixtures Bucket (TLS-only, AES256, Versioned)"]
    CW["CloudWatch (3 LogGroups 7d, 4 Alarms, RAILFROST-Operations-Dashboard)"]

    UI -->|"Operator JWT: /v1/scenarios, /v1/operator/*"| APIGW
    UI -->|"Private access-code redemption via CUSTOM_AUTH"| COG
    UI -->|"Judge JWT: owner-scoped /v1/judge/*"| JUDGE
    COG -.->|"JWT authorizer validation"| APIGW
    JUDGE -.->|"Separate Judge JWT authorizer"| APIGW
    APIGW --> CMD
    CMD -->|"META + INDEX#SCENARIOS + API Idempotency"| DDB
    CMD -->|"Prefix GetObject (demo-corridor-v1/*)"| S3
    CMD -->|"PutEvents + Entry Check"| EB
    EB -->|"Target Delivery"| SQS
    EB -.->|"DeadLetterConfig after RetryPolicy"| DLQ
    SQS -->|"BatchSize=5, ReportBatchItemFailures"| WKR
    SQS -->|"After 5 Failed Receives"| DLQ
    DLQ -->|"ScenarioDlqTrigger (Archive + TERMINAL FAILED)"| WKR
    WKR -->|"Idempotency Lock + State Transitions"| DDB
    WKR -->|"Strict S3 Fixture Load"| S3
    WKR --> ENG
    ENG --> WKR
    WKR -->|"5 ENGINE#* + RESULT#SUMMARY + COMPLETE"| DDB
    APIGW --> CW
    CMD --> CW
    WKR --> CW
```

### Intelligence Pipeline Execution Order

| Order | Module | Responsibility | Key Safety Rule |
| :---: | :--- | :--- | :--- |
| 1 | **FOGCAST** | Directed corridor delay propagation along affected service legs (`0.85` factor, `4.0m` recovery, `240m` cap, `2m` min dwell) | Never invents cross-service propagation; absent/ambiguous seed leg returns `UNKNOWN`. |
| 2 | **FOGBRIDGE** | Transfer buffer arithmetic (`SAFE >= 15m`, `TIGHT 0..14.99m`, `AT_RISK < 0m`, `UNKNOWN`) | Ambiguous or disconnected arrival legs return `UNKNOWN`. |
| 3 | **PLATFORMFLOW** | Time-bucket station-zone occupancy (`15m` window) and pressure bands (`NORMAL`, `BUSY`, `HIGH`, `CRITICAL`, `UNKNOWN`) | Missing, zero, or invalid capacity/baseline/group size/exits returns `UNKNOWN` with `pressure_ratio: null`. |
| 4 | **JOURNEYGUARD** | Deterministic Dijkstra accessible station routing (`step_free_required` & crowd preference penalties) | Accessibility strictly overrides crowd preference; `UNKNOWN` lifts/ramps are excluded (`NO_KNOWN_STEP_FREE_ROUTE`). |
| 5 | **Alert Gate** | Locked 6-priority passenger-information eligibility policy (`PASSENGER_INFO`, `REVIEW_REQUIRED`, `SUPPRESS`, `UNKNOWN`) | Policy-only (`NOT_DISPATCHED_POLICY_ONLY`, `delivered: false`); suppresses `STALE` telemetry and never routes over unverified facilities. |

---

## Verification & Maturity Matrix

Statuses follow strict truthfulness classification across [`MASTER_PROGRESS.md`](MASTER_PROGRESS.md):

| Capability Area | `DESIGNED` | `IMPLEMENTED` | `LOCALLY TESTED` | `DEPLOYED TO AWS` | `AWS-VERIFIED` | Evidence Reference |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| Domain Schemas, Canonical Hash, Freshness, PII Guard | Yes | Yes | Yes | No | No | [`docs/DATA_HANDLING.md`](docs/DATA_HANDLING.md) |
| Five Pure-Python Engines + Orchestrator | Yes | Yes | Yes | No | No | [`docs/ENGINE_DESIGN.md`](docs/ENGINE_DESIGN.md) |
| Command & Worker Lambdas + Powertools Idempotency | Yes | Yes | Yes *(mocks & Stubber)* | No | No | [`docs/RELIABILITY.md`](docs/RELIABILITY.md) |
| SAM Infrastructure (`template.yaml`, `ap-south-1`) | Yes | Yes | Yes *(`sam validate --lint`, `sam build`)* | No | No | [`docs/AWS_SERVICES.md`](docs/AWS_SERVICES.md) |
| React 18 TypeScript SPA: public preview, restricted Judge Workspace, operator & passenger clients | Yes | Yes | Yes *(35 Vitest, typecheck, Vite build)* | No | No | [`docs/TESTING.md`](docs/TESTING.md) |

---

## Repository Navigation

| Document / Path | Purpose |
| :--- | :--- |
| [`CHANGELOG.md`](CHANGELOG.md) | Chronological milestone history from Phase 1 through publication readiness |
| [`MASTER_PROGRESS.md`](MASTER_PROGRESS.md) | Component-by-component 5-stage readiness & evidence ledger |
| [`SECURITY.md`](SECURITY.md) | Security disclosure policy, PII protections, and key controls |
| [`docs/PROJECT_CHARTER.md`](docs/PROJECT_CHARTER.md) | Thesis, target users, hard prohibitions, and scope lock |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Target AWS architecture, single-table DynamoDB schema, and modular core boundaries |
| [`docs/AWS_SERVICES.md`](docs/AWS_SERVICES.md) | Service-by-service AWS specification (`ap-south-1`) and pre-deployment status |
| [`docs/EVENT_FLOW.md`](docs/EVENT_FLOW.md) | Sequence diagrams for async intake, SQS retries, shared DLQ, replay, and recovery |
| [`docs/ENGINE_DESIGN.md`](docs/ENGINE_DESIGN.md) | Detailed input/output, formula, threshold, error, and limitation specs for all 5 engines |
| [`docs/SECURITY.md`](docs/SECURITY.md) / [`docs/IAM_PERMISSION_MATRIX.md`](docs/IAM_PERMISSION_MATRIX.md) | Security architecture and least-privilege IAM permissions (`CAPABILITY_NAMED_IAM`) |
| [`docs/DATA_HANDLING.md`](docs/DATA_HANDLING.md) | Synthetic `demo-corridor-v1` policy, 7 provenance fields, freshness, `UNKNOWN`, and PII guards |
| [`docs/RELIABILITY.md`](docs/RELIABILITY.md) | At-least-once semantics, Powertools v3.42.1 idempotency, conditional DynamoDB transitions, DLQ design |
| [`docs/COST_MODEL.md`](docs/COST_MODEL.md) / [`docs/COST_ESTIMATE.md`](docs/COST_ESTIMATE.md) | Verified `ap-south-1` FinOps model across 1-week and 30-day usage bands + 18% GST |
| [`docs/TESTING.md`](docs/TESTING.md) | Full test inventory, exact command output, and AWS-live test gaps |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) / [`docs/AWS_CONSOLE_DEPLOYMENT_GUIDE.md`](docs/AWS_CONSOLE_DEPLOYMENT_GUIDE.md) | Step-by-step staging, S3 fixture upload, Cognito setup, Amplify Hosting, and CORS cutover |
| [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) / [`docs/TEARDOWN.md`](docs/TEARDOWN.md) | Alarm triage, controlled operator actions, rollback, and zero-cost cleanup |
| [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md) / [`docs/HACKATHON_SUBMISSION.md`](docs/HACKATHON_SUBMISSION.md) | Judge walkthrough (`2:30–2:45`), truthfulness safeguards, and submission dossier |
| [`docs/ADR/`](docs/ADR/README.md) | Architectural Decision Records explaining key trade-offs |
| [`docs/evidence/README.md`](docs/evidence/README.md) | Live AWS evidence capture checklist and screenshot redaction rules |
| [`docs/AI_DISCLOSURE.md`](docs/AI_DISCLOSURE.md) | Transparent record of AI tools, test scope, and pending human review |

---

## Local Verification & Prerequisites

### Prerequisites
- Python **3.12.10** (`RAILFROST\.venv` with `aws-lambda-powertools==3.42.1` and `boto3==1.45.2`)
- Node.js `v24.19.0`, npm `11.17.0` (`frontend/` uses `@rollup/wasm-node@4.71.1` for Rollup compatibility under Windows Application Control without altering OS security policy)
- AWS SAM CLI `1.174.1` (for local `sam validate` / `sam build`)

### Run Verified Local Checks (Zero AWS Calls)

```powershell
# Backend tests (218 pytest cases (including 9 worker notification regression tests): 5 engines, contracts, Botocore Stubber, Powertools idempotency, worker/API, v3/3.1 fault-injection)
$env:PYTHONPATH = "backend/src"
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
.\.venv\Scripts\python.exe scripts/validate_phase1.py

# Frontend typecheck, Vitest suite (32 tests), and production bundle
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build

# AWS SAM local lint & build (does NOT deploy)
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
```

Latest observed results: **`131/131`** Python tests OK (`unittest`), `validate_phase1.py` Exit `0`, frontend `typecheck` Exit `0`, Vitest **`26/26`** passed across `5` suites, Vite production build Exit `0`, `sam validate --lint` Exit `0`, and `sam build` succeeded. Full logs and test scopes are documented in [`docs/TESTING.md`](docs/TESTING.md) and [`MASTER_PROGRESS.md`](MASTER_PROGRESS.md).

---

## Non-Negotiable Safety Boundaries

- **No live railway scraping:** Never scrapes NTES/CRIS or probes external railway endpoints.
- **No fabricated certainty:** Unknown capacities, baselines, and lift/ramp statuses remain `UNKNOWN`.
- **No PII or medical diagnoses:** Rejects `27` forbidden keys and `15` token substrings across inputs, events, and logs.
- **No signalling or dispatch authority:** Alert Gate emits `NOT_DISPATCHED_POLICY_ONLY` (`delivered: false`); optional SNS remains disabled (`EnableSnsDispatch='false'`).

Licensed under the [MIT License](LICENSE) (`NAENSTUDIOS`).

---

## Final Hackathon Release (v3.2 — Enterprise UI/UX & Production Sign-Off)

* **Live Production App:** `https://production.d30gviqwdgrf16.amplifyapp.com` (AWS Amplify, `ap-south-1`)
* **Live API Endpoint:** `https://zz4srbb37j.execute-api.ap-south-1.amazonaws.com` (CloudFormation stack `railfrost-demo`)
* **Two-Experience Architecture:** Enterprise Deep-Navy **Railway Team Command Center** (8 independent sections) + mobile-first **Passenger Portal** (5-tab bottom navigation, zero operator/AWS trace leakage).
* **Verified Correctness & Security:** `209/209` backend tests and `32/32` frontend tests passing; semantically verified station accessibility (`step_free: false` on stairs and `UNKNOWN` lifts, real `EDGE-*` IDs); live operator Cognito `CUSTOM_AUTH` isolation and passenger `SRP` isolation, plus DynamoDB idempotency, verified in `ap-south-1`.
* **Handover Docs:** See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md), and [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md).

### v3.2 Final Release Blocker Closure (Worker Notifications, Idempotency & Security)
- **Two Product Experiences:** Passenger Portal (Cognito passenger group, saved journeys & in-app notifications scoped strictly by JWT sub) and Operator Command Center (Cognito operator group, scenario submission, five-engine telemetry & audit).
- **Synthetic Data Policy:** All timetables, disruptions, and notifications are strictly SYNTHETIC (ESTIMATED_SIMULATION / advisory-only). No live railway feeds or autonomous controls exist.
- **Five-Engine & Worker Notification Flow:** Every scenario runs FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE (preserving explicit NOT_APPLICABLE, UNKNOWN, STALE, or REVIEW_REQUIRED states). After persisting scenario/engine results, worker_handler.py resolves intersecting saved journeys server-side via GetItem on PASSENGER_JOURNEY_INDEX (zero IAM/GSI changes) and calls persist_passenger_notifications_idempotent for eligible outcomes (PASSENGER_INFO, ACTIONABLE, STATUS_ONLY).
- **ALERT_GATE & Idempotency:** SUPPRESS never invokes notification persistence. REVIEW_REQUIRED remains distinct and withholds unapproved actionable guidance. Deterministic SHA-256 keys with ConditionExpression="attribute_not_exists(PK)" prevent duplicate alerts on SQS replay; persistence failures propagate as SQS batchItemFailures for safe retry.
- **Verification State:** Backend pytest: 218 passed (9 new notification/isolation/replay tests). Frontend: tsc --noEmit (0 errors), 32/32 Vitest passed, vite build succeeded (index-Dlb3iSkt.js, index-DltK_sIE.css). Production AWS (ap-south-1, railfrost-demo): API Gateway returns HTTP 401 for unauthenticated /v1/passenger/{services,notifications}; Amplify serves the current bundle.
- **Known Limitations:** No Playwright/Cypress browser E2E runner is installed; Scenarios A-E are verified via local integration tests. Notifications are in-app only (AVAILABLE_IN_PORTAL / IN_APP_ONLY).
