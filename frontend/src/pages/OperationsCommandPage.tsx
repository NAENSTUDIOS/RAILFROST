import { useEffect, useState } from "react";
import type { RailfrostApiClient } from "../api/client";
import {
  isAuthorizedOperatorSession,
  type CognitoOperatorAuthClient,
  type OperatorSession,
} from "../api/cognitoAuth";
import {
  formatUtcToIstLabel,
  type CorridorResponse,
  type CreateScenarioRequest,
  type DisruptionSpec,
  type OperatorOverviewResponse,
  type ScenarioStatusResponse,
  type SimulationRunBundleResponse,
  type StationZonesResponse,
} from "../api/contracts";
import { translateApiError, type TranslatedApiError } from "../api/errorMessages";
import { CognitoAuthCard } from "../components/CognitoAuthCard";
import { NetworkControlBoard } from "../components/NetworkControlBoard";
import { OperatorIntelligencePanel } from "../components/OperatorIntelligencePanel";
import { ProvenanceBanner } from "../components/ProvenanceBanner";
import { ScenarioLabForm } from "../components/ScenarioLabForm";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
import type { AwsPipelineTelemetry } from "../state/scenarioState";
import { formatUnknownSafe } from "../utils/formatting";

export interface OperationsCommandPageProps {
  apiClient: RailfrostApiClient;
  authClient: CognitoOperatorAuthClient;
  session: OperatorSession | null;
  onSessionChange: (nextSession: OperatorSession | null) => void;
  activeScenario: ScenarioStatusResponse | null;
  disruptionContext?: DisruptionSpec | null;
  telemetry: AwsPipelineTelemetry;
  isPolling?: boolean;
  onSelectScenario: (scenarioId: string) => Promise<void>;
  activeSimulationRun?: SimulationRunBundleResponse | null;
  awsConfigured?: boolean;
  isSubmitting?: boolean;
  conflictTrigger?: number;
  onSubmitScenario?: (
    payload: CreateScenarioRequest,
    idempotencyKey: string
  ) => Promise<"accepted" | "conflict" | "error">;
}

export function OperationsCommandPage({
  apiClient,
  authClient,
  session,
  onSessionChange,
  activeScenario,
  disruptionContext = null,
  telemetry,
  isPolling = false,
  onSelectScenario,
  activeSimulationRun = null,
  awsConfigured = false,
  isSubmitting = false,
  conflictTrigger = 0,
  onSubmitScenario,
}: OperationsCommandPageProps) {
  const [overview, setOverview] = useState<OperatorOverviewResponse | null>(null);
  const [corridor, setCorridor] = useState<CorridorResponse | null>(null);
  const [stationZones, setStationZones] = useState<StationZonesResponse | null>(null);
  const [opsError, setOpsError] = useState<TranslatedApiError | null>(null);
  const [isLoadingOps, setIsLoadingOps] = useState(false);

  const cognitoSummary = authClient.getConfigSummary();
  const isOperatorAuthorized = isAuthorizedOperatorSession(
    session,
    cognitoSummary.designatedOperatorUsername,
    cognitoSummary.commandClientId
  );

  const [operatorNote, setOperatorNote] = useState(
    "Operator review verified against AWS SQS/DynamoDB pipeline evidence."
  );
  const [actionResultMessage, setActionResultMessage] = useState<string | null>(null);
  const [isSubmittingAction, setIsSubmittingAction] = useState(false);
  const [networkState, setNetworkState] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    if (!isOperatorAuthorized || !awsConfigured) return;
    let active = true;
    apiClient
      .fetchPublicNetworkState()
      .then((data) => {
        if (active) setNetworkState(data);
      })
      .catch(() => {
        // Non-blocking: existing overview/scenario panels remain functional
      });
    return () => {
      active = false;
    };
  }, [isOperatorAuthorized, awsConfigured, apiClient]);

  async function handleAdvanceClock(minutes: number) {
    if (!session?.idToken) return;
    try {
      const updated = await apiClient.advanceOperatorNetwork(minutes, session.idToken);
      setNetworkState(updated);
    } catch (err) {
      setOpsError(translateApiError(err));
    }
  }

  function handleSessionChange(nextSession: OperatorSession | null) {
    if (!nextSession) {
      setOverview(null);
      setActionResultMessage(null);
    }
    setOpsError(null);
    onSessionChange(nextSession);
  }

  async function loadCorridorAndZones() {
    setOpsError(null);
    setIsLoadingOps(true);
    try {
      const [cor, zones] = await Promise.all([
        apiClient.getCorridor("DEMO-FOG-CORRIDOR-1"),
        apiClient.getStationZones("DEMO-STN-03"),
      ]);
      setCorridor(cor);
      setStationZones(zones);
    } catch (err) {
      setOpsError(translateApiError(err));
    } finally {
      setIsLoadingOps(false);
    }
  }

  async function loadOperatorOverview() {
    if (!session || !isOperatorAuthorized) {
      setOpsError({
        title: "Designated Operator Authorization Required",
        userMessage:
          "Unlock Command Center with the designated operator access code (OperatorCommandClient + 'operator' group).",
        passengerMessage: "Operator access required.",
        category: "auth",
        isRetryable: false,
        isIdempotencyConflict: false,
      });
      return;
    }
    setOpsError(null);
    setIsLoadingOps(true);
    try {
      const [ov, cor, zones] = await Promise.all([
        apiClient.getOperatorOverview(session.idToken, 25),
        apiClient.getCorridor("DEMO-FOG-CORRIDOR-1"),
        apiClient.getStationZones("DEMO-STN-03"),
      ]);
      setOverview(ov);
      setCorridor(cor);
      setStationZones(zones);
    } catch (err) {
      setOpsError(translateApiError(err));
    } finally {
      setIsLoadingOps(false);
    }
  }

  async function triggerOperatorAction(
    action: "ACKNOWLEDGE" | "REPLAY_DUPLICATE_EVENT" | "REPROCESS_FAILED_SCENARIO"
  ) {
    if (!session || !isOperatorAuthorized) {
      setOpsError({
        title: "Designated Operator Role Required",
        userMessage:
          "Designated Command Center operator identity, 'operator' group, and CUSTOM_AUTH session are required.",
        passengerMessage: "Operator access required.",
        category: "auth",
        isRetryable: false,
        isIdempotencyConflict: false,
      });
      return;
    }
    if (!activeScenario) {
      setOpsError({
        title: "No Scenario Selected",
        userMessage: "Select or inspect a scenario first before triggering an operator action.",
        passengerMessage: "No scenario selected.",
        category: "validation",
        isRetryable: false,
        isIdempotencyConflict: false,
      });
      return;
    }
    if (!operatorNote.trim()) {
      setOpsError({
        title: "Audit Note Required",
        userMessage: "Enter a non-PII operator review note before recording an acknowledgement.",
        passengerMessage: "Audit note required.",
        category: "validation",
        isRetryable: false,
        isIdempotencyConflict: false,
      });
      return;
    }
    setOpsError(null);
    setActionResultMessage(null);
    setIsSubmittingAction(true);
    try {
      const res = await apiClient.acknowledgeScenario(
        activeScenario.scenario_id,
        { action, note: operatorNote.trim() },
        session.idToken
      );
      if (action === "REPLAY_DUPLICATE_EVENT") {
        setActionResultMessage(
          `Replayed exact original event_id ${res.replayed_event_id ?? "UNKNOWN"} (EventBridge ID ${res.eventbridge_event_id ?? "UNKNOWN"}) to prove Worker Powertools idempotency.`
        );
      } else if (action === "REPROCESS_FAILED_SCENARIO") {
        setActionResultMessage(
          `Reopened FAILED scenario -> ACCEPTED with recovery event_id ${res.recovery_event_id ?? "UNKNOWN"}.`
        );
      } else {
        setActionResultMessage(
          `Acknowledgement recorded at ${formatUtcToIstLabel(res.acknowledged_at)}.`
        );
      }
      await Promise.all([onSelectScenario(activeScenario.scenario_id), loadOperatorOverview()]);
    } catch (err) {
      setOpsError(translateApiError(err));
    } finally {
      setIsSubmittingAction(false);
    }
  }

  return (
    <div className="rf-stack" aria-label="Operations Command Center" aria-busy={isLoadingOps || isSubmittingAction}>
      <CognitoAuthCard
        authClient={authClient}
        session={session}
        onSessionChange={handleSessionChange}
        mode="operator"
        extraUnauthActions={
          <button
            type="button"
            className="rf-btn"
            disabled={isLoadingOps || !apiClient.isConfigured()}
            onClick={() => void loadCorridorAndZones()}
          >
            Load Public Corridor &amp; Zone Fixtures (S3)
          </button>
        }
        extraAuthActions={
          isOperatorAuthorized ? (
            <button
              type="button"
              className="rf-btn rf-btn--primary"
              disabled={isLoadingOps || !apiClient.isConfigured()}
              onClick={() => void loadOperatorOverview()}
            >
              {isLoadingOps ? "Refreshing Overview..." : "Refresh Operator Overview"}
            </button>
          ) : null
        }
      />

      {opsError && (
        <div className="rf-alert rf-alert--critical" role="alert">
          <div>
            <strong>{opsError.title}:</strong> {opsError.userMessage}
          </div>
          {opsError.technicalSummary && (
            <details className="rf-details" style={{ marginBlockStart: "0.45rem" }}>
              <summary>Technical Error Details</summary>
              <div className="rf-details-body rf-mono" style={{ fontSize: "0.8rem" }}>
                {opsError.technicalSummary}
              </div>
            </details>
          )}
        </div>
      )}

      {isOperatorAuthorized && networkState && (
        <NetworkControlBoard
          networkState={networkState}
          onAdvanceClock={handleAdvanceClock}
          showOperatorDetails={true}
        />
      )}

      {onSubmitScenario && (
        <ScenarioLabForm
          awsConfigured={awsConfigured}
          isAuthenticated={isOperatorAuthorized}
          isUnauthorizedSession={Boolean(session && !isOperatorAuthorized)}
          isSubmitting={isSubmitting}
          idempotencyConflictTrigger={conflictTrigger}
          onSubmit={onSubmitScenario}
        />
      )}

      {/* Autonomous Simulation 5-Engine Execution & Alert Gate Summary (RAILFROST 3.0) */}
      {isOperatorAuthorized && activeSimulationRun && activeSimulationRun.cycles.length > 0 && (
        <section className="rf-card" aria-label="Autonomous Cycle Engine Evidence">
          <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
            <div>
              <h3 style={{ margin: 0 }}>
                Autonomous Cycle Engines &amp; Alert Gate ({activeSimulationRun.meta.run_id})
              </h3>
              <p className="rf-muted" style={{ margin: "0.15rem 0 0", fontSize: "0.82rem" }}>
                All 5 pure engines execute in strict sequence (FOGCAST &rarr; FOGBRIDGE &rarr; PLATFORMFLOW
                &rarr; JOURNEYGUARD &rarr; ALERT_GATE) every cycle.
              </p>
            </div>
            <StatusBadge
              tone={toneForStatus(activeSimulationRun.meta.state)}
              label={`${activeSimulationRun.meta.state} · Cycle ${activeSimulationRun.meta.current_cycle}/${activeSimulationRun.meta.max_cycles}`}
            />
          </div>
          <div className="rf-table-wrap" tabIndex={0}>
            <table className="rf-table">
              <thead>
                <tr>
                  <th scope="col">Cycle</th>
                  <th scope="col">Template</th>
                  <th scope="col">FOGBRIDGE</th>
                  <th scope="col">JOURNEYGUARD</th>
                  <th scope="col">ALERT GATE Decision</th>
                </tr>
              </thead>
              <tbody>
                {activeSimulationRun.cycles.map((cyc) => {
                  const fb = cyc.artifacts["ENGINE#FOGBRIDGE"]?.result as Record<string, unknown> | undefined;
                  const jg = cyc.artifacts["ENGINE#JOURNEYGUARD"]?.result as Record<string, unknown> | undefined;
                  const ag = cyc.artifacts["ENGINE#ALERT_GATE"]?.result as Record<string, unknown> | undefined;
                  return (
                    <tr key={cyc.cycle_index}>
                      <th scope="row">Cycle {cyc.cycle_index}</th>
                      <td className="rf-mono">{cyc.artifacts.STATE?.plan.template_id ?? "UNKNOWN"}</td>
                      <td>{formatUnknownSafe(fb?.risk_band)}</td>
                      <td>{formatUnknownSafe(jg?.route_status)}</td>
                      <td>
                        <StatusBadge
                          tone={toneForStatus(String(ag?.decision ?? "UNKNOWN"))}
                          label={formatUnknownSafe(ag?.decision)}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Prioritized Active Scenario Intelligence, Engines, Alert Gate & Expandable Diagnostics */}
      <OperatorIntelligencePanel
        scenario={activeScenario}
        disruptionContext={disruptionContext}
        telemetry={telemetry}
        awsConfigured={apiClient.isConfigured()}
        isPolling={isPolling}
        defaultOpenEngines={false}
      />

      {isOperatorAuthorized && overview && (
        <>
          <section className="rf-card" aria-label="DLQ Exhaustion and Scenario History">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
              <h3 style={{ margin: 0 }}>Scenario History &amp; DLQ Exhaustion Monitor</h3>
              <div className="rf-row">
                <StatusBadge tone="cyan" label={`TOTAL: ${overview.count}`} />
                <StatusBadge
                  tone={overview.retry_pending_count > 0 ? "warning" : "neutral"}
                  label={`RETRY_PENDING: ${overview.retry_pending_count}`}
                />
                <StatusBadge
                  tone={overview.failed_count > 0 ? "critical" : "safe"}
                  label={`FAILED: ${overview.failed_count}`}
                />
                <StatusBadge
                  tone={overview.dlq_status.exhausted_detected ? "critical" : "safe"}
                  label={
                    overview.dlq_status.exhausted_detected
                      ? `DLQ EXHAUSTED (${overview.dlq_status.archived_dlq_count})`
                      : "DLQ CLEAR"
                  }
                />
              </div>
            </div>

            {overview.dlq_status.dlq_exhausted_scenarios.length > 0 && (
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="dlq-table-caption"
                className="rf-table-wrap"
                style={{ marginBlockEnd: "0.85rem" }}
              >
                <table className="rf-table">
                  <caption id="dlq-table-caption">
                    Dead-Letter Queue Exhaustion Archive (DynamoDB INDEX#DLQ)
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Scenario ID</th>
                      <th scope="col">Event ID</th>
                      <th scope="col">Receives</th>
                      <th scope="col">Reason Code</th>
                      <th scope="col">Archived (IST)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.dlq_status.dlq_exhausted_scenarios.map((entry) => (
                      <tr key={`${entry.message_id}-${entry.archived_at}`}>
                        <th scope="row" className="rf-mono">
                          {entry.scenario_id}
                        </th>
                        <td data-label="Event ID" className="rf-mono">
                          {entry.event_id}
                        </td>
                        <td data-label="Receives" className="rf-mono">
                          {entry.receive_count}
                        </td>
                        <td data-label="Reason Code" className="rf-mono">
                          {entry.reason_code}
                          {entry.dlq_origin ? ` (${entry.dlq_origin})` : ""}
                        </td>
                        <td data-label="Archived (IST)">
                          {formatUtcToIstLabel(entry.archived_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {overview.scenarios.length === 0 ? (
              <div className="rf-alert">
                <strong>No Scenarios Recorded Yet:</strong> Submitted scenarios appear in this ledger
                with lifecycle state, freshness, Alert Gate decision, and inspection controls.
              </div>
            ) : (
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="ops-scenarios-caption"
                className="rf-table-wrap"
              >
                <table className="rf-table">
                  <caption id="ops-scenarios-caption">
                    Corridor Scenario Ledger (Zero-Scan DynamoDB INDEX#SCENARIOS Query)
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Scenario ID</th>
                      <th scope="col">State</th>
                      <th scope="col">Freshness</th>
                      <th scope="col">Alert Gate</th>
                      <th scope="col">Error / Retries</th>
                      <th scope="col">Updated (IST)</th>
                      <th scope="col">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.scenarios.map((item) => (
                      <tr key={item.scenario_id}>
                        <th scope="row" className="rf-mono">
                          {item.scenario_id}
                        </th>
                        <td data-label="State">
                          <StatusBadge tone={toneForStatus(item.state)} label={item.state} />
                        </td>
                        <td data-label="Freshness">
                          <StatusBadge
                            tone={toneForStatus(item.freshness_status)}
                            label={item.freshness_status}
                          />
                        </td>
                        <td data-label="Alert Gate">{item.alert_gate_decision ?? "PENDING"}</td>
                        <td data-label="Error / Retries" className="rf-mono">
                          {item.failure_reason_code ?? item.last_error_code ?? "-"}
                          {item.retry_count !== undefined ? ` (rcv ${item.retry_count})` : ""}
                        </td>
                        <td data-label="Updated (IST)">{formatUtcToIstLabel(item.updated_at)}</td>
                        <td data-label="Action">
                          <button
                            type="button"
                            className="rf-btn"
                            onClick={() => void onSelectScenario(item.scenario_id)}
                          >
                            Inspect {item.scenario_id}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="rf-card" aria-label="Controlled Operator Actions">
            <h3 style={{ marginBlockEnd: "0.45rem" }}>
              Controlled Operator Actions:{" "}
              <span className="rf-mono">{activeScenario?.scenario_id ?? "None selected"}</span>
            </h3>
            <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.85rem" }}>
              Requires Cognito <code>operator</code> JWT. Duplicate replay preserves the exact
              original <code>event_id</code> for Powertools idempotency verification; failed-scenario
              recovery requires <code>state === &quot;FAILED&quot;</code> and mints a fresh recovery{" "}
              <code>event_id</code>.
            </p>

            <div className="rf-form-group">
              <label htmlFor="rf-op-note">Audit Note (non-PII, max 500 chars)</label>
              <input
                id="rf-op-note"
                type="text"
                maxLength={500}
                className="rf-input"
                value={operatorNote}
                onChange={(e) => setOperatorNote(e.target.value)}
              />
            </div>

            <div className="rf-row">
              <button
                type="button"
                className="rf-btn"
                disabled={isSubmittingAction || !activeScenario}
                onClick={() => void triggerOperatorAction("ACKNOWLEDGE")}
              >
                Acknowledge Scenario
              </button>
              <button
                type="button"
                className="rf-btn rf-btn--primary"
                disabled={isSubmittingAction || !activeScenario}
                onClick={() => void triggerOperatorAction("REPLAY_DUPLICATE_EVENT")}
              >
                Replay Duplicate Event (Idempotency Demo)
              </button>
              <button
                type="button"
                className="rf-btn rf-btn--danger"
                disabled={
                  isSubmittingAction ||
                  !activeScenario ||
                  activeScenario.state !== "FAILED"
                }
                onClick={() => void triggerOperatorAction("REPROCESS_FAILED_SCENARIO")}
              >
                Reprocess Terminal FAILED Scenario
              </button>
            </div>

            {actionResultMessage && (
              <div
                className="rf-alert rf-alert--safe"
                role="status"
                style={{ marginBlockStart: "0.75rem" }}
              >
                {actionResultMessage}
              </div>
            )}
          </section>

          <details className="rf-details">
            <summary>Operations Overview Provenance &amp; Input Hash</summary>
            <div className="rf-details-body">
              <ProvenanceBanner
                provenance={overview.provenance}
                awsConnected={apiClient.isConfigured()}
                title="Operations Overview Provenance"
              />
            </div>
          </details>
        </>
      )}

      {(corridor || stationZones) && (
        <section className="rf-card" aria-label="S3 Corridor and Station Zones">
          <h3 style={{ marginBlockEnd: "0.5rem" }}>
            Authoritative Private S3 Fixtures —{" "}
            {corridor?.corridor_name ?? stationZones?.station_id}
          </h3>
          {stationZones && (
            <div
              tabIndex={0}
              role="region"
              aria-labelledby="s3-zones-caption"
              className="rf-table-wrap"
            >
              <table className="rf-table">
                <caption id="s3-zones-caption">
                  {stationZones.station_name} ({stationZones.station_id}) Configured Capacities &amp;
                  Baselines
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Zone ID</th>
                    <th scope="col">Configured Capacity</th>
                    <th scope="col">Baseline Occupancy</th>
                    <th scope="col">Capacity Source</th>
                  </tr>
                </thead>
                <tbody>
                  {stationZones.zones.map((z) => {
                    const capLabel = formatUnknownSafe(z.configured_capacity, "UNKNOWN");
                    const baseLabel = formatUnknownSafe(z.baseline?.occupancy_baseline, "UNKNOWN");
                    return (
                      <tr key={z.zone_id}>
                        <th scope="row" className="rf-mono">
                          {z.zone_id}
                        </th>
                        <td data-label="Configured Capacity">
                          <StatusBadge
                            tone={capLabel === "UNKNOWN" ? "unknown" : "neutral"}
                            label={capLabel}
                          />
                        </td>
                        <td data-label="Baseline Occupancy">
                          <StatusBadge
                            tone={baseLabel === "UNKNOWN" ? "unknown" : "neutral"}
                            label={baseLabel}
                          />
                        </td>
                        <td data-label="Capacity Source">
                          {formatUnknownSafe(z.capacity_source, "NOT AVAILABLE")}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
