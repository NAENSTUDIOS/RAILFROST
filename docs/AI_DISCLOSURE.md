# RAILFROST v2.0 — AI Tool Disclosure

This document records all AI tools used across planning, implementation, auditing, and documentation in accordance with WeMakeDevs Winter Hacks compliance requirements and founder engineering governance.

---

## 1. Recorded AI Tools & Scope of Assistance

| Tool | Phase / Scope of Assistance | Actual Outputs Produced | Human Review & Verification Status |
| :--- | :--- | :--- | :--- |
| **ChatGPT** | Pre-build architecture, product thesis, contract definition, security/FinOps review framework, and governance planning | Co-authored the *RAILFROST v2.0 Final Locked Master Engineering & Build Plan* and phase review specifications. | Architecture specification locked by Principal Architect / Founder on 17 December 2026 before repository initialization. |
| **Antigravity (Gemini 4 Hydrogen)** | Phase 1 foundation, Phase 1.5 fixes, Phase 2 deterministic engines, Phase 3A AWS backend, Phase 3B React/TypeScript frontend, Phase 4 audit documentation, and Phase 5 deployment/learning guides | Generated local repository structure, contracts, `demo-corridor-v1` fixtures, 5 pure-Python modules (`FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, `Alert Gate`), orchestrator, Phase 3A Lambda handlers (`api/lambda_handler.py`, `events/worker_handler.py`), DynamoDB/S3/EventBridge adapters, Powertools `3.42.1` idempotency, hardened SAM definition (`infrastructure/template.yaml`), React 18 + TypeScript 3-mode application with Cognito SRP auth and `@rollup/wasm-node` Windows build resolution, Phase 4 security/IAM/FinOps docs, and Phase 5 Console runbook & engineering learning guide. | Phase 1 and Phase 1.5 reviewed by Principal Architect. Phase 2 and Phase 3A accepted as local baseline. **Line-by-line human/Founder code review of Phase 3B frontend code/tests, template security tweak (`PreventUserExistenceErrors`), Phase 4 audit/FinOps docs, and Phase 5 deployment sheet remains pending ahead of deployment approval.** No Git commits created and no AWS resources deployed. |

---

## 2. Verification & Truthfulness Policy

1. **No premature review claims:** AI-generated code, infrastructure definitions, tests, cost models, and runbooks must not be claimed "human-reviewed" or "production-verified" before the Founder inspects them and validates against live AWS post-approval.
2. **Actual automated checks run locally (pre-deployment):**
   - **Backend Python (`3.12.10` `.venv`):** `unittest` suite (`backend/tests`) and `scripts/validate_phase1.py` execute deterministic engine unit tests, schema/provenance checks, Powertools `3.42.1` idempotency tests, Botocore `Stubber` adapter checks, and local in-memory vertical-slice integration tests without calling any live AWS account. (`pytest` is intentionally omitted by project decision.)
   - **Frontend (`React 18` + `TypeScript` + `Vitest`):** `npm --prefix frontend run typecheck` (`tsc --noEmit`), `npm --prefix frontend run test` (`vitest run` over `3` test files / `12` tests using mocked `fetch` and `CognitoOperatorAuthClient`), and `npm --prefix frontend run build` (`tsc -b && vite build` via `@rollup/wasm-node@4.71.1`). Note: `vite` + `vitest` use `@rollup/wasm-node` instead of `rollup.win32-x64-msvc.node` due to Windows Application Control policy without altering OS security policy.
   - **AWS SAM Local Checks:** `sam validate --lint --template-file infrastructure/template.yaml` and `sam build --template-file infrastructure/template.yaml`.
3. **Human accountability:** All AWS account access, Console deployment, S3 fixture uploads, Cognito user creation, billing threshold governance, and hackathon submissions remain exclusively under direct Founder control.
