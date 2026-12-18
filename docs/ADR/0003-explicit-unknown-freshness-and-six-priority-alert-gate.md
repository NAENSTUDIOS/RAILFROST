# ADR-0003: Explicit `UNKNOWN`, Freshness Rules & Six-Priority Policy-Only Alert Gate

- **Status:** Accepted (`DEC-PROP-005`, `DEC-PROP-006`, `DEC-PROP-007`)
- **Date:** 2026-12-17

## Context
Railway disruption tools become dangerous if missing station capacities, unverified lifts/ramps, or stale data are silently replaced by optimistic defaults or turned into automated passenger/dispatch alerts.

## Decision
1. Enforce a canonical UTC ISO-8601 freshness classifier (`FRESH`, `STALE` > `900s`, `UNKNOWN` on missing timestamp/source, reject future skew > `60s`) aggregated by worst-case severity (`STALE > UNKNOWN > FRESH`).
2. Require missing, `"UNKNOWN"`, or zero `PLATFORMFLOW` capacities/baselines/group-sizes/exits to emit `pressure_band: "UNKNOWN"` and `pressure_ratio: null`. Require `JOURNEYGUARD` step-free routing to exclude both stairs and `UNKNOWN`/`UNAVAILABLE` lifts/ramps (`NO_KNOWN_STEP_FREE_ROUTE`), placing accessibility strictly ahead of uncalibrated crowd preference weights.
3. Implement a deterministic 6-priority Alert Gate suppressing contradictions/upstream errors (P1) and stale telemetry (P2), flagging step-free blocks/unverified critical cases for review (P3/P4), emitting `UNKNOWN` on incomplete transfer/freshness context (P5), and emitting `PASSENGER_INFO` only at P6 with `dispatch_status = "NOT_DISPATCHED_POLICY_ONLY"` and `delivered = False` (`EnableSnsDispatch='false'`).

## Consequences
- **Positive:** Eliminates false-safety illusions; distinguishes eligibility policy from actual external notification delivery.
- **Trade-off:** Synthetic fixtures deliberately containing `UNKNOWN` annex capacity (`DEMO-STN-03`) or `UNKNOWN` lift availability (`NODE-LIFT-PF2`) escalate `Alert Gate` to `REVIEW_REQUIRED` unless narrower known-only fixtures are tested.
