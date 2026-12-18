# Testing & Local Verification Ledger — RAILFROST 3.1

> [!IMPORTANT]
> **Truthfulness Scope Notice:** All automated test suites below represent **`LOCALLY TESTED`** evidence executed offline on Python `3.12.10` `.venv`, Node `v24.19.0`, and AWS SAM CLI `1.174.1`. Backend AWS calls use `botocore.stub.Stubber` and stateful local in-memory emulators (`backend/tests/fixtures/aws_fakes.py`), and frontend UI tests mock `fetch` and Cognito auth. Live AWS Stage 1/2 infrastructure (`railfrost-demo`, `railfrost-demo-delay-forecast`) and Stage 3 run `sim_5e17873ce6f140d9` were separately verified, while **RAILFROST 3.1 backend & frontend changes have not yet been deployed to live AWS**.

---

## 1. Test Suite Inventory

### Backend Python `unittest` Suite (`131` Tests)
- **Unit Suites:** `test_fogcast.py`, `test_fogbridge.py`, `test_platformflow.py`, `test_journeyguard.py`, `test_alert_gate.py`, `test_orchestrator.py`, `test_freshness.py`, `test_hashing.py`, `test_provenance.py`, `test_sagemaker_inference.py`.
- **Contract Suites:** `test_api_events.py`, `test_aws_adapters.py` (`Stubber` + `TestSamTemplateHardeningContract`), `test_dataset_demo_corridor.py`, `test_idempotency_powertools.py` (Powertools `3.42.1`), `test_schemas.py`.
- **Integration & Fault-Injection Suites:** `test_vertical_slice.py`, `test_command_api_aws.py`, `test_worker_aws.py`, `test_railfrost_v3_auth_and_isolation.py`, `test_railfrost_v3_simulation_ml_ai.py`, and `test_reliability_fault_injection.py` (`7` fault-injection tests covering lifecycle races, durable outbox & resume SQS recovery, out-of-order retry vs duplicate ack, terminal resume rejection, and shared DLQ `SCENARIO_DLQ` / `SIMULATION_CYCLE_DLQ` / `MALFORMED_DLQ` recovery).

### Frontend `Vitest` & Build (`26` Tests Across `5` Files)
- `frontend/tests/contracts.test.ts` (`3`)
- `frontend/tests/apiClient.test.ts` (`5`)
- `frontend/tests/uiRefinements.test.tsx` (`4`)
- `frontend/tests/cognitoAndUi.test.tsx` (`7`)
- `frontend/tests/v3Workspaces.test.tsx` (`7`, including `RUNNING -> COMPLETED` polling termination, sanitized Public Split Demo & Light/Dark theme switching, non-promotion of generic `ROUTE_FOUND`, and Simulation Cycle DLQ recovery).

---

## 2. Observed Local Verification Commands & Outputs

All commands executed locally after the final code, SAM template, and test edits:

### Backend Python Validation
```powershell
$env:PYTHONPATH = "backend/src"
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
.\.venv\Scripts\python.exe scripts/validate_phase1.py
```
Observed output:
```text
Ran 131 tests -> OK (Exit Code: 0; 0 skipped, 0 failures, 0 errors)
validate_phase1.py -> OK (Exit Code: 0)
```

### Frontend Typecheck, Test & Production Build
```powershell
npm --prefix frontend run typecheck
npm --prefix frontend run test
npm --prefix frontend run build
```
Observed output:
```text
typecheck (tsc --noEmit) -> Exit Code: 0
vitest run -> Test Files 5 passed (5), Tests 26 passed (26), Exit Code: 0
build (tsc -b && vite build via @rollup/wasm-node@4.71.1) -> built cleanly (dist/index.html, CSS, JS), Exit Code: 0
```

### AWS SAM Local Lint & Build (No AWS Deploy)
```powershell
sam validate --lint --template-file infrastructure/template.yaml
sam build --template-file infrastructure/template.yaml
```
Observed output:
```text
<RAILFROST>\infrastructure\template.yaml is a valid SAM Template (Exit Code: 0)
Build Succeeded (CommandFunction, WorkerFunction, python3.12 arm64 -> .aws-sam\build\template.yaml, Exit Code: 0)
```

---

## 3. Unexecuted AWS-Live Tests (Pending Staging)

After approved AWS Console/SAM deployment (`DEPLOYED TO AWS`), the following live checks remain required to reach `AWS-VERIFIED`:
- Live `POST /v1/scenarios` -> EventBridge -> SQS -> Worker -> DynamoDB persistence & polling on real `ap-south-1` endpoints.
- Live S3 private bucket denial on unauthenticated HTTP calls and successful TLS reads by Worker Lambda.
- Live Cognito user login in Amplify SPA (`401`/`403` vs `operator` `200`).
- Live `REPLAY_DUPLICATE_EVENT` proving Powertools idempotency lock in DynamoDB and live `RAILFROST-Operations-Dashboard` population.
