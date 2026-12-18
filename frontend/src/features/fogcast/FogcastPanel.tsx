import {
  formatUtcToIstLabel,
  type EngineResult,
  type FogcastResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";
import { formatMinutesText, formatUnknownSafe } from "../../utils/formatting";

export interface FogcastPanelProps {
  engine: EngineResult<FogcastResultPayload>;
}

export function FogcastPanel({ engine }: FogcastPanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="FOGCAST Corridor Delay Propagation">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
        <h3 style={{ margin: 0 }}>1. FOGCAST — Delay Propagation</h3>
        <StatusBadge tone={toneForStatus(engine.status)} label={engine.status} />
      </div>

      <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.9rem" }}>
        {engine.explanation}
      </p>

      <div tabIndex={0} role="region" aria-labelledby="fogcast-legs-caption" className="rf-table-wrap">
        <table className="rf-table">
          <caption id="fogcast-legs-caption">
            Baseline Schedule vs Simulated Predicted Leg Windows (IST / UTC)
          </caption>
          <thead>
            <tr>
              <th scope="col">Service &amp; Leg</th>
              <th scope="col">Route</th>
              <th scope="col">Baseline Arrival (IST)</th>
              <th scope="col">Predicted Arrival (IST)</th>
              <th scope="col">Delay</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {result.leg_estimates.map((leg) => (
              <tr key={`${leg.service_id}-${leg.leg_index}`}>
                <th scope="row" className="rf-mono">
                  {leg.service_id} #{leg.leg_index}
                </th>
                <td data-label="Route" className="rf-mono">
                  {leg.from_station_id} &rarr; {leg.to_station_id}
                </td>
                <td data-label="Baseline Arrival (IST)">
                  <div>{formatUtcToIstLabel(leg.scheduled_arrival_utc)}</div>
                  <div className="rf-mono rf-muted" style={{ fontSize: "0.75rem" }}>
                    {formatUnknownSafe(leg.scheduled_arrival_utc, "UNKNOWN")}
                  </div>
                </td>
                <td data-label="Predicted Arrival (IST)">
                  <div>{formatUtcToIstLabel(leg.predicted_arrival_utc)}</div>
                  <div className="rf-mono rf-muted" style={{ fontSize: "0.75rem" }}>
                    {formatUnknownSafe(leg.predicted_arrival_utc, "NOT AVAILABLE")}
                  </div>
                </td>
                <td data-label="Delay" className="rf-mono">
                  {formatMinutesText(leg.estimated_delay_minutes, { fallback: "UNKNOWN" })}
                </td>
                <td data-label="Status">
                  <span className="rf-mono" style={{ fontSize: "0.78rem" }}>
                    {formatUnknownSafe(leg.status, "UNKNOWN")}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {(engine.warnings.length > 0 || result.propagation_parameters) && (
        <details className="rf-details" style={{ marginBlockStart: "0.75rem" }}>
          <summary>Propagation Parameters &amp; Warnings</summary>
          <div className="rf-details-body rf-stack" style={{ gap: "0.4rem", fontSize: "0.82rem" }}>
            {engine.warnings.length > 0 && (
              <div className="rf-muted">
                Warnings: <span className="rf-mono">{engine.warnings.join(", ")}</span>
              </div>
            )}
            <div className="rf-muted">
              Rule: <span className="rf-mono">{engine.rule_id}</span> | Source:{" "}
              <span className="rf-mono">{engine.source_id}</span>
            </div>
          </div>
        </details>
      )}
    </article>
  );
}
