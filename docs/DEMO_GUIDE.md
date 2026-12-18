# Live Demo Guide — RAILFROST v2.0 (Target `2:30–2:45`)

> [!IMPORTANT]
> **Truthfulness & Demo Hygiene Rules:**
> - **Never** claim official Indian Railways, NTES, or CRIS integration (`DEMO_DATA` / `SIMULATED` only).
> - **Never** animate or portray local simulation or mocked responses as live AWS `ap-south-1` execution. Only present live AWS telemetry **after** authorized SAM + Amplify deployment succeeds.
> - **Never** expose Cognito passwords, JWTs, AWS account IDs, or private emails in live demos or recorded video.

---

## Implemented Application Modes (`App.tsx`)

1. **Split Live Demo** (Desktop default): Scenario Lab controls (`ScenarioLabForm`) + AWS Pipeline Telemetry (`PipelineTelemetryStrip`) + 7-Field Provenance Banner (`ProvenanceBanner`) + all 5 breakdown panels (`FogcastPanel`, `FogbridgePanel`, `PlatformflowPanel`, `JourneyguardPanel`, `AlertGatePanel`).
2. **Passenger Mobile**: Focused mobile-width card layout translating `AlertGate`, `FOGBRIDGE` arithmetic, `PLATFORMFLOW` crowding, `JOURNEYGUARD` step-free exclusions, `UNKNOWN`/`STALE` alerts, and IST timestamps.
3. **Operations Command**: Cognito `USER_SRP_AUTH` login gate (`operator` group required, fail-closed `403` otherwise), chronological `INDEX#SCENARIOS` ledger, `INDEX#DLQ` table showing `dlq_origin` (`SQS_WORKER_REDRIVE` vs `EVENTBRIDGE_TARGET_DELIVERY`), `ACKNOWLEDGE`, `REPLAY_DUPLICATE_EVENT`, and `REPROCESS_FAILED_SCENARIO`.

---

## Timed Walkthrough Script (`2:30–2:45`)

| Window | UI View & Step | Key Talking Points |
| :--- | :--- | :--- |
| `0:00–0:20` | **Split Live Demo (`CognitoAuthCard` + `ScenarioLabForm`)** | Explain the cascading winter fog problem across trains, transfers, crowding, and accessible station paths, and highlight the explicit `DEMO_DATA` / non-railway provenance banner (`IST` display alongside `UTC` contracts). Sign in with an admin-provisioned Cognito user (off-camera) via `ALLOW_USER_SRP_AUTH` required for `POST /v1/scenarios` while `GET` views stay public. |
| `0:20–0:45` | **Trigger Disruption (`45m` delay preset)** | Submit preset **"At-Risk Transfer + Unknown Lift & Annex Capacity"** (authenticated `Bearer` JWT). Point out real server-confirmed telemetry progression (`COMMAND_ACCEPTED` -> `EVENTBRIDGE_PUBLISH_ACCEPTED` -> `SQS_MESSAGE_RECEIVED` -> `WORKER_STARTED` -> `SCENARIO_COMPLETED`) without client faking. |
| `0:45–1:25` | **Inspect `FOGCAST` -> `FOGBRIDGE` -> `PLATFORMFLOW` -> `JOURNEYGUARD`** | Show upstream propagation arithmetic (`FOGCAST`), `AT_RISK` negative buffer trace (`FOGBRIDGE`), `DEMO-STN-03 / ZONE-WAITING-ANNEX` preserved as `UNKNOWN` (`PLATFORMFLOW`), and `NODE-LIFT-PF2` exclusion returning `NO_KNOWN_STEP_FREE_ROUTE` (`JOURNEYGUARD`). |
| `1:25–1:50` | **Inspect `AlertGatePanel` & Switch to `Passenger Mobile`** | Emphasize `decision="REVIEW_REQUIRED"`, `dispatch_status="NOT_DISPATCHED_POLICY_ONLY"`, `delivered: false`, withheld unverified route steps, and clean mobile readability. |
| `1:50–2:20` | **Switch to `Operations Command` (`REPLAY_DUPLICATE_EVENT`)** | Authenticate as Cognito `operator` (off-camera password entry). Trigger **`Replay Duplicate Event`** preserving the original `event_id`; prove Powertools `DynamoDBPersistenceLayer` preserves idempotency without duplicating DynamoDB outputs. |
| `2:20–2:45` | **Show `STALE` TelemetryPreset + Architecture Close** | Select stale source preset in Scenario Lab -> verify Alert Gate Priority 2 emits `SUPPRESS` (`STALE_CRITICAL_TELEMETRY`). Close on deterministic pure-Python engines + least-privilege `ap-south-1` serverless architecture. |
