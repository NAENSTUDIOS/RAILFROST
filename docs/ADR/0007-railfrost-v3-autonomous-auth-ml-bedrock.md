# ADR-0007: RAILFROST 3.0 Dual Cognito Auth, Bounded Simulation Loop, SageMaker Serverless & Bedrock

- **Status:** Proposed Local Engineering Upgrade (`v3.0.0`, `PENDING FOUNDER DEPLOYMENT & IAM APPROVAL`)
- **Date:** 2026-12-17

## Context
RAILFROST v2.0.0 locked out SageMaker/Bedrock (`DEC-LOCK-007`), modeled a single disruption on 3 services (`demo-corridor-v1`), restricted Cognito signup (`AllowAdminCreateUserOnly: true`), and persisted 7 items under `SCENARIO#<id>` alongside unlabelled idempotency items outside that partition.

RAILFROST 3.0 upgrades the existing project to support isolated self-registered passengers, 128-bit single-use `CUSTOM_AUTH` code-only operator access, 5 trains / 2 platforms / 500 aggregate passengers across 20 templates, batched serverless SageMaker delay forecasting, bounded Bedrock Scenario Director / AI Analyst JSON evaluation, validated historical simulation playbooks, and four UI workspaces.

## Decisions
1. **DynamoDB Reconciliation First:** Normalize `entity_type` across `IDEMPOTENCY#API#*` (`API_IDEMPOTENCY`) and all v3.0 keys (`SIM_LOCK`, `SIM_RUN_META`, `SIM_RUN_INDEX`, `SIM_CYCLE_*`, `INCIDENT_FINGERPRINT`, `VALIDATED_PLAYBOOK`, `JOURNEY_CODE_MAP`, `PASSENGER_JOURNEY`, `OPERATOR_CODE_CHALLENGE`), add `record_manifest` on partition META records, and use atomic `TransactWriteItems` for cycle outputs.
2. **Two Isolated Cognito User Pools & Authorizers:** Add `PassengerUserPool` (`AllowAdminCreateUserOnly: false`, email verification + `PostConfirmation` assigning `"passenger"`) with `PassengerJwtAuthorizer`, while preserving `OperatorUserPool` (`AllowAdminCreateUserOnly: true`, `"operator"` group, `OperatorCommandClient` `ALLOW_CUSTOM_AUTH` triggers + `OperatorJwtAuthorizer`). This prevents public registrants from ever entering the operator pool while using separate app clients and JWT authorizers.
3. **Zero-Idle-Compute Cycle Scheduling (`>= 60s`, Default `6`, Hard Cap `20`):** Reuse Amazon SQS via `SimulationCycleQueue` (`DelaySeconds >= 60`, redriving to existing `ScenarioProcessingDLQ`) triggering one `SimulationControllerFunction` (`arm64`, `512 MB`, `Timeout: 90s`). Enforce `max_cycles <= 20`, singleton `SIM#ACTIVE_LOCK`, and explicit `stop_requested` checks in backend and DynamoDB.
4. **SageMaker Serverless & Bedrock `ap-south-1` Governance:** Host a pure-JSON quantile GBDT ensemble inside AWS SageMaker Serverless Inference (`2048 MB`, `MaxConcurrency: 2`, `0` provisioned concurrency) for one 5-train batch call per cycle; invoke Bedrock `Converse` (`apac.amazon.nova-lite-v1:0` default parameter; strict JSON `toolSpec`/schema + PII + anti-repeat check + deterministic fallback) once per completed cycle; keep Alert Gate thresholds immutable and passenger-only views free of technical AI/AWS traces.

## Consequences
- Preserves v2.0 single-scenario routes, pure engines, and 102 existing backend tests untouched while enabling full local end-to-end verification before Founder approval for live `ap-south-1` IAM/deployment changes.
