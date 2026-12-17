# RAILFROST

**One winter fog disruption. Four coupled, deterministic intelligence engines. One freshness-aware AWS event pipeline.**

> [!IMPORTANT]
> **Deployment Status: No AWS deployment exists yet.**  
> This repository has completed local engineering through **Phase 1–5 (Foundation, Pure-Python Intelligence Engines, AWS Serverless Backend Adapters, Complete React/TypeScript 3-Mode Frontend, Security/FinOps Audit Docs, and AWS Console Deployment Preparation)**. **No AWS resources, IAM roles, S3 objects, Cognito users, Amplify apps, or live endpoints have been provisioned or accessed.** All corridor schedules, station capacities, and baseline counts in `datasets/demo-corridor-v1/` are strictly synthetic/demo fixtures (`DEMO_DATA` / `SIMULATED`).

---

## 1. Product Purpose & Architecture Overview

RAILFROST is a decision-support prototype built for winter fog disruption scenarios affecting passenger rail journeys and station support teams. It is **not** an official railway system, does **not** connect to NTES or CRIS, and does **not** generate signalling, dispatch, speed, train-control, or platform-allocation instructions.

### Core Intelligence Core + Alert Gate (Modular Monolith)
Four deterministic, pure-Python (`3.12`) engines plus a deterministic policy gate execute in fixed sequential order on an immutable `ScenarioContext`:

1. **FOGCAST** — Directed corridor delay propagation using configurable propagation factor, recovery allowance, dwell/turnaround constraints, and hard cap.
2. **FOGBRIDGE** — Transfer connection risk calculation (`remaining_transfer_minutes`, `buffer_after_minimum`, prototype bands `SAFE` / `TIGHT` / `AT_RISK` / `UNKNOWN`).
3. **PLATFORMFLOW** — Station-zone pressure estimation using baseline counts and configured capacities (`NORMAL` / `BUSY` / `HIGH` / `CRITICAL` / `UNKNOWN`). Missing or zero capacity always returns `UNKNOWN`.
4. **JOURNEYGUARD** — Accessibility-aware deterministic station routing (Dijkstra/A*) over walkable station nodes; excludes stairs and `UNKNOWN` lift/ramp edges when step-free preference is selected (`NO_KNOWN_STEP_FREE_ROUTE` / `UNKNOWN` rather than fabricating paths).
5. **Alert Gate** — Pure deterministic policy evaluator (`PASSENGER_INFO`, `REVIEW_REQUIRED`, `SUPPRESS`, or `UNKNOWN`) incorporating risk, data freshness (`FRESH` / `STALE` / `UNKNOWN`), provenance, and contradiction checks.

### Target AWS Architecture (`ap-south-1`, Future Deployment Only)
When explicitly approved in later phases, the production-target pipeline preserves:
- **Frontend**: React + TypeScript hosted on AWS Amplify Hosting (post-approval)
- **API Edge**: Amazon API Gateway HTTP API + Cognito JWT authorizer (`/v1/operator/*`)
- **Command & Async Bus**: Python 3.12 Command Lambda -> Amazon EventBridge custom bus (`ScenarioRequested`) -> Amazon SQS queue + DLQ (partial batch failure handling)
- **Worker Execution**: Python 3.12 Worker Lambda with **AWS Lambda Powertools for Python v3.x** (structured logging, SQS batch utilities, DynamoDB-backed idempotency)
- **Persistence & Storage**: Amazon DynamoDB single-table (`PAY_PER_REQUEST`, 7-day TTL on `expires_at` for ephemeral records), private versioned Amazon S3 (public access blocked, encrypted at rest)
- **Observability & Optional Fanout**: Amazon CloudWatch Logs/metrics/alarms (7-day log retention) and optional cost-gated Amazon SNS topic (in-app/operator fanout only; no SMS/WhatsApp)

---

## 2. Repository Layout

```text
RAILFROST/
  README.md
  LICENSE
  .gitignore
  .env.example
  docs/                  # Product brief, architecture, provenance, security/IAM/FinOps audits, Console deployment & learning guides
  frontend/              # React 18 + TypeScript 3-mode SPA, API/Cognito SRP client, CSS tokens & Vitest suite
  backend/               # Python 3.12 contracts, provenance, 5 engines, orchestrator, AWS Lambda/Powertools adapters & tests
  infrastructure/        # AWS SAM template, ap-south-1 parameter templates, least-privilege IAM documentation
  datasets/              # Versioned synthetic fixtures (demo-corridor-v1)
  scripts/               # Local offline validation helpers
  .github/workflows/     # Declarative CI workflow
```

---

## 3. Development Prerequisites & Detected Environment

Baseline tool versions verified on the local workstation:
- **Git**: `2.55.0.windows.3`
- **Python**: `3.12.10` (explicitly required; avoid `py` default `3.15.2`)
- **Node.js**: `v24.19.0`
- **npm**: `11.17.0`
- **AWS SAM CLI**: `1.174.1`

### Installed Environments & Build Toolchain Notes
- **Python Environment (`RAILFROST\.venv`)**: Python `3.12.10` with `railfrost==2.0.0`, `aws-lambda-powertools==3.42.1`, and `boto3==1.45.2` installed (`pytest` intentionally omitted; Python `unittest` used).
- **Frontend (`frontend/`)**: React `18.3.1`, TypeScript `5.9.3`, Vite `5.4.21`, Vitest `2.1.9`, and `amazon-cognito-identity-js==10.0.3` (`USER_SRP_AUTH`, `inMemoryStorageAdapter`). Configured with pure-WebAssembly `@rollup/wasm-node@4.71.1` via npm `overrides` so `vitest` and `vite build` run cleanly under Windows Application Control without altering OS policy.

---

## 4. Testing & Validation Instructions

### Complete Local Validation (Python `.venv`, Frontend & SAM — No Live AWS)

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
.\.venv\Scripts\python.exe scripts/validate_phase1.py
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
```

> [!NOTE]
> For AWS Console deployment preparation, see [DEPLOYMENT_READINESS.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/DEPLOYMENT_READINESS.md), [COST_ESTIMATE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/COST_ESTIMATE.md), [AWS_CONSOLE_DEPLOYMENT_GUIDE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/AWS_CONSOLE_DEPLOYMENT_GUIDE.md), [FINAL_AWS_DEPLOYMENT_APPROVAL.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md), and [RAILFROST_ENGINEERING_LEARNING_GUIDE.md](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/docs/RAILFROST_ENGINEERING_LEARNING_GUIDE.md).

---

## 5. Non-Negotiable Data & Safety Rules

- **No live railway scraping**: Never scrape NTES/CRIS or probe private railway endpoints.
- **No fabricated certainty**: Unknown station capacities, unknown baseline counts, and unknown lift/ramp availability must remain `UNKNOWN`.
- **No PII**: Never collect names, phone numbers, PNRs/ticket numbers, exact GPS tracking, or disability diagnoses.
- **Provenance everywhere**: Every API response and engine output carries `data_mode`, `dataset_version`, `engine_bundle_version`, `generated_at` (UTC ISO-8601), `input_hash`, `freshness_status`, and `limitations`.
