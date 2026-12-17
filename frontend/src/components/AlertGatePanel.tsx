import type { AlertGateResultPayload, EngineResult } from "../api/contracts";
import { StatusBadge, toneForStatus } from "./StatusBadge";

export interface AlertGatePanelProps {
  engine: EngineResult<AlertGateResultPayload>;
}

export function AlertGatePanel({ engine }: AlertGatePanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="Alert Gate Eligibility Policy">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
        <h3 style={{ margin: 0 }}>5. ALERT GATE — Information Eligibility Policy</h3>
        <StatusBadge tone={toneForStatus(result.decision)} label={result.decision} />
      </div>

      <p style={{ marginBlockStart: 0 }}>{engine.explanation}</p>

      <div className="rf-row" style={{ marginBlockEnd: "0.75rem" }}>
        <StatusBadge
          tone={result.notification_eligible ? "safe" : "warning"}
          label={`ELIGIBLE: ${result.notification_eligible ? "YES" : "NO"}`}
        />
        <StatusBadge tone="neutral" label={`DISPATCH: ${result.dispatch_status}`} />
        <StatusBadge tone="neutral" label={`DELIVERED: ${result.delivered ? "YES" : "NO"}`} />
        <StatusBadge tone="cyan" label={`PRIORITY RULE: P${result.priority_evaluated}`} />
      </div>

      <div className="rf-stack" style={{ gap: "0.55rem", marginBlockEnd: "0.65rem" }}>
        <div className="rf-alert">
          <strong>Connection Notice ({result.connection_notice.included ? "Included" : "Withheld"}):</strong>{" "}
          {result.connection_notice.summary}
        </div>
        <div className="rf-alert">
          <strong>Route Guidance ({result.route_guidance.included ? "Included" : "Withheld"}):</strong>{" "}
          {result.route_guidance.note}
        </div>
        <div className="rf-alert">
          <strong>Crowd Advisory ({result.crowd_advisory.included ? "Included" : "Withheld"}):</strong>{" "}
          {result.crowd_advisory.summary}
        </div>
      </div>

      <p className="rf-muted" style={{ marginBlockEnd: 0, fontSize: "0.84rem" }}>
        Reason codes: <span className="rf-mono">{result.reason_codes.join(", ")}</span>
      </p>
    </article>
  );
}
