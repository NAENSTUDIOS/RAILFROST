import { formatUtcToIstLabel, type ScenarioStatusResponse } from "../api/contracts";
import { ProvenanceBanner } from "../components/ProvenanceBanner";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";

export interface PassengerMobilePageProps {
  scenario: ScenarioStatusResponse | null;
  awsConfigured: boolean;
  isPolling: boolean;
  errorMessage: string | null;
}

export function PassengerMobilePage({
  scenario,
  awsConfigured,
  isPolling,
  errorMessage,
}: PassengerMobilePageProps) {
  const bundle = scenario?.bundle ?? null;
  const fogcast = bundle?.engines.fogcast.result;
  const fogbridge = bundle?.engines.fogbridge.result;
  const journeyguard = bundle?.engines.journeyguard.result;
  const alertGate = bundle?.engines.alert_gate.result;

  return (
    <div className="rf-mobile-frame rf-stack" aria-label="Passenger Mobile Advisory Experience">
      <div className="rf-alert rf-alert--warning">
        <strong>Simulated Prototype Advisory:</strong> Not connected to official NTES or CRIS live
        railway feeds. Never displays live train positions or official dispatch directives.
      </div>

      {errorMessage && (
        <div className="rf-alert rf-alert--critical" role="alert">
          {errorMessage}
        </div>
      )}

      {!scenario && (
        <section className="rf-card">
          <h2 style={{ fontSize: "1.05rem" }}>No Active Journey Scenario</h2>
          <p className="rf-muted" style={{ margin: 0 }}>
            Run a disruption scenario in <strong>Split Live Demo</strong> or{" "}
            <strong>Scenario Lab</strong> to view predicted passenger arrival windows, connection
            buffer calculations, accessible routing eligibility, and provenance transparency here.
          </p>
        </section>
      )}

      {scenario && (
        <>
          <section className="rf-card" aria-label="Journey Status Summary">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.5rem" }}>
              <h2 style={{ fontSize: "1.05rem", margin: 0 }}>Journey Summary</h2>
              <StatusBadge tone={toneForStatus(scenario.state)} label={scenario.state} />
            </div>
            <div className="rf-muted" style={{ fontSize: "0.85rem" }}>
              Scenario: <span className="rf-mono">{scenario.scenario_id}</span>
              {scenario.corridor_id ? ` | Corridor: ${scenario.corridor_id}` : ""}
            </div>
            {isPolling && (
              <p className="rf-muted" role="status" aria-live="polite" style={{ marginBlockEnd: 0 }}>
                Polling AWS DynamoDB for Worker Lambda results...
              </p>
            )}
          </section>

          {scenario.state === "FAILED" && (
            <div className="rf-alert rf-alert--critical" role="alert">
              <strong>Scenario Processing Failed:</strong>{" "}
              {scenario.failure_reason_code ?? "UNSPECIFIED_ERROR"}. Passenger recommendations are
              withheld until operator recovery completes.
            </div>
          )}

          {alertGate && (
            <section className="rf-card" aria-label="Passenger Information Notice">
              <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.5rem" }}>
                <h3 style={{ margin: 0, fontSize: "1rem" }}>Alert Gate Decision</h3>
                <StatusBadge tone={toneForStatus(alertGate.decision)} label={alertGate.decision} />
              </div>

              {alertGate.decision === "SUPPRESS" && (
                <div className="rf-alert rf-alert--critical" role="alert">
                  <strong>Advisory Withheld (SUPPRESS):</strong> Data is{" "}
                  <code>{alertGate.overall_freshness_status}</code> or conflicted; passenger
                  guidance is suppressed rather than issuing outdated estimates.
                </div>
              )}

              {alertGate.decision === "REVIEW_REQUIRED" && (
                <div className="rf-alert rf-alert--warning" role="status">
                  <strong>Station Support Verification Required:</strong> Incomplete freshness or
                  unverified accessibility path requires station team verification before dispatch.
                </div>
              )}

              <p style={{ marginBlock: "0.5rem" }}>{bundle?.engines.alert_gate.explanation}</p>
              <div className="rf-row">
                <StatusBadge
                  tone={alertGate.notification_eligible ? "safe" : "warning"}
                  label={
                    alertGate.notification_eligible
                      ? "PASSENGER NOTICE ELIGIBLE"
                      : "NOTICE NOT ELIGIBLE"
                  }
                />
                <StatusBadge tone="neutral" label={alertGate.dispatch_status} />
              </div>
            </section>
          )}

          {fogbridge && (
            <section className="rf-card" aria-label="Transfer Connection Risk">
              <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.5rem" }}>
                <h3 style={{ margin: 0, fontSize: "1rem" }}>Connection Buffer</h3>
                <StatusBadge tone={toneForStatus(fogbridge.risk_band)} label={fogbridge.risk_band} />
              </div>
              <p className="rf-mono" style={{ marginBlockStart: 0, fontSize: "0.84rem" }}>
                {fogbridge.from_service_id} &rarr; {fogbridge.to_service_id} @{" "}
                {fogbridge.transfer_station_id}
              </p>
              <div className="rf-stack" style={{ gap: "0.3rem", fontSize: "0.88rem" }}>
                <div>
                  Predicted Arrival:{" "}
                  <strong>{formatUtcToIstLabel(fogbridge.predicted_arrival_utc)}</strong>
                </div>
                <div>
                  Connecting Departure:{" "}
                  <strong>{formatUtcToIstLabel(fogbridge.connecting_departure_utc)}</strong>
                </div>
                <div>
                  Remaining Transfer / Buffer:{" "}
                  <span className="rf-mono">
                    {String(fogbridge.remaining_transfer_minutes)}m / buffer{" "}
                    {String(fogbridge.buffer_after_minimum)}m
                  </span>
                </div>
              </div>
              <p className="rf-muted" style={{ marginBlockEnd: 0, fontSize: "0.78rem" }}>
                {fogbridge.threshold_disclaimer}
              </p>
            </section>
          )}

          {fogcast && (
            <section className="rf-card" aria-label="Affected Service Arrival Windows">
              <h3 style={{ fontSize: "1rem", marginBlockEnd: "0.5rem" }}>
                Predicted vs Baseline Arrival Windows
              </h3>
              <ul style={{ margin: 0, paddingInlineStart: "1.1rem" }}>
                {fogcast.leg_estimates.slice(0, 4).map((leg) => (
                  <li key={`${leg.service_id}-${leg.leg_index}`} style={{ marginBlockEnd: "0.45rem" }}>
                    <div className="rf-mono" style={{ fontSize: "0.8rem" }}>
                      {leg.service_id} ({leg.from_station_id} &rarr; {leg.to_station_id})
                    </div>
                    <div style={{ fontSize: "0.84rem" }}>
                      Baseline: {formatUtcToIstLabel(leg.scheduled_arrival_utc)}
                    </div>
                    <div style={{ fontSize: "0.84rem" }}>
                      Predicted: <strong>{formatUtcToIstLabel(leg.predicted_arrival_utc)}</strong>{" "}
                      (+{String(leg.estimated_delay_minutes)} min)
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {journeyguard && alertGate && (
            <section className="rf-card" aria-label="Accessible Station Routing">
              <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.5rem" }}>
                <h3 style={{ margin: 0, fontSize: "1rem" }}>Station Accessibility Route</h3>
                <StatusBadge
                  tone={toneForStatus(journeyguard.route_status)}
                  label={journeyguard.route_status}
                />
              </div>
              {alertGate.route_guidance.included && alertGate.route_guidance.steps.length > 0 ? (
                <ol style={{ margin: 0, paddingInlineStart: "1.2rem" }}>
                  {alertGate.route_guidance.steps.map((step) => (
                    <li key={step.edge_id} style={{ fontSize: "0.86rem", marginBlockEnd: "0.3rem" }}>
                      {step.from_node} &rarr; {step.to_node} ({step.walk_minutes} min, zone{" "}
                      {step.target_zone_id}: {step.target_pressure_band})
                    </li>
                  ))}
                </ol>
              ) : (
                <div className="rf-alert rf-alert--warning">
                  <strong>No Verified Route Published:</strong> {alertGate.route_guidance.note}
                </div>
              )}
            </section>
          )}

          {alertGate?.crowd_advisory.included && (
            <section className="rf-card" aria-label="Station Zone Crowd Context">
              <h3 style={{ fontSize: "1rem", marginBlockEnd: "0.35rem" }}>Crowd Advisory</h3>
              <p style={{ margin: 0, fontSize: "0.86rem" }}>{alertGate.crowd_advisory.summary}</p>
            </section>
          )}

          <ProvenanceBanner
            provenance={scenario.provenance}
            awsConnected={awsConfigured}
            title="Passenger Provenance & Freshness"
          />
        </>
      )}
    </div>
  );
}
