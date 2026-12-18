import {
  formatUtcToIstLabel,
  type EngineResult,
  type FogbridgeResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";
import { formatMinutesText } from "../../utils/formatting";

export interface FogbridgePanelProps {
  engine: EngineResult<FogbridgeResultPayload>;
}

export function FogbridgePanel({ engine }: FogbridgePanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="FOGBRIDGE Connection Risk">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
        <h3 style={{ margin: 0 }}>2. FOGBRIDGE — Transfer Connection Buffer</h3>
        <StatusBadge tone={toneForStatus(result.risk_band)} label={result.risk_band} />
      </div>

      <dl className="rf-dl-grid" style={{ marginBlockEnd: "0.65rem" }}>
        <div>
          <dt className="rf-muted">Transfer Pair</dt>
          <dd className="rf-mono">
            {result.from_service_id} &rarr; {result.to_service_id} @ {result.transfer_station_id}
          </dd>
        </div>
        <div>
          <dt className="rf-muted">Predicted Arrival / Connecting Departure</dt>
          <dd>
            <div>Arr: {formatUtcToIstLabel(result.predicted_arrival_utc)}</div>
            <div>Dep: {formatUtcToIstLabel(result.connecting_departure_utc)}</div>
          </dd>
        </div>
        <div>
          <dt className="rf-muted">Remaining / Minimum Transfer</dt>
          <dd className="rf-mono">
            {formatMinutesText(result.remaining_transfer_minutes, { fallback: "UNKNOWN" })} /{" "}
            {formatMinutesText(result.minimum_transfer_minutes, { fallback: "UNKNOWN" })}
          </dd>
        </div>
        <div>
          <dt className="rf-muted">Buffer After Minimum</dt>
          <dd className="rf-mono" style={{ fontWeight: 700 }}>
            {formatMinutesText(result.buffer_after_minimum, { fallback: "UNKNOWN" })}
          </dd>
        </div>
      </dl>

      <details className="rf-details">
        <summary>Arithmetic Trace &amp; Threshold Disclaimer</summary>
        <div className="rf-details-body rf-stack" style={{ gap: "0.45rem" }}>
          <div className="rf-mono" style={{ fontSize: "0.82rem" }}>
            {result.arithmetic_trace}
          </div>
          <p className="rf-muted" style={{ margin: 0, fontSize: "0.82rem" }}>
            {result.threshold_disclaimer}
          </p>
        </div>
      </details>
    </article>
  );
}
