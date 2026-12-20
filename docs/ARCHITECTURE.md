# System Architecture — RAILFROST (v3.2 Deployed Release)

> **Live Deployment Status (`ap-south-1`):** Deployed and verified in AWS `ap-south-1` under CloudFormation stack `railfrost-demo` and AWS Amplify App `d30gviqwdgrf16` (`https://production.d30gviqwdgrf16.amplifyapp.com`). All railway data is synthetic (`demo-corridor-v1`).

## 1. Deployed Architecture & Trust Boundaries (`ap-south-1`)

```mermaid
flowchart TD
    CMD_UI["Railway Team Command Center (8 Sections)"] -->|"CUSTOM_AUTH"| OP_POOL["Cognito Operator Pool (ap-south-1_7UjRG9BL3)"]
    PAX_UI["Passenger Portal (5-Tab Mobile-First)"] -->|"USER_SRP_AUTH"| PAX_POOL["Cognito Passenger Pool (ap-south-1_RnBDTzya7)"]
    CMD_UI -->|"Operator JWT -> /v1/scenarios, /v1/simulations"| APIGW["API Gateway HTTP API (zz4srbb37j)"]
    PAX_UI -->|"Passenger JWT -> /v1/passenger/* + /v1/stations/*/facilities"| APIGW
    APIGW --> CMD["CommandFunction & SimulationController Lambdas"]
    CMD -->|"Idempotency + State"| DDB["DynamoDB (railfrost-demo-state)"]
    CMD -->|"PutEvents"| EB["EventBridge (railfrost-demo-scenarios)"]
    EB --> SQS["SQS Scenario Queue (maxReceiveCount=5)"]
    SQS -.->|"Redrive"| DLQ["SQS DLQ (railfrost-demo-scenario-dlq)"]
    SQS --> WKR["WorkerFunction Lambda (Powertools Idempotency)"]
    WKR --> ENG["5 Engines: FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE"]
    WKR --> DDB
    WKR --> S3["Private S3 Fixtures (demo-corridor-v1)"]
    CMD -.->|"Advisory Only"| AI["SageMaker Serverless + Bedrock Nova Lite"]
    APIGW --> CW["CloudWatch (4 OK Alarms + Ops Dashboard)"]
```

## 2. Security & Trust Boundaries
* **Operator Boundary:** Only the designated operator (`CUSTOM_AUTH`, client `3a641e4b8lf66elsssnl4kupcs`) can submit scenarios, run simulations, or trigger DLQ recovery. Operator tokens are rejected (`HTTP 401`) on passenger routes.
* **Passenger Boundary:** `/v1/passenger/journeys` and `/v1/passenger/notifications` enforce strict server-side scoping to the Cognito JWT `sub`. Unauthenticated and cross-role requests return `HTTP 401`.
* **Deterministic Authority:** `ALERT_GATE` enforces evidence-based publication policy. SageMaker and Bedrock outputs are strictly advisory and never authorize passenger guidance.
* **Accessibility Integrity:** `/v1/stations/{stationId}/facilities` enforces `step_free: false` on stair nodes and `UNKNOWN` lifts and serializes canonical `EDGE-*` IDs with `from_node` / `to_node`.
