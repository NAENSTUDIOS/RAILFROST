# RAILFROST — Final Hackathon Release Notes (v3.2 Enterprise Redesign)

**Release Date:** 2026-12-20
**Deployment Region / Stack:** AWS `ap-south-1` (`railfrost-demo`)
**Production Frontend:** `https://production.d30gviqwdgrf16.amplifyapp.com` (Amplify App `d30gviqwdgrf16`, Job 9)
**Data Policy:** Synthetic-only (`demo-corridor-v1`). No live railway feeds, no real passenger PII.

## 1. Major UI/UX Changes
* **Enterprise Design System (`tokens.css`, `StatusBadge.tsx`):** Adopted Deep Navy (`#14263D`), Primary Blue (`#2856A6`), Ice Canvas (`#F3F6FA`), 8px spacing rhythm, WCAG 2.2 AA focus states, reduced-motion support, and unified status taxonomy (`VERIFIED`, `UNVERIFIED`, `UNKNOWN`, `STALE`, `UNAVAILABLE`, `REVIEW_REQUIRED`, `NOT_APPLICABLE`, `SAFE`, `TIGHT`, `AT_RISK`, `SUPPRESSED`, `WITHHELD`).
* **Strict Two-Experience Shell (`App.tsx`):**
  * **Railway Team Command Center:** 252px deep-navy sidebar + 68px top application bar with 8 distinct sections (*Command Overview*, *Network Operations*, *Autonomous Intelligence*, *Digital Twin / Optimisation*, *Passenger Impact*, *Stations & Facilities*, *Evidence / Approvals / Audit*, *Data Sources & Settings*).
  * **Passenger Portal (`PassengerMobilePage.tsx`):** Mobile-first travel companion with 5-tab bottom navigation (`Home`, `Find Journey`, `My Journeys`, `Alerts`, `Stations`), structured facility accessibility tiles, and zero operator/AWS/ML trace leakage.
* **Structured Evidence & Facilities Views:** Replaced raw JSON dumps in *Stations & Facilities* and *Evidence / Approvals / Audit* with semantic facility tiles, accessibility constraint tables, and SHA-256 provenance cards.

## 2. Backend Correctness & Security Fixes
* **Accessibility Semantics (`lambda_handler.py`):** Fixed `_handle_get_station_facilities` so stair nodes are never marked `step_free: true`, unverified lifts (`status: UNKNOWN`) are never marked `step_free: true`, and `accessibility_constraints` serialize real `edge_id`, `from_node`, `to_node`, and `availability_status` (eliminating `None->None`).
* **Regression Tests (`test_accessibility_semantics.py`):** Added unit tests enforcing stair/lift step-free semantics and valid edge serialization (`209/209` backend tests passing).
* **Live Pipeline & Auth Verification:** Confirmed duplicate `POST /v1/scenarios` idempotent replay (`Match: True`) and conflict rejection (`IDEMPOTENCY_KEY_CONFLICT`), SQS redrive policy (`maxReceiveCount: 5`, DLQ depth `0`), all 4 CloudWatch alarms `OK`, and strict Operator/Passenger Cognito JWT isolation (`HTTP 401` on cross-role and unauthenticated calls).

## 3. Known Limitations
* All timetables, disruption scenarios, station graphs, and passenger journeys are synthetic (`demo-corridor-v1`); RAILFROST does not connect to live Indian Railways, NTES, CRIS, or GTFS-RT feeds.
* Operator access codes must be minted via CLI (`scripts/issue_operator_access_code.py`) using AWS IAM credentials (`ap-south-1`).
* Passenger notifications are persisted in-portal (`AVAILABLE_IN_PORTAL`); external SMS/push delivery is not enabled.
* Live browser screenshot diffing (Playwright) was not configured in the repository; UI verification used Vitest + React Testing Library (`32/32`) and live HTTP asset checks (`200`).
