# RAILFROST v2.0 — Product Brief

## 1. Product Thesis

**One-line pitch:** One winter fog disruption. Four coupled, deterministic intelligence engines. One freshness-aware AWS event pipeline serving passengers and railway support teams.

Winter fog episodes across rail corridors create cascading uncertainty for both passengers and station operations teams: delayed upstream legs threaten downstream connections, delayed arrivals and departures concentrate crowds inside station concourses and waiting zones, and incomplete facility data (such as unverified lift or ramp availability) creates navigation risk for passengers requiring step-free movement.

RAILFROST is a deterministic, freshness-aware decision-support prototype designed to convert a single fog disruption scenario into explainable, auditable impact estimates across corridor delays, transfer buffers, station-zone pressure, accessible station paths, and notification eligibility.

---

## 2. Primary Users & Target Outcomes

### Passenger User
- Understand whether a connecting service is threatened under the disruption scenario.
- Inspect why the threat exists (upstream delay propagation trace and transfer arithmetic, not opaque badges).
- See the estimated remaining transfer minutes, buffer after minimum transfer policy, and risk band (`SAFE`, `TIGHT`, `AT_RISK`, or `UNKNOWN`).
- Follow a deterministic station path (`JOURNEYGUARD`) that respects step-free routing preferences and explicitly flags unknown facility availability rather than inventing accessible routes.

### Operations / Support User
- View which synthetic corridor services and station zones are estimated to experience elevated pressure (`NORMAL`, `BUSY`, `HIGH`, `CRITICAL`, or `UNKNOWN`).
- Immediately identify what underlying evidence is `FRESH`, `STALE`, or `UNKNOWN`.
- Review Alert Gate decisions (`PASSENGER_INFO`, `REVIEW_REQUIRED`, `SUPPRESS`, `UNKNOWN`) and record demo acknowledgements on Cognito-protected operator routes.

### Hackathon Judge / Reviewer
- Grasp within ten seconds: the injected fog disruption, downstream passenger impact, safe next step, explicit `SIMULATED` / `DEMO_DATA` provenance status, and truthful processing pipeline state (explicitly `LOCAL SIMULATION` before approved AWS deployment, or CloudWatch/DynamoDB-backed telemetry after approved AWS deployment).

---

## 3. Four Engines & Alert Gate

All four engines and the Alert Gate are pure, deterministic Python `3.12` modules executed in a fixed, non-recursive sequence inside one versioned worker invocation:

| Order | Module | Primary Function | Key Outputs |
| :---: | :--- | :--- | :--- |
| 1 | **FOGCAST** | Directed-graph corridor delay propagation using configurable propagation factor, recovery allowance, dwell/turnaround constraints, and hard cap. | Per-leg estimated arrival/departure windows, affected stations, step-by-step propagation trace, scenario-estimate limitations. |
| 2 | **FOGBRIDGE** | Transfer connection risk evaluation (`remaining_transfer_minutes = connecting_departure - predicted_arrival`; `buffer_after_minimum = remaining_transfer_minutes - minimum_transfer_minutes`). | Numeric arithmetic trace and prototype risk band: `SAFE` (>= 15 min), `TIGHT` (0–14 min), `AT_RISK` (< 0 min), or `UNKNOWN`. |
| 3 | **PLATFORMFLOW** | Station-zone occupancy and pressure band estimation from arrivals, departures, baseline occupancy, and configured capacities. | Clamped occupancy estimate, pressure ratio, band (`NORMAL` < 0.60, `BUSY` 0.60–0.79, `HIGH` 0.80–0.94, `CRITICAL` >= 0.95), or `UNKNOWN` if capacity/baseline is missing or zero. |
| 4 | **JOURNEYGUARD** | Deterministic Dijkstra/A* routing across station nodes (`entrances`, `concourses`, `platforms`, `lifts`, `ramps`, `stairs`, `toilets`, `help_points`, `waiting_zones`) with explicit preference penalties. | Candidate path and steps; excludes stairs and `UNKNOWN` lift/ramp edges when step-free preference is enabled, returning `NO_KNOWN_STEP_FREE_ROUTE` / `UNKNOWN` if unavailable. |
| 5 | **Alert Gate** | Deterministic notification eligibility policy evaluator combining risk, freshness, provenance, and contradictions. | Decision (`PASSENGER_INFO`, `REVIEW_REQUIRED`, `SUPPRESS`, `UNKNOWN`), reason codes, freshness summary, rule version, and explanation. |

**Coupled flow rule:** `FOGCAST` changes predicted arrivals -> arrivals affect `FOGBRIDGE` transfer buffers and `PLATFORMFLOW` zone pressure -> pressure informs `JOURNEYGUARD` route context and the `Alert Gate`. `JOURNEYGUARD` never feeds new train timings back into `FOGCAST`.

---

## 4. Scope & Non-Goals (Strictly Prohibited)

RAILFROST is an educational/hackathon decision-support prototype bounded by hard ethical, operational, and data rules:

- **No live railway scraping or probing:** Never scrape NTES or CRIS, never probe private railway endpoints, never use unauthorized railway credentials, and never claim official railway integration.
- **No railway operational control:** Never generate signalling, dispatch, train speed, train-control, or platform-allocation instructions.
- **No passenger PII:** Never collect or store passenger names, phone numbers, PNR/ticket identifiers, exact GPS location trails, face recognition data, or disability diagnoses. Only optional, session-local routing preferences (e.g., `step_free_required`) are permitted.
- **No guarantees:** Never claim that the prototype guarantees a connection, accessibility, facility staffing/openness, train timing, or safe railway operation.
- **No unrelated AI/ML expansion:** No generative AI, predictive ML forecasting, live crowd sensing, or live mapping expansion outside the four deterministic engines and Alert Gate.
