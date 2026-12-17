# RAILFROST v2.0 — Judge Demo Script (Target 2:30–2:45)

> [!NOTE]
> Reference plan aligned with Master Plan Section 17. UI and engines are **not yet implemented** in Phase 1; this document preserves the locked demonstration storyline and truthfulness guardrails from Day 1.

| Window | Judge Experience |
| :--- | :--- |
| `0:00–0:15` | Open single-screen application. State the winter fog disruption problem and highlight the prominent `SIMULATED` / `DEMO_DATA` provenance badge. |
| `0:15–0:35` | Inject one fog disruption in Scenario Lab. Show API acceptance and pipeline telemetry strip (**explicitly labelled `LOCAL SIMULATION`** if local-only, or CloudWatch/DynamoDB-backed telemetry only if approved AWS deployment is active). |
| `0:35–1:05` | Show **FOGCAST** delay propagation across affected corridor legs and the step-by-step explanation trace. |
| `1:05–1:25` | Show **FOGBRIDGE** transfer arithmetic (`remaining_transfer_minutes`, `buffer_after_minimum`) and prototype risk band. |
| `1:25–1:45` | Show **PLATFORMFLOW** estimated station-zone pressure and explicit `UNKNOWN` handling where configured capacity is missing. |
| `1:45–2:05` | Show **JOURNEYGUARD** step-by-step station routing and explicit exclusion of stairs and `UNKNOWN` lift/ramp links under step-free preference. |
| `2:05–2:25` | Trigger **Replay Duplicate Event** (visibly proving idempotent non-duplication) and **Simulate Stale Telemetry** (visibly showing Alert Gate downgrading/suppressing passenger notice). |
| `2:25–2:45` | Open Explainability drawer (`dataset_version`, `engine_bundle_version`, `input_hash`, freshness, limitations). Close with AWS architecture and passenger resilience benefit. |

## Strict Demo Truthfulness Rule
- **Never** display a green AWS pipeline stage unless the corresponding AWS event actually occurred in `ap-south-1`.
- When running locally prior to deployment, the pipeline telemetry strip **must** display `LOCAL SIMULATION`.
- Verify all public links and demo recordings in a signed-out browser session prior to hackathon submission.
