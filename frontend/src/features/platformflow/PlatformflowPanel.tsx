import {
  formatUtcToIstLabel,
  type EngineResult,
  type PlatformflowResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";

export interface PlatformflowPanelProps {
  engine: EngineResult<PlatformflowResultPayload>;
}

export function PlatformflowPanel({ engine }: PlatformflowPanelProps) {
  const { result } = engine;
  const hasUnknown = result.zone_estimates.some((z) => z.pressure_band === "UNKNOWN");

  return (
    <article className="rf-card" aria-label="PLATFORMFLOW Station Zone Pressure">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
        <h3 style={{ margin: 0 }}>3. PLATFORMFLOW — {result.window_minutes}m Station Zone Pressure</h3>
        <StatusBadge tone={toneForStatus(engine.status)} label={engine.status} />
      </div>

      <p style={{ marginBlockStart: 0 }}>{engine.explanation}</p>

      {hasUnknown && (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.75rem" }}>
          <strong>Missing Capacity / Baseline Guardrail:</strong> Zones with{" "}
          <code>UNKNOWN</code> capacity or baseline remain explicitly <code>UNKNOWN</code> and are
          never estimated or fabricated.
        </div>
      )}

      <div tabIndex={0} role="region" aria-labelledby="pf-zones-caption" className="rf-table-wrap">
        <table className="rf-table">
          <caption id="pf-zones-caption">Estimated Zone Occupancy & Pressure Classification</caption>
          <thead>
            <tr>
              <th scope="col">Station / Zone</th>
              <th scope="col">Window (IST)</th>
              <th scope="col">Baseline / Arr / Dep / Exit</th>
              <th scope="col">Occupancy / Capacity</th>
              <th scope="col">Ratio</th>
              <th scope="col">Pressure Band</th>
            </tr>
          </thead>
          <tbody>
            {result.zone_estimates.map((zone) => (
              <tr key={`${zone.station_id}-${zone.zone_id}`}>
                <th scope="row" className="rf-mono">
                  {zone.station_id} / {zone.zone_id}
                </th>
                <td style={{ fontSize: "0.8rem" }}>
                  <div>{formatUtcToIstLabel(zone.window_start_utc)}</div>
                  <div className="rf-muted">to {formatUtcToIstLabel(zone.window_end_utc)}</div>
                </td>
                <td className="rf-mono">
                  {String(zone.occupancy_baseline)} / +{zone.arrivals_t} / -{zone.departures_t} / -
                  {String(zone.estimated_exits_per_window)}
                </td>
                <td className="rf-mono">
                  {String(zone.estimated_occupancy)} / {String(zone.configured_capacity)}
                </td>
                <td className="rf-mono">
                  {zone.pressure_ratio !== null ? `${(zone.pressure_ratio * 100).toFixed(1)}%` : "UNKNOWN"}
                </td>
                <td>
                  <StatusBadge
                    tone={toneForStatus(zone.pressure_band)}
                    label={zone.pressure_band}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </article>
  );
}
