import {
  formatUtcToIstLabel,
  type EngineResult,
  type PlatformflowResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";
import {
  formatRatioPercent,
  formatSignedCount,
  formatUnknownSafe,
  isMissingOrUnknown,
} from "../../utils/formatting";

export interface PlatformflowPanelProps {
  engine: EngineResult<PlatformflowResultPayload>;
}

export function PlatformflowPanel({ engine }: PlatformflowPanelProps) {
  const { result } = engine;
  const hasUnknown = result.zone_estimates.some((z) => z.pressure_band === "UNKNOWN");

  return (
    <article className="rf-card" aria-label="PLATFORMFLOW Station Zone Pressure">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
        <h3 style={{ margin: 0 }}>3. PLATFORMFLOW — {result.window_minutes}m Station Zone Pressure</h3>
        <StatusBadge tone={toneForStatus(engine.status)} label={engine.status} />
      </div>

      <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.9rem" }}>
        {engine.explanation}
      </p>

      {hasUnknown && (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.75rem" }}>
          <strong>Incomplete Zone Telemetry Guardrail:</strong> Zones missing valid baseline,
          group size, exits, or capacity remain <code>UNKNOWN</code> / <code>NOT AVAILABLE</code>{" "}
          and are never fabricated.
        </div>
      )}

      <div tabIndex={0} role="region" aria-labelledby="pf-zones-caption" className="rf-table-wrap">
        <table className="rf-table">
          <caption id="pf-zones-caption">Estimated Zone Occupancy &amp; Pressure Classification</caption>
          <thead>
            <tr>
              <th scope="col">Station / Zone</th>
              <th scope="col">Window (IST)</th>
              <th scope="col">Baseline</th>
              <th scope="col">Flows (Arr / Dep / Exits)</th>
              <th scope="col">Occupancy / Capacity</th>
              <th scope="col">Ratio</th>
              <th scope="col">Pressure Band</th>
            </tr>
          </thead>
          <tbody>
            {result.zone_estimates.map((zone) => {
              const baselineText = formatUnknownSafe(zone.occupancy_baseline, "UNKNOWN");
              const exitsText = isMissingOrUnknown(zone.estimated_exits_per_window)
                ? "UNKNOWN"
                : formatSignedCount(zone.estimated_exits_per_window, "-");
              const arrText = formatSignedCount(zone.arrivals_t, "+");
              const depText = formatSignedCount(zone.departures_t, "-");
              const occText = formatUnknownSafe(zone.estimated_occupancy, "UNKNOWN");
              const capText = formatUnknownSafe(zone.configured_capacity, "UNKNOWN");
              const ratioText = formatRatioPercent(zone.pressure_ratio, "NOT AVAILABLE");

              return (
                <tr key={`${zone.station_id}-${zone.zone_id}`}>
                  <th scope="row" className="rf-mono">
                    {zone.station_id} / {zone.zone_id}
                  </th>
                  <td data-label="Window (IST)" style={{ fontSize: "0.8rem" }}>
                    <div>{formatUtcToIstLabel(zone.window_start_utc)}</div>
                    <div className="rf-muted">to {formatUtcToIstLabel(zone.window_end_utc)}</div>
                  </td>
                  <td data-label="Baseline" className="rf-mono">
                    {baselineText}
                  </td>
                  <td data-label="Flows (Arr / Dep / Exits)" className="rf-mono">
                    {arrText} / {depText} / {exitsText}
                  </td>
                  <td data-label="Occupancy / Capacity" className="rf-mono">
                    {occText} / {capText}
                  </td>
                  <td data-label="Ratio" className="rf-mono">
                    {ratioText}
                  </td>
                  <td data-label="Pressure Band">
                    <StatusBadge
                      tone={toneForStatus(zone.pressure_band)}
                      label={zone.pressure_band}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <details className="rf-details" style={{ marginBlockStart: "0.75rem" }}>
        <summary>Calculation Reason Codes &amp; Field Units</summary>
        <div className="rf-details-body rf-stack" style={{ gap: "0.5rem" }}>
          <ul className="rf-bullet-list rf-mono" style={{ fontSize: "0.78rem" }}>
            {result.zone_estimates.map((zone) => (
              <li key={`${zone.station_id}-${zone.zone_id}-reason`}>
                {zone.station_id}/{zone.zone_id}:{" "}
                {formatUnknownSafe(zone.reason_code, "UNKNOWN")} (group size:{" "}
                {formatUnknownSafe(zone.average_group_size, "UNKNOWN")})
              </li>
            ))}
          </ul>
          {result.field_units && (
            <div className="rf-muted" style={{ fontSize: "0.8rem" }}>
              {Object.entries(result.field_units).map(([field, unit]) => (
                <div key={field}>
                  <code>{field}</code>: {unit}
                </div>
              ))}
            </div>
          )}
        </div>
      </details>
    </article>
  );
}
