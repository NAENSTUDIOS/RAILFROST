# ADR-0001: Pure-Python Intelligence Core Inside a Serverless AWS Pipeline

- **Status:** Accepted (`LOCKED` + `DEC-PROP-001`, `DEC-PROP-011`)
- **Date:** 2026-12-17

## Context
RAILFROST runs five tightly coupled winter-fog decision-support evaluations (`FOGCAST`, `FOGBRIDGE`, `PLATFORMFLOW`, `JOURNEYGUARD`, `Alert Gate`) triggered asynchronously from web requests. Tight coupling across network microservices would introduce latency, race conditions, and higher idle cost, whereas embedding AWS SDK calls directly inside engine math would block deterministic local unit verification.

## Decision
1. Package all five intelligence modules (`backend/src/railfrost/engines/`) strictly in **pure Python 3.12 standard library** executed sequentially inside one `run_coupled_engines` invocation (`FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT_GATE`). Prohibit `boto3`, filesystem, network, random, and `datetime.now()` calls inside engine modules.
2. Isolate AWS transport, persistence, HTTP routing, Cognito RBAC, and SQS/EventBridge orchestration inside thin adapter layers (`api/`, `events/`, `repositories/`) running on AWS Lambda `arm64` behind API Gateway HTTP API (`$default`), EventBridge custom bus, and SQS.
3. Explicitly reject NAT Gateways, EC2, ECS, EKS, RDS, Neptune, SageMaker, Bedrock, and Provisioned DynamoDB.

## Consequences
- **Positive:** 0.9s deterministic engine regression runs locally; reproducible results via `input_hash`; scale-to-zero AWS profile avoiding idle NAT/compute charges.
- **Trade-off:** Worker Lambda stays coupled to sequential single-function execution per scenario (`Timeout: 20s`, `MemorySize: 256 MB`), which fits small corridor graphs cleanly while bounding max scenario payload size.
