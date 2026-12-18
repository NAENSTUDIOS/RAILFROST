# RAILFROST 3.0 — Mumbai (`ap-south-1`) FinOps Cost Estimate

> [!NOTE]
> **Pricing Verification Date:** `2026-12-17` | **Target Region:** `Asia Pacific (Mumbai)` (`ap-south-1`) | **Billing Basis:** USD (`ex-18% GST`). Accounts billed in India via Amazon Internet Services Private Limited (AISPL) receive INR invoices plus `18%` GST, subject to Indian tax rules. **AWS Budgets alert only — they are NOT hard spending caps.** Enforced spend safety relies on atomic DynamoDB cumulative daily & monthly counters (`lambda_handler.py`, `simulation_controller.py`, `simulation_repo.py`). **Zero zero-bill promise is made.**

---

## 1. Official AWS Price List Verified `ap-south-1` Unit Rates

Verified against AWS public Offer Index JSON (`pricing.us-east-1.amazonaws.com/offers/v1.0/aws/.../current/ap-south-1/index.json`) and official AWS pricing pages:

| Service (RAILFROST Resource Count) | Verified `ap-south-1` Unit Rates (USD) | Cross-Region / Conditional Free Tier & Credit Notes |
| :--- | :--- | :--- |
| **AWS Lambda** (`7` `arm64`: 256–512 MB) | `$0.20 / 1M requests`; `~$0.0000133334 / GB-s` (`~20%` below x86) | **1M reqs/mo + 400k GB-s/mo** Always Free (shared across AWS account/org) |
| **API Gateway HTTP API** (`1` API) | `~$1.00–$1.14 / 1M requests` (512 KB increments) + `~$0.1093 / GB` egress | **1M reqs/mo** (**12-month Free Tier ONLY**; expired accounts pay metered rate) |
| **DynamoDB On-Demand** (`1` Table, 7d TTL) | **$0.71 / 1M WRU** (1 KB std; `2×` = **2 WRU/KB transactional**), **$0.1425 / 1M RRU** (4 KB), `~$0.285–$0.30 / GB-mo` | `25 GB` storage Always Free (shared account-wide); **On-Demand WRUs/RRUs are NOT covered by Free Tier** |
| **EventBridge Custom Bus** (`1` Bus, `1` Rule) | **$1.00 / 1M custom events**; same-account SQS target `$0.00` | **NO Always-Free allowance** for custom bus ingress |
| **SQS Standard** (`3` Queues + `3` Lambda ESM Pollers) | **$0.40 / 1M requests** (64 KB chunks; includes **empty-queue EventSourceMapping polling**) | **1M requests/mo** Always Free (shared account-wide); idle `3` SQS ESMs emit `~390k–600k` empty `ReceiveMessage` poll requests/mo (`$0.00` in clean FT; `~$0.16–$0.24/mo` if org FT exhausted) |
| **S3 Standard** (`1` Versioned Private Bucket) | **$0.025 / GB-mo**; PUT/LIST **$0.005 / 1k**; GET **$0.0004 / 1k** | **12-month Free Tier ONLY** (`5 GB`, `20k GET`, `2k PUT`); expired accounts pay full metered rate |
| **Amazon Bedrock (`apac.amazon.nova-lite-v1:0`)** | **Verified Mumbai (`ap-south-1`) SKUs `PY5E8METEQZFRRSJ` / `QYJYUMWHZ5DE83EE`:** **$0.071 / 1M input tokens**, **$0.284 / 1M output tokens** *(NOT `$0.06/$0.24` US baseline; ~18.3% higher in Mumbai)* | **Cross-region profile destinations (`get-inference-profile`):** routes dynamically within **6 APAC regions** (`ap-south-1`, `ap-southeast-1`, `ap-southeast-2`, `ap-northeast-1`, `ap-northeast-2`, `ap-northeast-3`). Billed at **`ap-south-1` source-region rates**, zero inter-region transfer surcharge; **NOT Free Tier covered** (`~$0.000405 / cycle` at `2.5k` in + `800` out) |
| **Amazon SageMaker Serverless Inference** (`2048 MB`, Scale-to-Zero) | **Verified SKU `7Z59FRSTKWAVVFK2`:** **$0.0000400000 / compute-sec** (`2048 MB`), `~$0.016 / GB` IN/OUT; zero idle GPU cost | **Conditional Free Tier ONLY:** `150,000s/mo` applies ONLY for the **first 2 months** from first SageMaker resource creation in the account — NOT permanent Always-Free |
| **CloudWatch Logs** (`7` Groups v3 deployed + `1` SM optional) | **$0.67 / GB** ingestion; `~$0.03 / GB-mo` storage (7d retention) | **5 GB** ingestion + **5 GB** archive Always Free (shared account-wide) |
| **CloudWatch Custom Metrics** (`16` max combinations) | **$0.30 / metric-month** (**prorated hourly**) | **10** custom metrics/mo Always Free (shared account-wide) |
| **CloudWatch Alarms** (`4`) & **Dashboard** (`1`, `33` metrics) | Alarms **$0.10 / metric-mo** (`$0.40/mo` gross); Dashboard **$3.00 / mo** (`<= 50` metrics) | **10** standard alarms & **3** dashboards Always Free (shared account-wide) |
| **Cognito User Pools** (`2` Pools: Operator + Passenger) | Essentials `$0.015 / MAU` above free tier | **10,000 MAUs/mo** Always Free (shared account-wide) |
| **Amplify Hosting** (`1` Static SPA App) | Build **$0.01 / min**; Storage **$0.023 / GB-mo**; Served **$0.15 / GB** | **12-month Free Tier ONLY** (`1,000 min`, `5 GB`, `15 GB served`) |

---

## 2. Actual Per-Cycle Consumption Traced from Code

1. **Exact Bedrock Invocations Traced per Cycle (`<= 1` call/cycle):**
   - [simulation_controller.py](../backend/src/railfrost/events/simulation_controller.py) calls `ai_director.analyze_and_plan_next_cycle(...)` **once per executed cycle** (after the quota gate clears).
   - [bedrock_director.py](../backend/src/railfrost/ai/bedrock_director.py) makes **at most 1 `client.converse(...)` call** combining AI Analyst + Open-Ended Scenario Director in one `toolUse` schema (`retries={"max_attempts": 1}` -> zero automatic SDK retry amplification; rejects fall back deterministically at `$0.00` token cost).
   - **Data Processing Note:** Invoking `apac.amazon.nova-lite-v1:0` from `ap-south-1` processes prompts strictly within synthetic corridor JSON (`0` PII enforced by `assert_no_forbidden_pii`) across the 6 AWS APAC regions listed in `get-inference-profile`.
2. **Verified DynamoDB Transactional Write-Unit (`TransactWriteItems`) Footprint (`~125–130 WRUs/cycle`):**
   - Measuring actual serialized cycle items produced by `atomic_persist_cycle_results` shows **`50,439+` bytes (`~50 KB`)** across `14` items per cycle (`ENGINE#FOGCAST` `9.6 KB`, `ENGINE#PLATFORMFLOW` `10.5 KB`, `STATE` `10.4 KB`, `ENGINE#ALERT_GATE` `4.4 KB`, `ENGINE#FOGBRIDGE` `3.8 KB`, `ENGINE#JOURNEYGUARD` `3.1 KB`, `ML#SAGEMAKER` `2.5 KB`, `AI#BEDROCK` `~1.5–3 KB`, `CYCLE#META` `1.4 KB`, `IMPROVEMENT#COMPARISON` `1.4 KB`, `RUN#META` `2.0 KB`, `FINGERPRINT` / `PLAYBOOK` / `INDEX#SIMULATIONS` / `QUOTA#DAILY` / `QUOTA#MONTHLY`).
   - Because DynamoDB bills transactions at **`2 × ceil(KB / 1)` WRUs**, 1 real v3 cycle uses **`~120–130 Transactional WRUs`** (`~$0.000092 / cycle` at `$0.71/1M` WRU — **8× higher WRU count than an unverified `15 WRU` estimate**, though still under `$0.0001/cycle`).
3. **Exact CloudWatch Custom Metric Combinations (`16` max `Namespace: RAILFROST`):**
   - `railfrost-command` (`6`): `ScenarioAccepted`, `EventBridgePublishFailure`, `OperatorRecoveryTriggered`, `OperatorDuplicateEventReplay`, `SimulationRunStarted`, `SimulationRunStopped`.
   - `railfrost-worker` (`8`): `ScenarioCompleted`, `WorkerExecutionDurationMs`, `ScenarioDlqExhausted`, `WorkerValidationFailure`, `IdempotencyPayloadConflict`, `TerminalFailureBlocked`, `WorkerRetryScheduled`, `WorkerExecutionFailure`.
   - `railfrost-sim-controller` (`2`): `SimulationCycleCompleted`, `SimulationAiQuotaReached`.
   - Healthy steady-state emits **`6`–`7` combinations** (inside `10` Always-Free); triggering every fault/quota/recovery test emits up to **`16`** (`6` above Always-Free = `+$1.80/mo`).

---

## 3. Atomic Cumulative Spend Safeguards (Not Relying on AWS Budgets)

Enforced atomically in DynamoDB (`QUOTA#DAILY#<YYYY-MM-DD>`, `PK` `QUOTA#MONTHLY#<YYYY-MM>`, `SK="LIMITS"`) inside [simulation_repo.py](../backend/src/railfrost/repositories/simulation_repo.py), [lambda_handler.py](../backend/src/railfrost/api/lambda_handler.py), and [simulation_controller.py](../backend/src/railfrost/events/simulation_controller.py):
- **Default Enforced Hard Limits:** **`10` simulation runs/day**, **`60` cycles/day** & **`60` AI cycles/day**, **`300` cycles/month** & **`300` AI cycles/month** (hard ceiling clamp prevents accidental runaway configuration; single run max `20` cycles, SQS `DelaySeconds >= 60`, active singleton lock `SIM#ACTIVE_LOCK`).
- **Fail-Safe AI Shutdown:** `SimulationControllerFunction` reserves daily + monthly quota via conditional `TransactWriteItems` **before invoking SageMaker or Bedrock**. Once reached, it invokes **0** Bedrock / SageMaker requests, writes `ABORTED` + `halt_reason_code="CUMULATIVE_AI_QUOTA_EXCEEDED"`, releases `SIM#ACTIVE_LOCK`, and halts cycle chaining.
- **Hard Daily & Monthly Worst-Case AI/ML Spend Cap at Default Limits (`300` cycles/mo):** At `$0.000405` Bedrock (`ap-south-1`) + `~$0.0006` SageMaker Serverless (`2048 MB`, ~`1.5s–2s` incl. amortized cold starts) + `~$0.0001` DDB/Lambda/SQS = `~$0.0011/cycle` -> **capped at `~$0.33/mo` gross AI/ML/compute** (`$0.07/day` cap at `60` cycles/day).

---

## 4. Separated V2 Existing Cost vs. V3 Incremental Cost vs. Combined Total (`ap-south-1`, USD ex-18% GST)

| Layer / Monthly Workload Band | Gross Cost (No FT Contention Excluded / Zero Credits) | Under Clean Account FT (`< 12m`, No CW Contention) | Key Drivers Included |
| :--- | :--- | :--- | :--- |
| **Existing V2 Recurring Baseline** *(Idle `railfrost-demo` stack + light demo traffic + `3` SQS ESM pollers)* | **`~$3.80 – $4.35 / mo`** | **`~$0.02 – $0.25 / mo`** *(if Amplify build/egress stays within 12m FT & `<=10` CW metrics fire)* | Dashboard (`$3.00`), 4 Alarms (`$0.40`), `~6`–`8` CW custom metrics if FT shared (`$1.80–$2.40` prorated), `~390k–600k` empty SQS ESM polls (`$0.16–$0.24` gross, `$0.00` FT), Amplify builds (`~$0.18–$0.50` if `>12m`) |
| **New V3 Incremental (`1` Six-Cycle Run)** | **`~$0.004 / run`** | **`~$0.003 / run`** *(Bedrock + ~130 DDB WRU/cyc not FT-covered)* | `6` Bedrock Nova Lite Mumbai (`$0.0024`), `6` SM calls (`$0.0006` gross, `$0` within 2m SM FT), `~780` DDB WRUs (`$0.00055`), `6` SQS/Lambda (`$0.0001`) |
| **New V3 Incremental (`1` Twenty-Cycle Max Run)** | **`~$0.013 / run`** | **`~$0.010 / run`** | `20` Bedrock Mumbai (`$0.0081`), `20` SM calls (`$0.002`), `~2,600` DDB WRUs (`$0.0018`) |
| **New V3 Incremental (`10` Runs/Day = `60` cycles/day)** | **`~$0.039 / day`** (`~$0.27 / wk`) | **`~$0.030 / day`** (`~$0.21 / wk`) | Daily cap (`60` cycles/day): `~$0.024` Bedrock + `~$0.006` SM + `~$0.006` DDB WRUs + Lambda/SQS |
| **Combined V2+V3 (`7`-Day Hackathon, `~70` runs / `420` cyc)** | **`~$1.95 – $2.35 / wk`** | **`~$0.25 – $0.75 / wk`** | Prorated V2 Dashboard+Alarms (`$0.79`) + CW metrics (`$0.42–$1.12` gross) + `420` cycles (`~$0.28` gross / `~$0.21` clean FT) + Amplify/polls |
| **Combined V2+V3 (`30`-Day Full Monthly Cap, `300` cyc/mo + V2)** | **`~$5.20 – $9.15 / mo`** *(range reflects `7` steady vs `16` full CW metrics + `~390k–600k` SQS pollers)* | **`~$0.45 – $2.35 / mo`** | Existing V2 Dashboard/Alarms/Metrics + `300` v3 cycles (`~$0.33` gross AI/ML/DDB) + `2`-mo conditional SM FT expiration caveat + Amplify (`~$0.18–$0.90`) |

*(Add **18% GST** on AISPL India invoices; zero NAT Gateways (`~$32+/mo` avoided), zero provisioned GPUs, and zero SageMaker costs when idle / disabled. Follow [DEPLOYMENT_ROLLBACK.md](DEPLOYMENT_ROLLBACK.md) / [TEARDOWN.md](TEARDOWN.md) cleanly after judging to stop `$3.40+/mo` baseline CloudWatch/SQS poller charges.)*
5. **Excluded High-Cost Services Enforced:** Zero NAT Gateways (`~$32+/mo` avoided), provisioned EC2/GPU SageMaker endpoints (`ml.g4dn`/`ml.m5` always-on avoided via Serverless Scale-to-Zero), EventBridge infinite recurring schedulers, ECS, EKS, RDS, Neptune, Provisioned DynamoDB, SMS, or WhatsApp charges exist.
