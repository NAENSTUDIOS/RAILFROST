# ADR-0004: Nonterminal `RETRY_PENDING` & Shared EventBridge/SQS DLQ Protection

- **Status:** Proposed (`DEC-PROP-012`, `DEC-PROP-014`)
- **Date:** 2026-12-17

## Context
Two gaps emerge in async serverless failure lifecycles: (1) marking a recoverable SQS failure as terminal `FAILED` while `ApproximateReceiveCount < maxReceiveCount` causes premature failure status or lets a late duplicate overwrite a `COMPLETE` scenario; (2) SQS redrive only captures failures *after* EventBridge delivers to SQS, leaving EventBridge-to-SQS delivery errors unprotected unless `DeadLetterConfig` is configured.

## Decision
1. Keep recoverable failures with `ApproximateReceiveCount < 3` in nonterminal `RETRY_PENDING` while reporting failed `messageId`s via `ReportBatchItemFailures`. Guard transitions with `#state <> :complete` and `#state <> :failed` so `COMPLETE` scenarios never revert and `FAILED` scenarios require explicit operator `REPROCESS_FAILED_SCENARIO` (minting a fresh `event_id`).
2. Attach `RetryPolicy` (`MaximumRetryAttempts: 3`, `MaximumEventAgeInSeconds: 3600`) and `DeadLetterConfig` -> `ScenarioProcessingDLQ` on `ScenarioRequestedRule`, backed by `ScenarioProcessingDlqPolicy` (`aws:SourceArn = ScenarioRequestedRule.Arn`).
3. Extend `WorkerFunction` (`ScenarioDlqTrigger`) via `_extract_eventbridge_dlq_metadata` to inspect SQS `ERROR_CODE`/`ERROR_MESSAGE`/`RULE_ARN`/`TARGET_ARN` attributes and label `dlq_origin` (`EVENTBRIDGE_TARGET_DELIVERY` vs `SQS_WORKER_REDRIVE`) cleanly inside `INDEX#DLQ` and Operations Command.

## Consequences
- **Positive:** Protects both EventBridge delivery errors and Worker exhaustion with zero added queue cost and unambiguous operator auditability.
- **Trade-off:** Because `ScenarioDlqTrigger` actively drains `ScenarioProcessingDLQ` to `INDEX#DLQ`, operators alert primarily on `ScenarioDlqExhaustedAlarm` (`RAILFROST/ScenarioDlqExhausted >= 1`), keeping `DlqVisibleMessagesAlarm` as a secondary safety net if archival itself fails.
