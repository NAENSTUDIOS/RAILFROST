import type { AlertGateResultPayload, EngineResult } from "../api/contracts";
import { StatusBadge, toneForStatus } from "./StatusBadge";

export interface AlertGatePanelProps {
  engine: EngineResult<AlertGateResultPayload>;
}

export function AlertGatePanel({ engine }: AlertGatePanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="Alert Gate Eligibility Policy">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
        <h3 style={{ margin: 0 }}>5. ALERT GATE — Information Eligibility Policy</h3>
        <StatusBadge tone={toneForStatus(result.decision)} label={result.decision} />
      </div>

      <p style={{ marginBlockStart: 0 }}>{engine.explanation}</p>

      <dl className="rf-dl-grid" style={{ marginBlockEnd: "0.65rem" }}>
        <div>
          <dt className="rf-muted">Passenger Eligibility</dt>
          <dd>
            <StatusBadge
              tone={result.notification_eligible ? "safe" : "warning"}
              label={result.notification_eligible ? "ELIGIBLE FOR DISPLAY" : "WITHHELD / REVIEW"}
            />
          </dd>
        </div>
        <div>
          <dt className="rf-muted">Dispatch Posture</dt>
          <dd className="rf-mono" style={{ fontSize: "0.82rem" }}>
            {result.dispatch_status} ({result.delivered ? "delivered" : "not delivered"})
          </dd>
        </div>
        <div>
          <dt className="rf-muted">Priority Rule &amp; Freshness</dt>
          <dd className="rf-mono" style={{ fontSize: "0.82rem" }}>
            P{result.priority_evaluated} · {result.overall_freshness_status}
          </dd>
        </div>
      </dl>

      <div className="rf-stack" style={{ gap: "0.5rem", marginBlockEnd: "0.65rem" }}>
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

      <details className="rf-details">
        <summary>Policy Decision Diagnostics &amp; Reason Codes</summary>
        <div className="rf-details-body rf-muted" style={{ fontSize: "0.82rem" }}>
          <div>
            Reason codes: <span className="rf-mono">{result.reason_codes.join(", ") || "NONE"}</span>
          </div>
          <div>
            Table version: <span className="rf-mono">{result.decision_table_version}</span> | SNS
            transport: <span className="rf-mono">{String(result.sns_transport_enabled)}</span>
          </div>
        </div>
      </details>
    </article>
  );
}
