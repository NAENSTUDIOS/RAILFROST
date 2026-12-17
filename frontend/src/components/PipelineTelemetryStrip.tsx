import { formatUtcToIstLabel } from "../api/contracts";
import type { AwsPipelineTelemetry } from "../state/scenarioState";
import { StatusBadge, toneForStatus } from "./StatusBadge";

export interface PipelineTelemetryStripProps {
  scenarioId: string | null;
  telemetry: AwsPipelineTelemetry;
  retryCount?: number;
  maxReceiveCount?: number;
  dlqArchived?: boolean;
  failureReasonCode?: string | null;
}

export function PipelineTelemetryStrip({
  scenarioId,
  telemetry,
  retryCount,
  maxReceiveCount,
  dlqArchived,
  failureReasonCode,
}: PipelineTelemetryStripProps) {
  return (
    <section className="rf-card" aria-label="AWS Pipeline Execution Telemetry">
      <div
        className="rf-row"
        style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}
      >
        <div>
          <h2 style={{ fontSize: "1.02rem", margin: "0 0 0.2rem 0" }}>
            AWS Serverless Pipeline Telemetry
          </h2>
          <p className="rf-muted" style={{ margin: 0, fontSize: "0.86rem" }}>
            Scenario ID:{" "}
            <span className="rf-mono">{scenarioId ?? "Not yet submitted"}</span>
            {retryCount !== undefined && maxReceiveCount !== undefined
              ? ` | SQS Attempt ${retryCount}/${maxReceiveCount}`
              : ""}
          </p>
        </div>

        <div className="rf-row" role="status" aria-live="polite">
          <StatusBadge
            tone={toneForStatus(telemetry.visualStatus)}
            label={telemetry.visualStatusLabel}
          />
          <StatusBadge
            tone={telemetry.snsDispatch === "DISABLED" ? "unknown" : "safe"}
            label={`SNS FANOUT: ${telemetry.snsDispatch}`}
          />
        </div>
      </div>

      {dlqArchived && (
        <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockEnd: "0.75rem" }}>
          <strong>DLQ Exhaustion Archived:</strong> Retries exhausted and message was archived in
          DynamoDB <code>INDEX#DLQ</code>
          {failureReasonCode ? ` (${failureReasonCode})` : ""}. Operator recovery action is required.
        </div>
      )}

      {telemetry.steps.length === 0 ? (
        <p className="rf-muted" style={{ margin: 0 }}>
          Submit a scenario from Scenario Lab to observe genuine server-reported EventBridge, SQS,
          Worker Lambda, and DynamoDB execution timestamps. Stages never advance client-side without
          server confirmation.
        </p>
      ) : (
        <div className="rf-telemetry-grid">
          {telemetry.steps.map((step) => (
            <div className="rf-telemetry-step" key={step.key}>
              <div
                className="rf-row"
                style={{ justifyContent: "space-between", marginBlockEnd: "0.35rem" }}
              >
                <span className="rf-mono" style={{ fontSize: "0.76rem", fontWeight: 700 }}>
                  {step.label}
                </span>
                <StatusBadge tone={toneForStatus(step.status)} label={step.status} />
              </div>
              <p className="rf-muted" style={{ margin: "0 0 0.25rem 0", fontSize: "0.8rem" }}>
                {step.detail}
              </p>
              <div className="rf-mono rf-muted" style={{ fontSize: "0.73rem" }}>
                {step.timestamp ? formatUtcToIstLabel(step.timestamp) : "Pending"}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
