# Project Charter — RAILFROST v2.0

## 1. Charter & Identity

- **Project Name:** RAILFROST (`NAENSTUDIOS/RAILFROST`)
- **Engine Bundle Version:** `2.0.0` (locked)
- **Dataset Version:** `demo-corridor-v1` (locked synthetic fixtures)
- **Runtime & Stack:** Python `3.12.10` (`aws-lambda-powertools==3.42.1`, `boto3==1.45.2`), React `18.3.1` + TypeScript `5.9.3`, AWS SAM (`ap-south-1`, Mumbai)
- **Project Status:** `IMPLEMENTED` and `LOCALLY TESTED`; **not `DEPLOYED TO AWS`** and **not `AWS-VERIFIED`**.

## 2. Core Problem Statement

Dense winter fog creates simultaneous cascading disruptions across passenger rail journeys: upstream leg delays threaten downstream transfers (`FOGBRIDGE`), held trains and delayed departures elevate crowding pressure inside concourses and platforms (`PLATFORMFLOW`), and incomplete facility statuses such as unverified lifts or ramps obstruct step-free passenger mobility (`JOURNEYGUARD`). RAILFROST converts a single simulated fog event into coupled, explainable, freshness-gated passenger and operations estimates.

## 3. Stakeholders & Users

| Stakeholder Role | Primary Goals in RAILFROST | Interface Mode |
| :--- | :--- | :--- |
| **Passenger** | Understand connection risk buffer arithmetic, station crowd pressure, verified step-free routes, and explicit `UNKNOWN` / `STALE` warnings. | **Passenger Mobile** (`PassengerMobilePage.tsx`) |
| **Station Operations / Support** | Monitor chronological scenario ledger, inspect DLQ exhaustion (`SQS_WORKER_REDRIVE` vs `EVENTBRIDGE_TARGET_DELIVERY`), audit acknowledgements, test duplicate replay, and trigger controlled recovery. | **Operations Command** (`OperationsCommandPage.tsx`) |
| **Hackathon Judge / Reviewer** | Inspect Scenario Lab, AWS pipeline telemetry stages, explainability provenance, and architecture tradeoffs in under 3 minutes. | **Split Live Demo** (`FoundationStatusPage.tsx`) |

## 4. Non-Negotiable Safety, Privacy & Scope Boundaries

1. **Synthetic Data Only (`DEMO_DATA` / `SIMULATED`):** RAILFROST is **not** affiliated with Indian Railways, NTES, or CRIS and never scrapes or probes live rail endpoints. See [`DATA_PROVENANCE.md`](DATA_PROVENANCE.md).
2. **Zero Railway Dispatch Control:** Never produces train movement, signalling, speed, or platform-allocation commands. Alert Gate outputs `dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"` and `delivered = False`.
3. **Zero PII & Medical Data:** Blocks `27` forbidden keys and `15` token substrings (`pnr`, `phone`, `mobile`, `email`, `gps`, `aadhaar`, `diagnosis`, `disability`, `face_id`, etc.) across API, events, S3 fixtures, and UI.
4. **Explicit `UNKNOWN` Preservation:** Missing capacities, baselines, arrival legs, or unverified lifts/ramps always surface as `UNKNOWN` (`NO_KNOWN_STEP_FREE_ROUTE`), never fabricated values.
5. **No Excluded Services / No Out-of-Scope ML:** Excludes NAT Gateway, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, Provisioned DynamoDB, SMS, and WhatsApp.

For full product scenarios and scope criteria, see [`PRODUCT_BRIEF.md`](PRODUCT_BRIEF.md).
