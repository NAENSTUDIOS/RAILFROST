import React from "react";

interface NetworkControlBoardProps {
  networkState: Record<string, unknown> | null;
  loading?: boolean;
  error?: string | null;
  onAdvanceClock?: (minutes: number) => void;
  showOperatorDetails?: boolean;
}

export const NetworkControlBoard: React.FC<NetworkControlBoardProps> = ({
  networkState,
  loading = false,
  error = null,
  onAdvanceClock,
  showOperatorDetails = false,
}) => {
  if (loading && !networkState) {
    return (
      <section className="panel" aria-label="Railway Network Digital Twin">
        <p className="muted">Loading synthetic railway network state...</p>
      </section>
    );
  }

  if (error) {
    return (
      <section className="panel" aria-label="Railway Network Digital Twin">
        <p className="error-text" role="alert">
          {error}
        </p>
      </section>
    );
  }

  if (!networkState) {
    return null;
  }

  const clock = (networkState.clock as Record<string, unknown>) ?? {};
  const stations = (networkState.stations as Array<Record<string, unknown>>) ?? [];
  const runs = (networkState.runs as Array<Record<string, unknown>>) ?? [];
  const blocks = (networkState.blocks as Array<Record<string, unknown>>) ?? [];
  const levelCrossings = (networkState.level_crossings as Array<Record<string, unknown>>) ?? [];
  const consignments = (networkState.consignments as Array<Record<string, unknown>>) ?? [];
  const crossingsLog = (networkState.crossings_log as Array<Record<string, unknown>>) ?? [];

  return (
    <section className="panel" aria-label="Railway Network Digital Twin">
      <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.75rem" }}>
        <div>
          <h2 style={{ margin: 0 }}>Synthetic Indian Railway Network &amp; Control Chart</h2>
          <p className="muted" style={{ margin: "0.25rem 0 0" }}>
            Operating Clock: <strong>{String(clock.sim_time_utc ?? "UNKNOWN")}</strong> · Service Date:{" "}
            <strong>{String(clock.service_date ?? "UNKNOWN")}</strong> ·{" "}
            <span className="badge">DEMO_DATA</span>
          </p>
        </div>
        {onAdvanceClock && (
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onAdvanceClock(15)}
          >
            Advance Operating Clock (+15 min)
          </button>
        )}
      </div>

      {/* Control-Office Time-Distance / Station Progression Chart */}
      <div style={{ marginTop: "1rem", overflowX: "auto" }}>
        <svg
          role="img"
          aria-label="Control office time-distance train graph"
          viewBox="0 0 720 180"
          style={{ width: "100%", maxWidth: "720px", height: "auto", background: "#0f172a", borderRadius: "8px", padding: "8px" }}
        >
          {stations.map((stn, idx) => {
            const x = 60 + idx * 145;
            return (
              <g key={String(stn.station_id)}>
                <line x1={x} y1={24} x2={x} y2={145} stroke="#334155" strokeDasharray="3 3" />
                <text x={x} y={16} fill="#cbd5e1" fontSize="10" textAnchor="middle">
                  {String(stn.station_code ?? stn.station_id)}
                </text>
              </g>
            );
          })}
          {runs.map((run, rIdx) => {
            const y = 42 + rIdx * 26;
            const stnIdx = Math.max(
              0,
              stations.findIndex((s) => s.station_id === run.current_station_id)
            );
            const cx = 60 + stnIdx * 145;
            const isFreight = String(run.train_class ?? "").startsWith("FREIGHT");
            const color = isFreight ? "#f59e0b" : "#38bdf8";
            return (
              <g key={String(run.run_id)}>
                <line x1={60} y1={y} x2={cx} y2={y} stroke={color} strokeWidth={2.5} />
                <circle cx={cx} cy={y} r={5} fill={color} />
                <text x={cx + 8} y={y + 4} fill="#f8fafc" fontSize="10">
                  {String(run.train_number)} ({String(run.state)})
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Active Passenger, Freight & Operational Runs */}
      <div style={{ marginTop: "1rem", display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "1rem" }}>
        <div>
          <h3>Train Runs (Passenger, Freight &amp; Work)</h3>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {runs.map((r) => (
              <li key={String(r.run_id)} style={{ padding: "0.4rem 0", borderBottom: "1px solid rgba(148,163,184,0.2)" }}>
                <strong>{String(r.train_number)}</strong> · {String(r.train_class)} ·{" "}
                <span>{String(r.state)}</span> · Station: {String(r.current_station_id)} · Delay:{" "}
                {String(r.delay_minutes ?? 0)}m
              </li>
            ))}
          </ul>
        </div>

        <div>
          <h3>Freight Consignments &amp; Rakes</h3>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {consignments.map((c) => (
              <li key={String(c.consignment_id)} style={{ padding: "0.4rem 0", borderBottom: "1px solid rgba(148,163,184,0.2)" }}>
                <strong>{String(c.rake_id)}</strong> ({String(c.wagon_count)} {String(c.wagon_type)}) ·{" "}
                {String(c.origin_terminal_id)} → {String(c.destination_terminal_id)} ·{" "}
                <span>{String(c.delivery_status)}</span>
              </li>
            ))}
          </ul>
        </div>

        <div>
          <h3>Block Sections &amp; Level Crossings</h3>
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {blocks.map((b) => (
              <li key={String(b.block_id)} style={{ padding: "0.3rem 0" }}>
                <strong>{String(b.block_id)}</strong> ({String(b.line_type)}):{" "}
                {b.occupied_by_run_id ? `OCCUPIED (${String(b.occupied_by_run_id)})` : "FREE"}
              </li>
            ))}
            {levelCrossings.map((lc) => (
              <li key={String(lc.crossing_id)} style={{ padding: "0.3rem 0" }}>
                <strong>{String(lc.crossing_id)}</strong> ({String(lc.road_name)}):{" "}
                <span>{String(lc.gate_state)}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {showOperatorDetails && crossingsLog.length > 0 && (
        <div style={{ marginTop: "1rem" }}>
          <h3>Crossing &amp; Precedence Regulation Log</h3>
          <ul>
            {crossingsLog.map((x) => (
              <li key={String(x.crossing_event_id)}>
                {String(x.event_type)} at {String(x.station_id)}: {String(x.held_run_id)} held for{" "}
                {String(x.passing_run_id)} (loop: {String(x.loop_id ?? "NONE")})
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
};
