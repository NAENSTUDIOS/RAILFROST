# RAILFROST v2.0 — Least-Privilege IAM & Resource Approval Boundaries

> [!IMPORTANT]
> **No IAM role, user, or policy has been created in AWS.** This document records the locked least-privilege boundaries enforced via explicit `AWS::IAM::Role` definitions (`CommandExecutionRole` and `WorkerExecutionRole`) in `infrastructure/template.yaml` ahead of deployment approval.

## Role Boundaries

1. **Command Lambda Role (`CommandExecutionRole`)**:
   - Allowed: `events:PutEvents` scoped strictly to `ScenarioBus` ARN; `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:Query` scoped strictly to `RailfrostTable` ARN; `s3:GetObject` restricted strictly to `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*`; `sqs:GetQueueAttributes` restricted strictly to `ScenarioProcessingDLQ` ARN for operator DLQ status; `logs:CreateLogStream` and `logs:PutLogEvents` scoped strictly to `/aws/lambda/railfrost-${EnvironmentName}-command:*`.
   - Prohibited: No `dynamodb:Scan`, no `dynamodb:DeleteItem`, no `sqs:SendMessage`/`ReceiveMessage`, no `sns:*`, no `s3:PutObject`, no wildcard `*` resource permissions.
2. **Worker Lambda Role (`WorkerExecutionRole`)**:
   - Allowed: `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility`, `sqs:GetQueueAttributes` strictly on `ScenarioProcessingQueue` ARN and `ScenarioProcessingDLQ` ARN (for bounded DLQ exhaustion observation); `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:UpdateItem`, `dynamodb:DeleteItem` on `RailfrostTable` ARN (including Powertools `EVENT#IDEMPOTENCY` locks and `INDEX#DLQ` exhaustion archive); `s3:GetObject` restricted to `${RailfrostFixturesBucket.Arn}/${DatasetVersion}/*`; `logs:CreateLogStream` and `logs:PutLogEvents` scoped strictly to `/aws/lambda/railfrost-${EnvironmentName}-worker:*`; conditional `sns:Publish` on `OperatorAlertTopic` **only** if `EnableSnsDispatch=true` after cost approval.
   - Prohibited: No SMS/WhatsApp SNS permissions, no `s3:PutObject` or bucket-wide `*`, no `events:PutEvents` loop back into EventBridge, no wildcard `*` log group permissions.
3. **EventBridge Rule**:
   - Allowed: `sqs:SendMessage` strictly to `ScenarioProcessingQueue` ARN with `aws:SourceArn` condition matching `ScenarioRequestedRule`.
4. **Deployment Gate**:
   - Separate scoped deployment role when Phase I approval is granted; zero IAM access keys stored in repository or frontend.
