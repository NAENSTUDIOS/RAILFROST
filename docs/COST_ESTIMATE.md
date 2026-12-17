# RAILFROST v2.0 — Mumbai (`ap-south-1`) FinOps Cost Estimate

> [!NOTE]
> **Pricing Verification Date:** `2026-12-17` | **Target Region:** `Asia Pacific (Mumbai)` (`ap-south-1`) | **Currency Basis:** USD (`ex-18% GST`). Accounts billed in India through Amazon Internet Services Private Limited (AISPL) receive INR billing plus applicable GST (`18%`), subject to Indian tax rules.

## 1. Official AWS Pricing Sources & Verified `ap-south-1` Unit Rates

| Service | Official AWS Source Link | Verified `ap-south-1` Rate (USD) | Free Tier Allowance (Subject to Account Age / Org Limits) |
| :--- | :--- | :--- | :--- |
| **AWS Lambda (`arm64` / Graviton2, 256 MB)** | [aws.amazon.com/lambda/pricing](https://aws.amazon.com/lambda/pricing/) | `$0.20 / 1M requests`; `~$0.0000133334 / GB-s` (`~20%` below x86) | **1M requests/mo** & **400,000 GB-s/mo** (Always Free across org) |
| **Amazon API Gateway (HTTP API)** | [aws.amazon.com/api-gateway/pricing](https://aws.amazon.com/api-gateway/pricing/) | `~$1.00–$1.14 / 1M requests` (512 KB chunks) + `~$0.1093 / GB` Internet egress | **1M HTTP API calls/mo** (First 12 months for eligible accounts; data transfer egress applies beyond 100 GB shared Free Tier) |
| **Amazon DynamoDB (On-Demand)** | [aws.amazon.com/dynamodb/pricing/on-demand](https://aws.amazon.com/dynamodb/pricing/on-demand/) | **$0.71 / 1M WRU** (1 KB items), **$0.1425 / 1M RRU** (4 KB reads), `~$0.285–$0.30 / GB-mo` (Mumbai storage after Nov 2024 50% throughput cut) | **25 GB storage** + 25 WCU/RCU provisioned-equivalent baseline (`On-Demand` WRU/RRU requests are metered unless covered by short-term credits) |
| **Amazon EventBridge (Custom Bus)** | [aws.amazon.com/eventbridge/pricing](https://aws.amazon.com/eventbridge/pricing/) | **$1.00 / 1M custom events** (64 KB chunks); same-account Lambda/SQS delivery `$0.00` | AWS Management Events free; **Custom Bus ingress has no ongoing free tier** |
| **Amazon SQS (Standard Queue & DLQ)** | [aws.amazon.com/sqs/pricing](https://aws.amazon.com/sqs/pricing/) | **$0.40 / 1M API requests** (64 KB chunks) | **1M requests/mo** (Always Free) |
| **Amazon S3 (Standard)** | [aws.amazon.com/s3/pricing](https://aws.amazon.com/s3/pricing/) | **$0.025 / GB-mo** (first 50 TB); PUT/LIST **$0.005 / 1k**; GET **$0.0004 / 1k** | 12-mo Free Tier (`5 GB`, `20k GET`, `2k PUT`); expired accounts pay metered rates |
| **Amazon CloudWatch** | [aws.amazon.com/cloudwatch/pricing](https://aws.amazon.com/cloudwatch/pricing/) | Ingestion **$0.67 / GB** (Mumbai); Storage `~$0.03 / GB-mo`; Custom Metrics **$0.30 / metric-mo**; Standard Alarms **$0.10 / alarm-mo** | **5 GB log ingestion & archival**, **10 custom metrics**, **10 alarms** (Always Free across org) |
| **Amazon Cognito (User Pool — Essentials/Lite)** | [aws.amazon.com/cognito/pricing](https://aws.amazon.com/cognito/pricing/) | Essentials `$0.015 / MAU` (Lite `$0.0055 / MAU`) above free tier | **10,000 MAUs/mo** (Always Free for Lite & Essentials tiers) |
| **AWS Amplify Hosting (Static SPA)** | [aws.amazon.com/amplify/pricing](https://aws.amazon.com/amplify/pricing/) | Build **$0.01 / min** (4 vCPU/8 GB); Storage **$0.023 / GB-mo**; Served **$0.15 / GB** | 12-mo Free Tier (`1,000 build mins`, `5 GB storage`, `15 GB served`) |
| **Amazon SNS (Disabled by Default)** | [aws.amazon.com/sns/pricing](https://aws.amazon.com/sns/pricing/) | **$0.50 / 1M publishes**; HTTP **$0.60 / 1M** | **$0.00 incurred** while `EnableSnsDispatch='false'` |

> [!WARNING]
> **Pricing Calculator & Free Tier Eligibility:** Verify account-specific 12-month Free Tier expiration on older AWS accounts in the [AWS Pricing Calculator](https://calculator.aws/) (`ap-south-1`). Always-Free quotas (Lambda, SQS, CloudWatch base allowance, Cognito 10k MAU) are shared at the AWS Organization/account level, so pre-existing workloads in the same account consume part of those allowances.

---

## 2. Per-Scenario Workload Assumptions & Metering Model

Each simulated RAILFROST user run (`POST /v1/scenarios` + average `4` `GET /v1/scenarios/{id}` polls + initial corridor read) produces roughly:
- **HTTP API + Command Lambda:** ~6 HTTP requests (`256 MB`, avg `120 ms` = `0.03 GB-s` each -> `0.18 GB-s/scenario`).
- **EventBridge:** `1` custom `ScenarioRequested` event.
- **SQS:** ~3 API actions (rule SendMessage, Lambda ReceiveMessage, Lambda DeleteMessage).
- **Worker Lambda:** `1` invocation (`256 MB`, avg `350 ms` including S3 fetch + 5 engines + DynamoDB writes = `0.0875 GB-s`).
- **DynamoDB Writes per Scenario:** ~14 WRUs (`META` create + `INDEX#SCENARIOS` + `EVENT#IDEMPOTENCY` lock/complete + `WORKER_STARTED` + 5 `ENGINE#*` items + `RESULT#SUMMARY` + `COMPLETE` update; conservatively modeled at **25 WRUs/scenario**).
- **DynamoDB Reads per Scenario:** ~15 RRUs across worker idempotency/meta fetch + `GET` polls (`4` polls * `~3` RRUs; conservatively **20 RRUs/scenario**).
- **S3 Requests per Scenario:** `5` `GET` requests (5 JSON files in `demo-corridor-v1/`) totaling `~50 KB` intra-region (`ap-south-1` Lambda -> `ap-south-1` S3 incurs zero public internet transfer charge).
- **Storage & Retention:** Static S3 fixtures `< 1 MB`; 7-day `expires_at` TTL keeps DynamoDB working set bounded cleanly (`< 1 GB` even at high scale); CloudWatch log groups expire every 7 days.

---

## 3. Scenario Cost Breakdown (Monthly Run-Rate Estimates)

### Scenario A — Initial Demo (Test Team / Private Validation)
- **Assumptions:** `50 scenarios/month`, `500 HTTP API requests/month` (`Command` `500` invocations, `Worker` `50` invocations), `2` Cognito operator accounts, `5` Amplify CI builds (`15 mins`), `0.2 GB` static CDN served, `0.05 GB` CloudWatch logs, `4` alarms, `4` custom EMF metrics, `EnableSnsDispatch='false'`.

| Service | Usage | Gross Rate Cost (No Free Tier) | Expected Billable Cost (With Always-Free / New-Account FT) |
| :--- | :--- | :--- | :--- |
| Amplify Hosting | `15` build min, `< 50 MB` stored, `0.2 GB` served | `$0.18` | `$0.00` *(within 12-mo FT; `$0.18` post-FT)* |
| API Gateway HTTP API | `500` requests, `< 10 MB` egress | `$0.01` | `$0.00` *(within 12-mo FT; `$0.01` post-FT)* |
| AWS Lambda (`arm64`) | `550` reqs, `~19 GB-s` | `$0.00` | `$0.00` *(Always Free: 1M req / 400k GB-s)* |
| EventBridge Custom Bus | `50` events | `< $0.01` (`$0.00005`) | `$0.00` (`$0.00005`) |
| SQS + DLQ | `150` requests | `$0.00` | `$0.00` *(Always Free: 1M req)* |
| DynamoDB On-Demand | `1,250` WRU, `1,000` RRU, `< 0.01 GB` | `< $0.01` (`$0.004`) | `< $0.01` |
| S3 Standard | `< 0.01 GB`, `250 GET`, `10 PUT` | `$0.00` | `$0.00` |
| CloudWatch Logs/Metrics/Alarms | `0.05 GB` logs, `4` metrics, `4` alarms | `$1.63` (`$0.03` logs + `$1.20` metrics + `$0.40` alarms) | `$0.00` *(within Always Free: 5 GB logs, 10 metrics, 10 alarms)* |
| Cognito User Pool | `2` MAUs | `$0.00` | `$0.00` *(Always Free up to 10,000 MAUs)* |
| SNS Topic (`false`) | `0` publishes | `$0.00` | `$0.00` |
| **Total Scenario A** | | **~$1.83 / mo** | **~$0.01–$0.20 / mo** *(+ 18% GST; higher if CloudWatch Always-Free quota already consumed)* |

---

### Scenario B — Hackathon Usage (Judges & Live Evaluation)
- **Assumptions:** `3,000 scenarios/month` (~100/day peak bursts), `20,000` total HTTP API requests (`Command` `20k`, `Worker` `3k`), `10` Cognito operator testers, `15` Amplify builds (`45 mins`), `3 GB` frontend CDN egress, `0.3 GB` CloudWatch logs, `6` custom EMF metrics across Command/Worker namespaces, `4` CloudWatch alarms, `EnableSnsDispatch='false'`.
- **Storage & Retention:** S3 `< 5 MB` (versioned fixtures), DynamoDB `< 25 MB` steady state (7-day TTL evicts older records automatically).

| Service | Usage | Gross Rate Cost (No Free Tier) | Expected Billable Cost (Post Always-Free / FT Notes) |
| :--- | :--- | :--- | :--- |
| Amplify Hosting | `45` build min, `< 50 MB` stored, `3 GB` served | `$0.90` (`$0.45` build + `$0.45` egress) | `$0.00` *(within 12-mo FT; `$0.90` post-FT)* |
| API Gateway HTTP API | `20,000` requests, `~0.2 GB` JSON egress | `$0.04` | `$0.00`–`$0.04` *(within 12-mo FT if eligible)* |
| AWS Lambda (`arm64`) | `23,000` reqs, `~863 GB-s` | `$0.02` | `$0.00` *(Always Free covers up to 1M req / 400k GB-s)* |
| EventBridge Custom Bus | `3,000` events | `$0.01` (`$0.003`) | `$0.01` |
| SQS + DLQ | `9,000` requests | `$0.00` | `$0.00` *(Always Free: 1M req)* |
| DynamoDB On-Demand | `75,000` WRU, `60,000` RRU, `0.025 GB` | `$0.07` (`$0.053` WRU + `$0.009` RRU + `$0.008` stg) | `$0.07` |
| S3 Standard | `< 0.01 GB`, `15,000 GET`, `50 PUT` | `$0.01` | `$0.01` |
| CloudWatch Logs/Metrics/Alarms | `0.3 GB` logs, `6` metrics, `4` alarms | `$2.41` (`$0.20` logs + `$1.80` metrics + `$0.40` alarms + `$0.01` stg) | `$0.00` *(within Always Free 5 GB/10 metrics/10 alarms; `$2.41` if exhausted by other stacks)* |
| Cognito User Pool | `10` MAUs | `$0.00` | `$0.00` *(within 10k MAU free tier)* |
| SNS Topic (`false`) | `0` publishes | `$0.00` | `$0.00` |
| **Total Scenario B** | | **~$3.46 / mo** | **~$0.09–$1.03 / mo** *(up to `~$3.46/mo` if account Free Tiers exhausted + 18% GST)* |

---

### Scenario C — Higher-Than-Expected Traffic (Upper-Bound Stress Assumption)
- **Assumptions:** `100,000 scenarios/month`, `600,000` total HTTP API requests (`Command` `600k`, `Worker` `100k`), `250` Cognito operators/evaluators, `30` Amplify builds (`90 mins`), `25 GB` Amplify static asset egress, `10 GB` CloudWatch JSON log ingestion (at `INFO` verbosity), `12` custom metrics (exceeds 10 free metrics), `4` CloudWatch alarms, `EnableSnsDispatch='false'`.
- **Storage & Retention:** DynamoDB `~1.0 GB` rolling 7-day working set (`7/30` retention effect via `expires_at`), S3 `0.01 GB` fixtures (`500k` GETs).

| Service | Usage | Gross Rate Cost (No Free Tier) | Expected Billable Cost (Subtracting Only Always-Free Tier) |
| :--- | :--- | :--- | :--- |
| Amplify Hosting | `90` min build, `< 1 GB` stored, `25 GB` served | `$4.65` (`$0.90` + `$3.75`) | `$2.40` *(if 12-mo FT active: `$0 + $1.50` overage; post-FT: `$4.65`)* |
| API Gateway HTTP API | `600,000` requests (`~$0.68` @ `$1.14/M`), `6 GB` egress | `$1.34` | `$1.34` *(post-12mo FT; within 100 GB shared egress FT = `$0.68`)* |
| AWS Lambda (`arm64`) | `700,000` reqs, `~26,750 GB-s` | `$0.50` | `$0.00` *(Still safely inside Always Free 1M req / 400k GB-s)* |
| EventBridge Custom Bus | `100,000` events | `$0.10` | `$0.10` |
| SQS + DLQ | `300,000` requests | `$0.12` | `$0.00` *(Always Free: 1M req)* |
| DynamoDB On-Demand | `2.5M WRU`, `2.0M RRU`, `1.0 GB` | `$2.36` (`$1.78` WRU + `$0.29` RRU + `$0.30` stg) | `$2.36` |
| S3 Standard | `0.01 GB`, `500,000 GET`, `100 PUT` | `$0.20` | `$0.20` |
| CloudWatch Logs/Metrics/Alarms | `10 GB` logs, `1.5 GB` archive, `12` metrics, `4` alarms | `$10.75` (`$6.70` ing + `$0.05` stg + `$3.60` metrics + `$0.40` alarms) | `$4.00` (`5 GB` overage * `$0.67` + `2` overage metrics * `$0.30` + `$0.05` stg) |
| Cognito User Pool | `250` MAUs | `$3.75` (`Essentials`) | `$0.00` *(within 10k MAU free tier)* |
| SNS Topic (`false`) | `0` publishes | `$0.00` | `$0.00` |
| **Total Scenario C** | | **~$23.77 / mo** | **~$10.40–$12.65 / mo** *(+ 18% GST)* |

---

## 4. Potential Additional Charges & FinOps Guardrails

1. **AWS Budgets Are Notifications, NOT Hard Spending Caps:** Creating a `$5` or `$10` Zero-Spend / Forecast Budget triggers email/SNS notifications only; AWS continues metering requests unless you explicitly throttle or delete the stack.
2. **Forbidden Services Kept Out:** Keeping HTTP API (`$default`), `PAY_PER_REQUEST`, VPC-less Lambdas, and static Amplify SPA eliminates idle hourly NAT Gateway charges (~$32+/mo per NAT Gateway), RDS/EC2 compute hours, and Provisioned DynamoDB capacity fees.
3. **Log Verbosity Guard:** [lambda_handler.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/api/lambda_handler.py) and [worker_handler.py](file:///C:/Users/nasir/OneDrive/Desktop/RAILFROST/backend/src/railfrost/events/worker_handler.py) avoid logging full scenario documents, protecting CloudWatch `$0.67/GB` ingestion costs.
4. **S3 Caching Note:** Each scenario run currently issues `5` S3 `GET` calls (`~$0.002` per `1,000` runs). At high sustained throughput, warm-container ETag caching can further lower S3 API requests without altering fixture immutability.
5. **Polling Cadence:** UI polling runs every `2.5s` (`pollIntervalMs = 2500`) and stops immediately on terminal `COMPLETE`/`FAILED`, capping client read fanout.
