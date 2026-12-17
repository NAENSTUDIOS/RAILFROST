import type { EngineResult, JourneyguardResultPayload } from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";

export interface JourneyguardPanelProps {
  engine: EngineResult<JourneyguardResultPayload>;
}

export function JourneyguardPanel({ engine }: JourneyguardPanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="JOURNEYGUARD Accessibility Routing">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
        <h3 style={{ margin: 0 }}>4. JOURNEYGUARD — Accessible Station Routing</h3>
        <StatusBadge tone={toneForStatus(result.route_status)} label={result.route_status} />
      </div>

      <p style={{ marginBlockStart: 0 }}>{engine.explanation}</p>

      <div className="rf-row" style={{ marginBlockEnd: "0.75rem" }}>
        <StatusBadge
          tone="cyan"
          label={`${result.station_id}: ${result.origin_node_id} -> ${result.destination_node_id}`}
        />
        <StatusBadge
          tone="neutral"
          label={`Step-free required: ${result.step_free_required ? "YES" : "NO"}`}
        />
        <StatusBadge
          tone={result.total_walk_minutes !== null ? "safe" : "unknown"}
          label={
            result.total_walk_minutes !== null
              ? `Walk: ${result.total_walk_minutes} min`
              : "Walk: UNKNOWN"
          }
        />
      </div>

      {result.steps.length === 0 ? (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.65rem" }}>
          <strong>No Verified Route Found ({result.route_status}):</strong> Accessibility
          constraints never fall back onto stairs or <code>UNKNOWN</code> lift/ramp facilities.
        </div>
      ) : (
        <ol style={{ marginBlock: "0 0.75rem", paddingInlineStart: "1.25rem" }}>
          {result.steps.map((step) => (
            <li key={step.edge_id} style={{ marginBlockEnd: "0.35rem" }}>
              <span className="rf-mono">
                {step.from_node} &rarr; {step.to_node}
              </span>{" "}
              ({step.walk_minutes} min, step-free: {step.step_free ? "YES" : "NO"}, zone{" "}
              <span className="rf-mono">{step.target_zone_id}</span>:{" "}
              <strong>{step.target_pressure_band}</strong>)
            </li>
          ))}
        </ol>
      )}

      <div className="rf-muted" style={{ fontSize: "0.83rem" }}>
        <div>
          Excluded UNKNOWN edges:{" "}
          <span className="rf-mono">
            {result.excluded_unknown_edges.length > 0
              ? result.excluded_unknown_edges.join(", ")
              : "None"}
          </span>
        </div>
        <div>
          Excluded inaccessible (stairs) edges:{" "}
          <span className="rf-mono">
            {result.excluded_inaccessible_edges.length > 0
              ? result.excluded_inaccessible_edges.join(", ")
              : "None"}
          </span>
        </div>
        <div style={{ marginBlockStart: "0.35rem" }}>{result.penalty_note}</div>
      </div>
    </article>
  );
}
