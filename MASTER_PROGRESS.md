# RAILFROST v3.1 — Master Progress & Status Ledger

This ledger tracks every subsystem using strictly defined engineering status stages:

1. **`DESIGNED`** — Specified in architecture documents, contracts, or ADRs.
2. **`IMPLEMENTED`** — Code, infrastructure template, or UI written in the repository.
3. **`LOCALLY TESTED`** — Exercised offline via unit/contract/integration tests, Botocore Stubber, in-memory emulators, Vitest/Vite, or `sam build` (not live AWS).
4. **`DEPLOYED TO AWS`** — Provisioned in AWS `ap-south-1` via authorized SAM / CloudFormation / Amplify execution.
5. **`AWS-VERIFIED`** — Observed functioning end-to-end against live AWS endpoints, logs, metrics, and billing controls.

> [!IMPORTANT]
> **Live Baseline vs. v3.1 Release Candidate Boundary:** Stage 1 (`railfrost-demo` V3 core stack) and Stage 2 (`railfrost-demo-delay-forecast` SageMaker `rf-delay-gbdt-v3.0.1` `InService`) are deployed in `ap-south-1` (`UPDATE_COMPLETE`, `75` resources), with live Cycle 1 smoke run `sim_5e17873ce6f140d9` (`COMPLETED`). **RAILFROST 3.1** upgrades (atomic `state_version` lifecycle/outbox, durable resume, `SIMULATION_CYCLE_DLQ` classification & recovery, `demo-corridor-v2` 5-engine provenance fix, light-first 5-workspace UI, and redacted `journey_access_code`) are **`IMPLEMENTED` & `LOCALLY TESTED` ONLY — NOT YET `DEPLOYED TO AWS`** pending separate deployment approval.

> **Judge Workspace status (2026-12-20):** This early entry records the initial implementation, which routed Judge requests through shared Command resources. That design was superseded by the separate Judge stack described below; the shared-stack design is not the deployment target.

> **Judge Workspace isolated architecture update (2026-12-21):** `infrastructure/judge-template.yaml` defines the separate `railfrost-judge-prod` stack with its own Cognito pool/client/group/PostConfirmation trigger, HTTP API/JWT authorizer, API and Worker Lambdas/roles, DynamoDB table, EventBridge bus, SQS queue and DLQ. The GitHub Actions OIDC workflow in `.github/workflows/deploy-judge.yml` is implemented as plan-first: its default run validates/builds/packages and creates an unexecuted change set; separate `production` environment approvals gate backend execution and frontend publication. GitHub requires the workflow file on the default branch before it can be manually dispatched; this feature-branch change must be merged through normal review first. OIDC provider/role, repository variables, and environment protection must also be configured before running it. Latest backend suite: 230 passed; frontend suite: 35 passed; frontend typecheck and Vite build passed. SAM validation/build remain unverified because SAM CLI is unavailable in this session. No workflow run, deployment, Amplify publication, or live verification has occurred. Stage 3 is `Completed — waived by founder; not technically audited`.

---

## Subsystem Readiness Matrix

| Subsystem | Source Artifact(s) | `DESIGNED` | `IMPLEMENTED` | `LOCALLY TESTED` | `DEPLOYED TO AWS` | `AWS-VERIFIED` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Domain Contracts, Hash, Freshness & Quotas** | `backend/src/railfrost/domain/`, `provenance/`, `schemas/` | Yes | Yes | Yes *(131 Python tests + Phase1 check)* | Partial *(v3 Stage 2 live)* | Partial *(v3 Stage 2 live)* |
| **Synthetic Datasets (`v1` & `v2` 5 trains / 2 PF / 500 pax / 20 templates)** | `datasets/demo-corridor-v1/`, `datasets/demo-corridor-v2/` | Yes | Yes | Yes | Yes *(v1 & v2 in S3)* | Yes *(`sim_5e17873ce6f140d9`)* |
| **5 Coupled Deterministic Pure-Python Engines + Orchestrator** | `backend/src/railfrost/engines/`, `simulation/corridor_sim.py` | Yes | Yes | Yes *(`demo-corridor-v2` parity + canonical accessibility)* | Partial *(v3.1 fix local)* | Partial *(Stage 2 live)* |
| **Command API, Worker DLQ Classification (`SIMULATION_CYCLE_DLQ`) & Recovery** | `api/lambda_handler.py`, `events/worker_handler.py`, `repositories/` | Yes | Yes | Yes *(131 Python tests incl. fault-injection)* | Partial *(Stage 2 live)* | Partial *(Stage 2 live)* |
| **Dual Cognito Auth (Passenger SRP + Operator 128-bit OTP/Revocation)** | `auth/cognito_triggers.py`, `repositories/simulation_repo.py`, `scripts/issue_operator_access_code.py` | Yes | Yes | Yes *(auth isolation + revocation tests)* | Yes *(Stage 1 live)* | Yes *(Stage 3 operator auth)* |
| **Open-Ended Bedrock Scenario Director & Intelligence Memory** | `ai/bedrock_director.py`, `simulation/corridor_sim.py` | Yes | Yes | Yes *(`ThrottlingException` fallback `max_attempts=1`)* | Yes *(Stage 1 live)* | Partial *(account quota `Applied=0.0` in `ap-south-1`)* |
| **SageMaker Serverless Delay Forecaster (`rf-delay-gbdt-v3.0.1`)** | `ml/forecaster_client.py`, `ml/sagemaker_artifact/`, `scripts/train_delay_forecaster.py` | Yes | Yes | Yes *(5-train batch + error bounds)* | Yes *(InService `2048 MB`)* | Yes *(`sim_5e17873ce6f140d9`)* |
| **Autonomous Simulation Controller, Outbox Dispatch & Durable Resume** | `events/simulation_controller.py`, `repositories/simulation_repo.py` | Yes | Yes | Yes *(7-class fault-injection + ordering)* | Partial *(3.1 outbox local)* | Partial *(Stage 2 live)* |
| **SAM IaC (`ap-south-1`, `6×` SQS visibility, exact IAM/Bedrock ARNs)** | `infrastructure/template.yaml`, `infrastructure/parameters/` | Yes | Yes | Yes *(`sam validate --lint`, `sam build`)* | Yes *(`75` resources)* | Yes *(Stage 2 `UPDATE_COMPLETE`)* |
| **5-Workspace Light-First React 18 SPA + Public Split Demo + DLQ Recovery** | `frontend/src/pages/`, `frontend/src/app/App.tsx`, `frontend/src/components/` | Yes | Yes | Yes *(`tsc --noEmit`, 26 Vitest, `vite build`)* | Partial *(v2 SPA on Amplify)* | No *(3.1 UI cutover pending)* |
| **Judge Preview + Self-Service Judge Workspace** | `frontend/src/pages/JudgePreviewPage.tsx`, `JudgeWorkspacePage.tsx`, `backend/src/railfrost/judge/`, `infrastructure/judge-template.yaml` | Yes | Yes | Yes *(230 backend tests, 35 frontend tests, typecheck, Vite build; latest SAM validation pending)* | No | No |
| **Live End-to-End v3 Evidence & Redaction** | `docs/evidence/README.md`, `aws-baseline/` | Yes | Yes *(v2 baseline saved)* | No *(v3 requires live update)* | N/A | Partial *(v2 `scn_432dc7cd7c664b26` reconciled)* |

---

## Remaining Milestones for Full v3.0 Staging Release

1. Founder approval of [`docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md`](docs/FINAL_AWS_DEPLOYMENT_APPROVAL.md) and review of corrected [`docs/IAM_PERMISSION_MATRIX.md`](docs/IAM_PERMISSION_MATRIX.md) & [`docs/COST_ESTIMATE.md`](docs/COST_ESTIMATE.md).
2. Preview CloudFormation Change Set (`sam deploy --no-execute-changeset --capabilities CAPABILITY_NAMED_IAM`) preserving `AllowedCorsOrigins=https://railfrost.amplify.app`, `RailfrostTable`, `RailfrostFixturesBucket`, and existing `OperatorUserPool` (`ap-south-1_7UjRG9BL3`) with zero resource replacements.
3. Upload `datasets/demo-corridor-v2/*` and `.aws-sam/ml-artifacts/model.tar.gz` into `s3://railfrost-demo-railfrostfixturesbucket-mrfjsyzt6xuz/` before enabling `EnableSageMakerEndpoint=true`.
4. Issue one-time operator codes via [`scripts/issue_operator_access_code.py`](scripts/issue_operator_access_code.py), update Amplify environment variables (`PlannedOperatorCommandClientId`, `PlannedPassengerUserPoolId`, `PlannedPassengerUserPoolClientId`), and verify live v3 end-to-end execution.
