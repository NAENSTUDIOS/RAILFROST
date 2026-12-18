import { useEffect, useState, type FormEvent } from "react";
import type { RailfrostApiClient } from "../api/client";
import {
  isAuthorizedOperatorSession,
  type CognitoOperatorAuthClient,
  type OperatorSession,
} from "../api/cognitoAuth";
import {
  DEFAULT_SIMULATION_MAX_CYCLES,
  MAX_SIMULATION_CYCLES_CAP,
  MIN_SIMULATION_INTERVAL_SECONDS,
  formatUtcToIstLabel,
  type SimulationCatalogResponse,
  type SimulationRunBundleResponse,
  type StartSimulationResponse,
} from "../api/contracts";
import { translateApiError, type TranslatedApiError } from "../api/errorMessages";
import { CognitoAuthCard } from "../components/CognitoAuthCard";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
import { PassengerMobilePage } from "./PassengerMobilePage";
import { formatMinutesText, formatRatioPercent, formatUnknownSafe } from "../utils/formatting";

export interface SimulationStudioPageProps {
  apiClient: RailfrostApiClient;
  authClient: CognitoOperatorAuthClient;
  session: OperatorSession | null;
  onSessionChange: (next: OperatorSession | null) => void;
  activeRun: SimulationRunBundleResponse | null;
  catalog: SimulationCatalogResponse | null;
  onRefreshCatalog: () => Promise<void>;
  onSelectRun: (runId: string) => Promise<void>;
  onRunStarted: (started: StartSimulationResponse) => void;
}

export function SimulationStudioPage({
  apiClient,
  authClient,
  session,
  onSessionChange,
  activeRun,
  catalog,
  onRefreshCatalog,
  onSelectRun,
  onRunStarted,
}: SimulationStudioPageProps) {
  const cognitoSummary = authClient.getConfigSummary();
  const isOperatorAuthorized = isAuthorizedOperatorSession(
    session,
    cognitoSummary.designatedOperatorUsername,
    cognitoSummary.commandClientId
  );
  const [maxCycles, setMaxCycles] = useState(DEFAULT_SIMULATION_MAX_CYCLES);
  const [intervalSeconds, setIntervalSeconds] = useState(MIN_SIMULATION_INTERVAL_SECONDS);
  const [initialTemplateId, setInitialTemplateId] = useState("TPL-02");
  const [isBusy, setIsBusy] = useState(false);
  const [studioError, setStudioError] = useState<TranslatedApiError | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [transientJourneyCode, setTransientJourneyCode] = useState<string | null>(null);

  useEffect(() => {
    if (!isOperatorAuthorized) {
      setTransientJourneyCode(null);
    }
  }, [isOperatorAuthorized]);

  useEffect(() => {
    if (isOperatorAuthorized && apiClient.isConfigured() && !catalog) {
      setIsBusy(true);
      void onRefreshCatalog()
        .catch((err) => setStudioError(translateApiError(err)))
        .finally(() => setIsBusy(false));
    }
  }, [isOperatorAuthorized, apiClient, catalog, onRefreshCatalog]);

  async function handleStart(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isOperatorAuthorized || !session) return;
    setStudioError(null);
    setStatusNotice(null);
    setIsBusy(true);
    try {
      const started = await apiClient.startSimulation(
        {
          max_cycles: Math.max(1, Math.min(MAX_SIMULATION_CYCLES_CAP, maxCycles)),
          interval_seconds: Math.max(MIN_SIMULATION_INTERVAL_SECONDS, Math.min(900, intervalSeconds)),
          initial_template_id: initialTemplateId,
        },
        session.idToken
      );
      setStatusNotice(
        `Run ${started.run_id} accepted (max ${started.max_cycles} cycles, ${started.interval_seconds}s SQS interval).`
      );
      setTransientJourneyCode(started.journey_access_code);
      onRunStarted(started);
      await Promise.all([onRefreshCatalog(), onSelectRun(started.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  async function handleStop() {
    if (!isOperatorAuthorized || !session || !activeRun) return;
    setStudioError(null);
    setIsBusy(true);
    try {
      const stopped = await apiClient.stopSimulation(activeRun.meta.run_id, session.idToken);
      setStatusNotice(`Emergency stop recorded for ${stopped.run_id} (${stopped.state}). Active lock released.`);
      await Promise.all([onRefreshCatalog(), onSelectRun(stopped.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  async function handlePause() {
    if (!isOperatorAuthorized || !session || !activeRun) return;
    setStudioError(null);
    setIsBusy(true);
    try {
      const paused = await apiClient.pauseSimulation(activeRun.meta.run_id, session.idToken);
      setStatusNotice(`Simulation ${paused.run_id} PAUSED cleanly at cycle ${paused.current_cycle}/${paused.max_cycles}.`);
      await Promise.all([onRefreshCatalog(), onSelectRun(paused.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  async function handleResume() {
    if (!isOperatorAuthorized || !session || !activeRun) return;
    setStudioError(null);
    setIsBusy(true);
    try {
      const resumed = await apiClient.resumeSimulation(activeRun.meta.run_id, session.idToken);
      setStatusNotice(
        `Resumed ${resumed.run_id} (${resumed.state}) — queuing Cycle ${resumed.next_cycle_index ?? resumed.current_cycle + 1}/${resumed.max_cycles}.`
      );
      await Promise.all([onRefreshCatalog(), onSelectRun(resumed.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  const cycles = activeRun?.cycles ?? [];
  const latestCycle = cycles.length > 0 ? cycles[cycles.length - 1] : null;
  const cycleState = latestCycle?.artifacts.STATE;
  const templates = catalog?.incident_templates ?? [];
  const dlqSimulationCycles = (catalog?.dlq_simulation_cycles ?? []).filter(
    (d) => d.manual_recovery_required !== false && d.recovery_status !== "RECOVERED_RESUMED" && d.recovery_status !== "ACKNOWLEDGED_ABORTED"
  );
  const totalCohortPassengers = catalog?.passenger_cohorts?.total_passengers ?? 500;
  const activeCountRunning = activeRun?.meta.state === "RUNNING";
  const activeCountPaused = activeRun?.meta.state === "PAUSED";

  async function handleRecoverDlq(runId: string, dlqSk?: string) {
    if (!isOperatorAuthorized || !session || !dlqSk) return;
    setStudioError(null);
    setIsBusy(true);
    try {
      const recovered = await apiClient.recoverSimulationDlq(runId, session.idToken, {
        note: "Operator verified simulation DLQ record and authorized durable cycle recovery.",
        dlq_sk: dlqSk,
      });
      setStatusNotice(
        `Recovered ${recovered.run_id} from DLQ (Cycle ${recovered.next_cycle_index ?? recovered.current_cycle + 1}, dispatch=${recovered.dispatch_status ?? "DISPATCHED"}).`
      );
      await Promise.all([onRefreshCatalog(), onSelectRun(recovered.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  async function handleAbortDlq(runId: string, dlqSk?: string) {
    if (!isOperatorAuthorized || !session) return;
    setStudioError(null);
    setIsBusy(true);
    try {
      const stopped = await apiClient.stopSimulation(runId, session.idToken, {
        note: "Operator aborted simulation run and acknowledged DLQ record.",
        dlq_sk: dlqSk,
      });
      setStatusNotice(`Aborted ${stopped.run_id} and acknowledged DLQ record.`);
      await Promise.all([onRefreshCatalog(), onSelectRun(stopped.run_id)]);
    } catch (err) {
      setStudioError(translateApiError(err));
    } finally {
      setIsBusy(false);
    }
  }

  return (
    <div className="rf-stack" aria-label="Autonomous Simulation Studio" aria-busy={isBusy}>
      <CognitoAuthCard
        authClient={authClient}
        session={session}
        onSessionChange={onSessionChange}
        mode="operator"
        extraAuthActions={
          isOperatorAuthorized ? (
            <button
              type="button"
              className="rf-btn"
              disabled={isBusy || !apiClient.isConfigured()}
              onClick={() => {
                setStudioError(null);
                void onRefreshCatalog().catch((err) => setStudioError(translateApiError(err)));
              }}
            >
              Refresh Catalog &amp; Active Run
            </button>
          ) : null
        }
      />

      {studioError && (
        <div className="rf-alert rf-alert--critical" role="alert">
          <strong>{studioError.title}:</strong> {studioError.userMessage}
        </div>
      )}
      {statusNotice && (
        <div className="rf-alert rf-alert--safe" role="status">
          {statusNotice}
        </div>
      )}

      {!isOperatorAuthorized ? (
        <section className="rf-card">
          <h2 style={{ marginBlockStart: 0 }}>Simulation Studio Locked</h2>
          <p className="rf-muted" style={{ marginBlockEnd: 0 }}>
            Unlock the Command Center with an authorized one-time Access Code above to access
            bounded operational corridor simulations.
          </p>
        </section>
      ) : (
        <>
          {/* 1. Autonomous Simulation Controller Controls */}
          <section className="rf-card" aria-label="Bounded Simulation Loop Controls">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
              <div>
                <h2 style={{ margin: 0 }}>Autonomous Simulation Studio</h2>
                <p className="rf-muted" style={{ margin: "0.2rem 0 0", fontSize: "0.84rem" }}>
                  5 Train Services · 2 Interchange Platforms · {totalCohortPassengers} Synthetic Aggregate
                  Passengers · 20 Disruption Templates
                </p>
              </div>
              {activeRun && (
                <StatusBadge
                  tone={toneForStatus(activeRun.meta.state)}
                  label={`${activeRun.meta.state} · CYCLE ${activeRun.meta.current_cycle}/${activeRun.meta.max_cycles}`}
                />
              )}
            </div>

            <form onSubmit={(e) => void handleStart(e)} className="rf-stack" style={{ gap: "0.75rem" }}>
              <div className="rf-card-grid">
                <div className="rf-form-group">
                  <label htmlFor="rf-sim-template">Initial Incident Template (20 Approved)</label>
                  <select
                    id="rf-sim-template"
                    className="rf-select"
                    value={initialTemplateId}
                    onChange={(e) => setInitialTemplateId(e.target.value)}
                  >
                    {templates.length > 0 ? (
                      templates.map((tpl) => (
                        <option key={tpl.template_id} value={tpl.template_id}>
                          {tpl.template_id}: {tpl.title} ({tpl.severity})
                        </option>
                      ))
                    ) : (
                      <option value="TPL-02">TPL-02: Dense Trunk Fog — AT_RISK + Lift UNKNOWN</option>
                    )}
                  </select>
                </div>

                <div className="rf-form-group">
                  <label htmlFor="rf-sim-max-cycles">
                    Max Cycles (Default {DEFAULT_SIMULATION_MAX_CYCLES}, Cap {MAX_SIMULATION_CYCLES_CAP})
                  </label>
                  <input
                    id="rf-sim-max-cycles"
                    type="number"
                    min={1}
                    max={MAX_SIMULATION_CYCLES_CAP}
                    className="rf-input"
                    value={maxCycles}
                    onChange={(e) => setMaxCycles(Number(e.target.value) || DEFAULT_SIMULATION_MAX_CYCLES)}
                  />
                </div>

                <div className="rf-form-group">
                  <label htmlFor="rf-sim-interval">
                    SQS Cycle Interval Seconds (Min {MIN_SIMULATION_INTERVAL_SECONDS}s)
                  </label>
                  <input
                    id="rf-sim-interval"
                    type="number"
                    min={MIN_SIMULATION_INTERVAL_SECONDS}
                    max={900}
                    className="rf-input"
                    value={intervalSeconds}
                    onChange={(e) => setIntervalSeconds(Number(e.target.value) || MIN_SIMULATION_INTERVAL_SECONDS)}
                  />
                </div>
              </div>

              <div className="rf-row" style={{ justifyContent: "space-between" }}>
                <div className="rf-row">
                  <button
                    type="submit"
                    className="rf-btn rf-btn--primary"
                    disabled={isBusy || activeCountRunning || activeCountPaused || !apiClient.isConfigured()}
                  >
                    {activeCountRunning
                      ? "Simulation Currently Running..."
                      : activeCountPaused
                        ? "Simulation Paused"
                        : "Start Bounded Simulation"}
                  </button>
                  {activeRun && activeCountRunning && (
                    <button
                      type="button"
                      className="rf-btn"
                      disabled={isBusy}
                      onClick={() => void handlePause()}
                    >
                      Pause Simulation
                    </button>
                  )}
                  {activeRun && activeCountPaused && (
                    <button
                      type="button"
                      className="rf-btn rf-btn--primary"
                      disabled={isBusy}
                      onClick={() => void handleResume()}
                    >
                      Resume Simulation
                    </button>
                  )}
                  {activeRun && (activeCountRunning || activeCountPaused) && (
                    <button
                      type="button"
                      className="rf-btn"
                      style={{ borderColor: "var(--rf-status-critical)", color: "var(--rf-status-critical)" }}
                      disabled={isBusy}
                      onClick={() => void handleStop()}
                    >
                      Emergency Stop Run
                    </button>
                  )}
                </div>

                {transientJourneyCode && (
                  <div className="rf-row" role="status" aria-label="One-time Journey Access Code">
                    <span className="rf-pill rf-pill--cyan">
                      One-Time Journey Code: <strong className="rf-mono">{transientJourneyCode}</strong>
                    </span>
                    <button
                      type="button"
                      className="rf-btn"
                      onClick={() => setTransientJourneyCode(null)}
                    >
                      Dismiss Code
                    </button>
                  </div>
                )}
              </div>
            </form>

            {dlqSimulationCycles.length > 0 && (
              <div className="rf-alert rf-alert--critical" role="region" aria-label="Simulation Cycle DLQ Recovery" style={{ marginBlockStart: "0.75rem" }}>
                <strong>Exhausted Simulation Cycles (DLQ):</strong>{" "}
                {dlqSimulationCycles.length} failed cycle event(s) require manual operator recovery or abort.
                <ul className="rf-clean-list" style={{ marginBlockStart: "0.55rem" }}>
                  {dlqSimulationCycles.map((item) => (
                    <li key={item.dlq_sk ?? `${item.run_id}-${item.cycle_event_id}`} className="rf-list-row">
                      <div className="rf-mono" style={{ fontSize: "0.82rem" }}>
                        {item.run_id} · Cycle {item.cycle_index} · {item.reason_code} (Receives: {item.receive_count})
                      </div>
                      <div className="rf-row">
                        <button
                          type="button"
                          className="rf-btn rf-btn--primary"
                          disabled={isBusy}
                          onClick={() => void handleRecoverDlq(item.run_id, item.dlq_sk)}
                        >
                          Recover &amp; Re-queue Cycle
                        </button>
                        <button
                          type="button"
                          className="rf-btn rf-btn--danger"
                          disabled={isBusy}
                          onClick={() => void handleAbortDlq(item.run_id, item.dlq_sk)}
                        >
                          Abort &amp; Acknowledge
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>

          {/* 2. Live Synchronized Split View: 5 Trains, 2 Platforms, 500 Passengers + Passenger Mobile Preview */}
          {activeRun && (
            <div className="rf-split-grid">
              <section className="rf-stack rf-lane rf-lane--operator" aria-label="Active Cycle Corridor State">
                <div className="rf-row" style={{ justifyContent: "space-between" }}>
                  <h3 style={{ margin: 0 }}>
                    Cycle State ({activeRun.meta.run_id} · v{activeRun.meta.state_version ?? 1} · Updated{" "}
                    {formatUtcToIstLabel(activeRun.meta.updated_at)})
                  </h3>
                  {activeCountRunning && <StatusBadge tone="cyan" label="AUTO-REFRESH ACTIVE" />}
                </div>

                {!cycleState ? (
                  <div className="rf-card">
                    <p className="rf-muted" style={{ margin: 0 }}>
                      Cycle 1 queued on SQS. Live state for 5 trains, 2 platforms, and 500 synthetic
                      passengers will populate automatically as soon as the controller commits Cycle 1.
                    </p>
                  </div>
                ) : (
                  <>
                    <div className="rf-card">
                      <h4 style={{ marginBlockStart: 0 }}>5 Corridor Train Services</h4>
                      <div className="rf-table-wrap" tabIndex={0}>
                        <table className="rf-table">
                          <thead>
                            <tr>
                              <th scope="col">Service</th>
                              <th scope="col">Disrupted</th>
                              <th scope="col">Seed Delay</th>
                              <th scope="col">FOGCAST Hub Delay</th>
                            </tr>
                          </thead>
                          <tbody>
                            {cycleState.trains.map((tr) => (
                              <tr key={tr.service_id}>
                                <th scope="row" className="rf-mono">{tr.service_id}</th>
                                <td>
                                  <StatusBadge
                                    tone={tr.disrupted ? "warning" : "safe"}
                                    label={tr.disrupted ? "AFFECTED" : "NOMINAL"}
                                  />
                                </td>
                                <td>{formatMinutesText(tr.seed_delay_minutes)}</td>
                                <td>{formatMinutesText(tr.predicted_hub_delay_minutes)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>

                    <div className="rf-card">
                      <h4 style={{ marginBlockStart: 0 }}>2 Interchange Platforms &amp; 500 Synthetic Passengers</h4>
                      <div className="rf-card-grid" style={{ marginBlockEnd: "0.75rem" }}>
                        {cycleState.platforms.map((pf) => (
                          <div key={pf.zone_id} className="rf-stat">
                            <span className="rf-stat-label">{pf.zone_id}</span>
                            <span className="rf-stat-value">{formatRatioPercent(pf.pressure_ratio, "UNKNOWN")}</span>
                            <span className="rf-muted" style={{ fontSize: "0.78rem" }}>
                              Band: {formatUnknownSafe(pf.pressure_band)} · Est {formatUnknownSafe(pf.estimated_occupancy)} /{" "}
                              {formatUnknownSafe(pf.configured_capacity)}
                            </span>
                          </div>
                        ))}
                      </div>
                      <div className="rf-row" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
                        <StatusBadge tone="neutral" label={`TOTAL: ${cycleState.passenger_summary.total_passengers ?? 500}`} />
                        <StatusBadge tone="critical" label={`AT_RISK: ${cycleState.passenger_summary.at_risk_passengers ?? 0}`} />
                        <StatusBadge tone="warning" label={`TIGHT: ${cycleState.passenger_summary.tight_passengers ?? 0}`} />
                        <StatusBadge tone="safe" label={`SAFE: ${cycleState.passenger_summary.safe_passengers ?? 0}`} />
                        <StatusBadge tone="safe" label={`PASSENGER_INFO: ${cycleState.passenger_summary.eligible_notice_passengers ?? 0}`} />
                        <StatusBadge tone="warning" label={`REVIEW_REQUIRED: ${cycleState.passenger_summary.review_required_passengers ?? 0}`} />
                      </div>
                    </div>
                  </>
                )}
              </section>

              <aside className="rf-stack rf-lane rf-lane--passenger" aria-label="Synchronized Passenger Portal Preview">
                <div className="rf-lane-header">
                  <div>
                    <h3 className="rf-lane-title" style={{ margin: 0 }}>Synchronized Passenger View</h3>
                    <p className="rf-muted rf-lane-subtitle">
                      Live projected view with AWS, SageMaker, Bedrock &amp; hash traces strictly removed
                    </p>
                  </div>
                </div>
                <PassengerMobilePage
                  scenario={null}
                  isPolling={activeCountRunning}
                  isPreview={true}
                  passengerAdvisoryOverride={activeRun.meta.latest_passenger_view ?? null}
                />
              </aside>
            </div>
          )}

          {/* 3. Full 20 Approved Disruption Templates Catalog */}
          <section className="rf-card" aria-label="Twenty Approved Disruption Templates">
            <h3 style={{ marginBlockStart: 0 }}>Approved Disruption Template Catalog ({templates.length})</h3>
            <div className="rf-table-wrap" tabIndex={0}>
              <table className="rf-table">
                <thead>
                  <tr>
                    <th scope="col">Template</th>
                    <th scope="col">Scenario Combination</th>
                    <th scope="col">Severity</th>
                    <th scope="col">Affected Trains</th>
                    <th scope="col">PF-2 Lift / Telemetry</th>
                    <th scope="col">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {templates.map((tpl) => (
                    <tr key={tpl.template_id}>
                      <th scope="row" className="rf-mono">{tpl.template_id}</th>
                      <td>{tpl.title}</td>
                      <td>
                        <StatusBadge tone={toneForStatus(String(tpl.severity))} label={String(tpl.severity)} />
                      </td>
                      <td>{tpl.disruptions.map((d) => `${d.affected_service_id} (${d.seed_delay_minutes}m)`).join(", ")}</td>
                      <td>
                        Lift: <code>{tpl.lift_pf2_status}</code> ·{" "}
                        {tpl.stale_telemetry ? "STALE_TEST" : "FRESH"}
                      </td>
                      <td>
                        <button
                          type="button"
                          className="rf-btn"
                          onClick={() => setInitialTemplateId(tpl.template_id)}
                        >
                          Use Seed
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
