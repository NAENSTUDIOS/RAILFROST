# FinOps Cost Model — RAILFROST 3.0 (`ap-south-1`)

> [!NOTE]
> **Verification Date:** `2026-12-17` | **Region:** `ap-south-1` (Mumbai) | **Billing Basis:** USD (`ex-18% GST`; Indian AISPL invoices add `18%` GST).  
> Complete verified AWS Price List SKUs (`Nova Lite $0.071/1M in`, `$0.284/1M out`, `SageMaker Serverless $0.00004/s`), `~125–130` DynamoDB transactional WRU measurements, SQS event-source poller overhead, separated V2 recurring vs. V3 incremental costs, and atomic cumulative daily/monthly safeguards (`10` runs/day, `60` cycles/day, `300` cycles/mo) reside in [`COST_ESTIMATE.md`](COST_ESTIMATE.md).

---

## 1. Cost-Architecture Controls Enforced

1. **Scale-to-Zero Serverless Stack:** API Gateway HTTP API (`$1.00–$1.14/M`), Lambda `arm64`, DynamoDB `PAY_PER_REQUEST`, SQS (`$0.40/M`, `60s+` inter-cycle delay), EventBridge (`$1.00/M`), private S3, static Amplify SPA, and scale-to-zero SageMaker Serverless Inference (`2048 MB`) avoid all idle NAT Gateways (`~$32+/mo`) or GPU endpoints.
2. **Exact CloudWatch & DynamoDB Metering:**
   - **Custom Metrics (`Namespace: RAILFROST`):** Steady-state emits `6–7` combinations (inside `10` Always-Free); exercising all error, retry, DLQ, recovery, and quota paths emits up to **`16`** combinations.
   - **Alarms & Dashboard:** `4` alarms (`$0.40/mo` gross) + `1` custom dashboard `RAILFROST-Operations-Dashboard` (`$3.00/mo` gross; shared account-wide).
   - **Transactional DynamoDB Size:** Measured `atomic_persist_cycle_results` cycle footprint is `~50 KB` (`~125–130` Transactional WRUs at `2×` transactional billing = `~$0.00009/cycle`).
3. **Atomic Cumulative Daily/Monthly Spend Cutoff (Not Relying on AWS Budgets):** DynamoDB counters (`QUOTA#DAILY#*`, `QUOTA#MONTHLY#*`) enforce `10` runs/day, `60` cycles/day, `60` AI calls/day, `300` cycles/month, and `300` AI calls/month **before** calling Bedrock or SageMaker.

---

## 2. Separated Monthly Exposure Summary (`ap-south-1`, USD ex-18% GST)

- **Existing V2 Recurring Baseline:** `~$3.80–$4.35/mo` gross (`$3.00` Dashboard, `$0.40` Alarms, `~$0.16–$0.24` SQS ESM polling, CW metric contention/Amplify) or `~$0.02–$0.25/mo` under uncontended clean Free Tier.
- **New V3 Incremental Usage:** `~$0.003–$0.004` per 6-cycle run, `~$0.039/day` max at daily `60`-cycle cap, `~$0.33/mo` gross at monthly `300`-cycle cap (`apac.amazon.nova-lite-v1:0` in Mumbai `$0.071/$0.284` + `2048 MB` SageMaker Serverless + `~130` WRUs/cyc).
- **Combined V2+V3 Monthly Total:** `~$5.20–$9.15/mo` gross / `~$0.45–$2.35/mo` under clean account Free Tier (`+18% GST`).

## 3. Budget & Free Tier Caveats

- **Shared Account-Wide & Conditional Quotas:** SageMaker Serverless `150,000s/mo` Free Tier applies **only during the first 2 months** after first SageMaker usage; Always-Free CW/SQS/Lambda quotas share across the entire AWS account/Organization.
- **AWS Budgets Alert Only:** Budgets do **not** cap live spend — the application's DynamoDB quota gate stops AI execution safely, and [`TEARDOWN.md`](TEARDOWN.md) eliminates idle recurring baseline costs after judging.
