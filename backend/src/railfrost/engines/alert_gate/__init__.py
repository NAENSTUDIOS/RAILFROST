"""Alert Gate — Deterministic passenger notification eligibility policy."""

from railfrost.engines.alert_gate.engine import (
    ALERT_GATE_RULE_ID,
    DECISION_TABLE_VERSION,
    DISPATCH_STATUS_POLICY_ONLY,
    ENGINE_DESCRIPTOR,
    AlertGatePolicyEvaluator,
    evaluate,
)

__all__ = [
    "ALERT_GATE_RULE_ID",
    "AlertGatePolicyEvaluator",
    "DECISION_TABLE_VERSION",
    "DISPATCH_STATUS_POLICY_ONLY",
    "ENGINE_DESCRIPTOR",
    "evaluate",
]
