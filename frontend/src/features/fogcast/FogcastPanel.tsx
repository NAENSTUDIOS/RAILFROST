import {
  formatUtcToIstLabel,
  type EngineResult,
  type FogcastResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";

export interface FogcastPanelProps {
  engine: EngineResult<FogcastResultPayload>;
}

export function FogcastPanel({ engine }: FogcastPanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="FOGCAST Corridor Delay Propagation">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
        <h3 style={{ margin: 0 }}>1. FOGCAST — Delay Propagation</h3>
        <StatusBadge tone={toneForStatus(engine.status)} label={engine.status} />
      </div>

      <p style={{ marginBlockStart: 0 }}>{engine.explanation}</p>

      <div tabIndex={0} role="region" aria-labelledby="fogcast-legs-caption" className="rf-table-wrap">
        <table className="rf-table">
          <caption id="fogcast-legs-caption">
            Baseline Schedule vs Simulated Predicted Leg Windows (UTC & IST)
          </caption>
          <thead>
            <tr>
              <th scope="col">Service & Leg</th>
              <th scope="col">Route</th>
              <th scope="col">Baseline Arrival (IST)</th>
              <th scope="col">Predicted Arrival (IST)</th>
              <th scope="col">Delay (min)</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {result.leg_estimates.map((leg) => (
              <tr key={`${leg.service_id}-${leg.leg_index}`}>
                <th scope="row" className="rf-mono">
                  {leg.service_id} #{leg.leg_index}
                </th>
                <td className="rf-mono">
                  {leg.from_station_id} &rarr; {leg.to_station_id}
                </td>
                <td>
                  <div>{formatUtcToIstLabel(leg.scheduled_arrival_utc)}</div>
                  <div className="rf-mono rf-muted" style={{ fontSize: "0.75rem" }}>
                    {leg.scheduled_arrival_utc}
                  </div>
                </td>
                <td>
                  <div>{formatUtcToIstLabel(leg.predicted_arrival_utc)}</div>
                  <div className="rf-mono rf-muted" style={{ fontSize: "0.75rem" }}>
                    {leg.predicted_arrival_utc ?? "UNKNOWN"}
                  </div>
                </td>
                <td className="rf-mono">{String(leg.estimated_delay_minutes)}</td>
                <td>
                  <span className="rf-mono" style={{ fontSize: "0.78rem" }}>
                    {leg.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {engine.warnings.length > 0 && (
        <p className="rf-muted" style={{ marginBlockEnd: 0, fontSize: "0.84rem" }}>
          Warnings: {engine.warnings.join(", ")}
        </p>
      )}
    </article>
  );
}
