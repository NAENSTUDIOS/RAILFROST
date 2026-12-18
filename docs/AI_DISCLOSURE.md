# RAILFROST v2.0 / v3.0 — AI Tool Disclosure

This document records all AI tools used across planning, implementation, auditing, and documentation in accordance with WeMakeDevs Winter Hacks compliance requirements and founder engineering governance.

---

## 1. Recorded AI Tools & Scope of Assistance

| Tool | Phase / Scope of Assistance | Actual Outputs Produced | Human Review & Verification Status |
| :--- | :--- | :--- | :--- |
| **ChatGPT** | Pre-build architecture, product thesis, contract definition, security/FinOps review framework, and governance planning | Co-authored the *RAILFROST v2.0 Final Locked Master Engineering & Build Plan* and phase review specifications. | Architecture specification locked by Principal Architect / Founder on 17 December 2026 before repository initialization. |
| **Antigravity (Gemini 4 Hydrogen)** | Phase 1 foundation, Phase 1.5 fixes, Phase 2 deterministic engines, Phase 3A AWS backend, Phase 3B React/TypeScript frontend, Phase 4/5 audit & deployment readiness, and RAILFROST 3.0 local engineering upgrade | Generated local repository structure, contracts, `demo-corridor-v1` and `demo-corridor-v2` fixtures, 5 pure-Python modules (`FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, `Alert Gate`), orchestrator, v2 + v3 Lambda handlers (`api/lambda_handler.py`, `events/worker_handler.py`, `events/simulation_controller.py`), Cognito triggers (`CUSTOM_AUTH` + `PostConfirmation`), SageMaker GBDT artifact trainer/inference (`train_delay_forecaster.py`, `inference.py`), Bedrock `Converse` Open-Ended Scenario Director (`DYNAMIC_COMPOSED` + `SEED_TEMPLATE` schemas + deterministic fallback), `Start/Pause/Resume/Stop` lifecycle + operator code revocation, conditional memory applicability + `REJECTED_NO_GAIN` experiment tracking, 4-workspace React/TypeScript frontend (Passenger SRP/Forgot-Password + Command Center Code-Only + AI Intelligence + Simulation Studio), hardened SAM template (`infrastructure/template.yaml`), and FinOps cost model (`docs/COST_ESTIMATE.md`). | v2.0 stack `railfrost-demo` previously staged & verified on live AWS (`scn_432dc7cd7c664b26`); RAILFROST 3.0 upgrades remain **LOCAL / PRE-DEPLOYMENT ONLY** awaiting final Founder review. Zero AWS v3 resource mutations, zero Bedrock/SageMaker paid invocations, and zero Git commits/pushes executed. |

---

## 2. Verification & Truthfulness Policy

1. **No premature review claims:** AI-generated code, infrastructure definitions, tests, cost models, and runbooks must not be claimed "human-reviewed" or "production-verified" before the Founder inspects them and validates against live AWS post-approval.
2. **Actual automated checks run locally (pre-deployment):**
   - **Backend Python (`3.12.10` `.venv`):** `unittest` suite (`backend/tests`) and `scripts/validate_phase1.py` execute deterministic engine unit tests, schema/provenance checks, Powertools `3.42.1` idempotency tests, Botocore `Stubber` adapter checks, and local in-memory vertical-slice integration tests without calling any live AWS account. (`pytest` is intentionally omitted by project decision.)
   - **Frontend (`React 18` + `TypeScript` + `Vitest`):** `npm --prefix frontend run typecheck` (`tsc --noEmit`), `npm --prefix frontend run test` (`vitest run` using mocked `fetch`, mocked `CognitoOperatorAuthClient`, and mocked `CognitoPassengerAuthClient`), and `npm --prefix frontend run build` (`tsc -b && vite build` via `@rollup/wasm-node`). Note: `vite` + `vitest` use `@rollup/wasm-node` instead of `rollup.win32-x64-msvc.node` due to Windows Application Control policy without altering OS security policy.
   - **AWS SAM Local Checks:** `sam validate --lint --template-file infrastructure/template.yaml` and `sam build --template-file infrastructure/template.yaml`.
3. **Human accountability:** All AWS account access, Console deployment, S3 fixture uploads, Cognito user creation, billing threshold governance, and hackathon submissions remain exclusively under direct Founder control.
