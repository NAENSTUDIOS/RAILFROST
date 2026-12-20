# Live Demo Guide — RAILFROST (Target `3:00–3:15`)

> [!IMPORTANT]
> **Truthfulness & Demo Hygiene Rules:**
> - **Never** claim official Indian Railways, NTES, or CRIS integration (`DEMO_DATA` / `SIMULATED` only).
> - **Never** animate or portray local simulation or mocked responses as live AWS `ap-south-1` execution. Only present live AWS telemetry **after** authorized SAM + Amplify deployment succeeds.
> - **Never** expose Cognito passwords, JWTs, AWS account IDs, or private emails in live demos or recorded video.

---

## Judge Entry Routes and Application Modes

- **Public Judge Preview (`/judge`):** Static curated `PRECOMPUTED DEMO SNAPSHOT`, read-only and available without authentication. It uses bundled synthetic assets and makes no AWS/API requests; do not describe the snapshot as a live execution.
- **Judge Workspace (`/judge/workspace`):** A separate self-service Cognito identity with email verification and SRP sign-in. It can submit bounded synthetic scenarios through protected `/v1/judge/*` routes and read only its own records. This is locally implemented and is not live-verified until separately approved deployment.
- **Command Center:** Remains maintainer-only. Judges must use the temporary code privately issued by the maintainer when authorized; a valid code is required. Never run or request execution of the access-code issuance command.

## Existing Application Modes (`App.tsx`)

1. **Split Live Demo** (Desktop default): Scenario Lab controls (`ScenarioLabForm`) + AWS Pipeline Telemetry (`PipelineTelemetryStrip`) + 7-Field Provenance Banner (`ProvenanceBanner`) + all 5 breakdown panels (`FogcastPanel`, `FogbridgePanel`, `PlatformflowPanel`, `JourneyguardPanel`, `AlertGatePanel`).
2. **Passenger Mobile**: Focused mobile-width card layout translating `AlertGate`, `FOGBRIDGE` arithmetic, `PLATFORMFLOW` crowding, `JOURNEYGUARD` step-free exclusions, `UNKNOWN`/`STALE` alerts, and IST timestamps.
3. **Operations Command**: One-time Cognito `CUSTOM_AUTH` access-code redemption (`operator` group required, fail-closed `403` otherwise), chronological `INDEX#SCENARIOS` ledger, `INDEX#DLQ` table showing `dlq_origin` (`SQS_WORKER_REDRIVE` vs `EVENTBRIDGE_TARGET_DELIVERY`), `ACKNOWLEDGE`, `REPLAY_DUPLICATE_EVENT`, and `REPROCESS_FAILED_SCENARIO`. Judges do not access this mode without a valid code privately provided by the maintainer.

---

## Timed Walkthrough Script (`3:00–3:15`)

| Window | UI View & Step | Key Talking Points |
| :--- | :--- | :--- |
| `0:00–0:15` | **Open `/judge` directly** | Show the persistent read-only/synthetic notice and one actual precomputed snapshot. Explain that this static view requires no account and performs no AWS calls; values are not live AWS executions. |
| `0:15–0:35` | **Split Live Demo (`CognitoAuthCard` + `ScenarioLabForm`)** | Explain the cascading winter fog problem across trains, transfers, crowding, and accessible station paths, and highlight the explicit `DEMO_DATA` / non-railway provenance banner (`IST` display alongside `UTC` contracts). Public `GET` views remain open; Command Center access requires a valid temporary code. |
| `0:35–1:00` | **Trigger Disruption (`45m` delay preset)** | Submit preset **"At-Risk Transfer + Unknown Lift & Annex Capacity"** (authenticated `Bearer` JWT). Point out real server-confirmed telemetry progression (`COMMAND_ACCEPTED` -> `EVENTBRIDGE_PUBLISH_ACCEPTED` -> `SQS_MESSAGE_RECEIVED` -> `WORKER_STARTED` -> `SCENARIO_COMPLETED`) without client faking. |
| `1:00–1:40` | **Inspect `FOGCAST` -> `FOGBRIDGE` -> `PLATFORMFLOW` -> `JOURNEYGUARD`** | Show upstream propagation arithmetic (`FOGCAST`), `AT_RISK` negative buffer trace (`FOGBRIDGE`), `DEMO-STN-03 / ZONE-WAITING-ANNEX` preserved as `UNKNOWN` (`PLATFORMFLOW`), and `NODE-LIFT-PF2` exclusion returning `NO_KNOWN_STEP_FREE_ROUTE` (`JOURNEYGUARD`). |
| `1:40–2:05` | **Inspect `AlertGatePanel` & Switch to `Passenger Mobile`** | Emphasize `decision="REVIEW_REQUIRED"`, `dispatch_status="NOT_DISPATCHED_POLICY_ONLY"`, `delivered: false`, withheld unverified route steps, and clean mobile readability. |
| `2:05–2:35` | **Switch to `Operations Command` (`REPLAY_DUPLICATE_EVENT`)** | Have the authorized maintainer provide a temporary code privately; redeem it through Cognito `CUSTOM_AUTH` off-camera. The judge must not issue or infer the code. Trigger **`Replay Duplicate Event`** preserving the original `event_id`; prove Powertools `DynamoDBPersistenceLayer` preserves idempotency without duplicating DynamoDB outputs. |
| `2:35–3:00` | **Show `STALE` TelemetryPreset + Architecture Close** | Select stale source preset in Scenario Lab -> verify Alert Gate Priority 2 emits `SUPPRESS` (`STALE_CRITICAL_TELEMETRY`). Close on deterministic pure-Python engines + least-privilege `ap-south-1` serverless architecture. |
