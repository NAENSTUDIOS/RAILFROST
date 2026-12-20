# RAILFROST — Reproducible Hackathon Demo Script

**Live URL:** `https://production.d30gviqwdgrf16.amplifyapp.com`
**Data Mode:** Synthetic-only (`demo-corridor-v1`, AWS `ap-south-1`)

1. **Introduce RAILFROST & Synthetic Disclosure:** Open the live URL. Point out the `SYNTHETIC DATA` disclosure badge and the strict 2-experience switcher (*Command Center* vs. *Passenger Dashboard*).
2. **Unlock the Railway Team Command Center:** Mint a 10-minute single-use code with `scripts/issue_operator_access_code.py` and sign in via Cognito `CUSTOM_AUTH`.
3. **Run a Synthetic Fog Disruption:** In **Command Overview** / **Network Operations**, select a preset (e.g., *Dense Fog + Unverified Lift* or *Verified Step-Free Ramp*) and click **Run Scenario via AWS Pipeline**.
4. **Trace the Serverless Event Lifecycle:** Show the 7-stage telemetry strip (`COMMAND_ACCEPTED` → `EventBridge` → `SQS` → `Worker Lambda` → `DynamoDB` → `SCENARIO_COMPLETED`).
5. **Inspect the Five-Engine Assessment:** Review `FOGCAST` (delay propagation), `FOGBRIDGE` (connection risk), `PLATFORMFLOW` (station pressure), `JOURNEYGUARD` (accessibility path), and `ALERT_GATE` (publication policy).
6. **Review Digital Twin & Advisory AI:** Open **Digital Twin / Optimisation** and **Autonomous Intelligence** to show bounded multi-cycle simulation and advisory-only ML/Bedrock outputs.
7. **Inspect Stations & Accessibility:** Open **Stations & Facilities** (`DEMO-STN-03`). Confirm stairs are marked `Not Step-Free`, `NODE-LIFT-PF2` is `UNKNOWN / Not Step-Free`, and restricted edges show real `EDGE-*` IDs.
8. **Verify Evidence & Audit Trail:** Open **Evidence / Approvals / Audit** to inspect the canonical SHA-256 `input_hash`, freshness status, and documented limitations.
9. **Switch to the Passenger Portal:** Click **Passenger Dashboard**, sign in with the synthetic passenger account, refresh **Journey Alerts & Notifications**, and load **DEMO-STN-03** facilities—confirming zero operator controls or AWS/ML traces appear.
