import {
  formatUtcToIstLabel,
  type EngineResult,
  type FogbridgeResultPayload,
} from "../../api/contracts";
import { StatusBadge, toneForStatus } from "../../components/StatusBadge";

export interface FogbridgePanelProps {
  engine: EngineResult<FogbridgeResultPayload>;
}

export function FogbridgePanel({ engine }: FogbridgePanelProps) {
  const { result } = engine;
  return (
    <article className="rf-card" aria-label="FOGBRIDGE Connection Risk">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
        <h3 style={{ margin: 0 }}>2. FOGBRIDGE — Transfer Connection Buffer</h3>
        <StatusBadge tone={toneForStatus(result.risk_band)} label={result.risk_band} />
      </div>

      <dl
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
          gap: "0.65rem",
          marginBlock: "0 0.75rem",
        }}
      >
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Transfer Pair
          </dt>
          <dd className="rf-mono" style={{ margin: 0 }}>
            {result.from_service_id} &rarr; {result.to_service_id} @ {result.transfer_station_id}
          </dd>
        </div>
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Predicted Arrival / Connecting Departure
          </dt>
          <dd style={{ margin: 0 }}>
            <div>Arr: {formatUtcToIstLabel(result.predicted_arrival_utc)}</div>
            <div>Dep: {formatUtcToIstLabel(result.connecting_departure_utc)}</div>
          </dd>
        </div>
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Remaining / Minimum Transfer
          </dt>
          <dd className="rf-mono" style={{ margin: 0 }}>
            {String(result.remaining_transfer_minutes)}m / {String(result.minimum_transfer_minutes)}m
          </dd>
        </div>
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Buffer After Minimum
          </dt>
          <dd className="rf-mono" style={{ margin: 0, fontWeight: 700 }}>
            {String(result.buffer_after_minimum)} min
          </dd>
        </div>
      </dl>

      <div className="rf-alert" style={{ marginBlockEnd: "0.55rem" }}>
        <strong>Arithmetic Trace:</strong>{" "}
        <span className="rf-mono">{result.arithmetic_trace}</span>
      </div>
      <p className="rf-muted" style={{ marginBlockEnd: 0, fontSize: "0.84rem" }}>
        {result.threshold_disclaimer}
      </p>
    </article>
  );
}
