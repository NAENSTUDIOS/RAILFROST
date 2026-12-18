import { useEffect, useState } from "react";
import type { RailfrostApiClient } from "../api/client";
import {
  isAuthorizedOperatorSession,
  type CognitoOperatorAuthClient,
  type OperatorSession,
} from "../api/cognitoAuth";
import {
  formatUtcToIstLabel,
  type SimulationCatalogResponse,
  type SimulationCycleRecord,
  type SimulationRunBundleResponse,
} from "../api/contracts";
import { translateApiError, type TranslatedApiError } from "../api/errorMessages";
import { CognitoAuthCard } from "../components/CognitoAuthCard";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
import { formatMinutesText, formatUnknownSafe } from "../utils/formatting";

export interface AiIntelligencePageProps {
  apiClient: RailfrostApiClient;
  authClient: CognitoOperatorAuthClient;
  session: OperatorSession | null;
  onSessionChange: (next: OperatorSession | null) => void;
  activeRun: SimulationRunBundleResponse | null;
  catalog: SimulationCatalogResponse | null;
  onRefreshCatalog: () => Promise<void>;
  onSelectRun: (runId: string) => Promise<void>;
}

function formatMetricNumber(value: unknown, suffix = ""): string {
  if (typeof value === "number" && Number.isFinite(value)) {
    return `${value}${suffix}`;
  }
  return formatUnknownSafe(value, "UNKNOWN");
}

function formatConfidencePercent(value: unknown): string {
  if (typeof value === "number" && Number.isFinite(value)) {
    return `${(value * 100).toFixed(1)}%`;
  }
  return formatUnknownSafe(value, "UNKNOWN");
}

export function AiIntelligencePage({
  apiClient,
  authClient,
  session,
  onSessionChange,
  activeRun,
  catalog,
  onRefreshCatalog,
  onSelectRun,
}: AiIntelligencePageProps) {
  const cognitoSummary = authClient.getConfigSummary();
  const isOperatorAuthorized = isAuthorizedOperatorSession(
    session,
    cognitoSummary.designatedOperatorUsername,
    cognitoSummary.commandClientId
  );
  const [selectedCycleIndex, setSelectedCycleIndex] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [errorBanner, setErrorBanner] = useState<TranslatedApiError | null>(null);

  const cycles: SimulationCycleRecord[] = activeRun?.cycles ?? [];
  const latestCycle = cycles.length > 0 ? cycles[cycles.length - 1] : null;
  const activeCycle =
    (selectedCycleIndex !== null
      ? cycles.find((c) => c.cycle_index === selectedCycleIndex)
      : null) ?? latestCycle;

  useEffect(() => {
    const last = cycles[cycles.length - 1];
    if (last && selectedCycleIndex === null) {
      setSelectedCycleIndex(last.cycle_index);
    }
  }, [cycles, selectedCycleIndex]);

  useEffect(() => {
    if (isOperatorAuthorized && apiClient.isConfigured() && !catalog) {
      setIsLoading(true);
      void onRefreshCatalog()
        .catch((err) => setErrorBanner(translateApiError(err)))
        .finally(() => setIsLoading(false));
    }
  }, [isOperatorAuthorized, apiClient, catalog, onRefreshCatalog]);

  const ml = activeCycle?.artifacts["ML#SAGEMAKER"];
  const ai = activeCycle?.artifacts["AI#BEDROCK"];
  const comp = activeCycle?.artifacts["IMPROVEMENT#COMPARISON"];
  const playbooks = catalog?.validated_playbooks ?? [];

  return (
    <div className="rf-stack" aria-label="AI Intelligence Centre" aria-busy={isLoading}>
      <CognitoAuthCard
        authClient={authClient}
        session={session}
        onSessionChange={onSessionChange}
        mode="operator"
        extraAuthActions={
          isOperatorAuthorized ? (
            <button
              type="button"
              className="rf-btn rf-btn--primary"
              disabled={isLoading || !apiClient.isConfigured()}
              onClick={() => {
                setErrorBanner(null);
                setIsLoading(true);
                void onRefreshCatalog()
                  .catch((err) => setErrorBanner(translateApiError(err)))
                  .finally(() => setIsLoading(false));
              }}
            >
              {isLoading ? "Refreshing AI Data..." : "Refresh AI Evidence"}
            </button>
          ) : null
        }
      />

      {errorBanner && (
        <div className="rf-alert rf-alert--critical" role="alert">
          <strong>{errorBanner.title}:</strong> {errorBanner.userMessage}
        </div>
      )}

      {!isOperatorAuthorized ? (
        <section className="rf-card">
          <h2 style={{ marginBlockStart: 0 }}>AI Intelligence Centre Locked</h2>
          <p className="rf-muted" style={{ marginBlockEnd: 0 }}>
            Unlock the Command Center above with an authorized one-time Access Code to review
            operational model evaluations, disruption analyses, and validated playbooks.
          </p>
        </section>
      ) : (
        <>
          <section className="rf-card" aria-label="Simulation Run & Cycle Selector">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
              <div>
                <h2 style={{ margin: 0 }}>AI Intelligence Centre — Evidence &amp; Model Accountability</h2>
                <p className="rf-muted" style={{ margin: "0.2rem 0 0", fontSize: "0.84rem" }}>
                  Strict schema-validated SageMaker Serverless GBDT + Bedrock Converse cycle analysis.
                  AI never invents telemetry or mutates Alert Gate thresholds.
                </p>
              </div>
              {activeRun && (
                <StatusBadge
                  tone={toneForStatus(activeRun.meta.state)}
                  label={`${activeRun.meta.run_id} (${activeRun.meta.state} · ${activeRun.meta.current_cycle}/${activeRun.meta.max_cycles})`}
                />
              )}
            </div>

            <div className="rf-row" style={{ alignItems: "flex-end", gap: "0.85rem" }}>
              <div className="rf-form-group" style={{ minInlineSize: "240px" }}>
                <label htmlFor="rf-ai-run-select">Simulation Run</label>
                <select
                  id="rf-ai-run-select"
                  className="rf-select"
                  value={activeRun?.meta.run_id ?? ""}
                  onChange={(e) => {
                    if (e.target.value) {
                      setSelectedCycleIndex(null);
                      void onSelectRun(e.target.value);
                    }
                  }}
                >
                  <option value="">Select a simulation run...</option>
                  {(catalog?.runs ?? []).map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id} — {r.state} ({r.current_cycle}/{r.max_cycles} cycles)
                    </option>
                  ))}
                </select>
              </div>

              {cycles.length > 0 && (
                <div className="rf-form-group">
                  <label htmlFor="rf-ai-cycle-select">Cycle Boundary</label>
                  <select
                    id="rf-ai-cycle-select"
                    className="rf-select"
                    value={activeCycle?.cycle_index ?? ""}
                    onChange={(e) => setSelectedCycleIndex(Number(e.target.value))}
                  >
                    {cycles.map((c) => (
                      <option key={c.cycle_index} value={c.cycle_index}>
                        Cycle {c.cycle_index} — {c.artifacts.STATE?.plan.template_id ?? "TEMPLATE"}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          </section>

          {!activeCycle ? (
            <section className="rf-card">
              <p className="rf-muted" style={{ margin: 0 }}>
                No completed simulation cycles loaded yet. Start or select an autonomous run in{" "}
                <strong>Simulation Studio</strong> to inspect SageMaker and Bedrock evidence.
              </p>
            </section>
          ) : (
            <>
              {/* 1. SageMaker Serverless Batched Delay Forecasting */}
              <section className="rf-card" aria-label="SageMaker Serverless Delay Forecast">
                <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
                  <div>
                    <h3 style={{ margin: 0 }}>
                      Forecast Evidence &amp; Uncertainty ({formatUnknownSafe(ml?.model_version, "UNKNOWN")})
                    </h3>
                    <p className="rf-muted" style={{ margin: "0.15rem 0 0", fontSize: "0.82rem" }}>
                      Evaluation Dataset: <code>demo-corridor-v2</code> · Sample Size:{" "}
                      <strong>N = {ml?.predictions?.length ?? 5} services/batch</strong> ·
                      Evaluated: {formatUtcToIstLabel(ml?.predicted_at)}
                    </p>
                  </div>
                  <StatusBadge
                    tone={ml?.status === "OK" ? "safe" : "warning"}
                    label={ml?.status === "OK" ? "BATCHED INFERENCE OK" : `ML STATUS: ${formatUnknownSafe(ml?.status, "UNKNOWN")}`}
                  />
                </div>

                <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.75rem" }}>
                  <strong>Synthetic Model &amp; Validation Methodology:</strong>{" "}
                  {ml?.limitation_notice ??
                    "Trained purely on synthetic RAILFROST episodes; metrics reflect synthetic agreement rather than live railway accuracy."}{" "}
                  MAE/RMSE measure deviation against the deterministic FOGCAST corridor baseline;
                  P10–P90 coverage measures how often the simulated delay falls inside the predicted
                  uncertainty interval.
                </div>

                <div className="rf-card-grid" style={{ marginBlockEnd: "0.85rem" }}>
                  <div className="rf-stat">
                    <span className="rf-stat-label">MAE vs FOGCAST</span>
                    <span className="rf-stat-value">{formatMetricNumber(ml?.error_metrics.mae_minutes, " min")}</span>
                  </div>
                  <div className="rf-stat">
                    <span className="rf-stat-label">RMSE</span>
                    <span className="rf-stat-value">{formatMetricNumber(ml?.error_metrics.rmse_minutes, " min")}</span>
                  </div>
                  <div className="rf-stat">
                    <span className="rf-stat-label">P10–P90 Coverage</span>
                    <span className="rf-stat-value">{formatConfidencePercent(ml?.error_metrics.interval_coverage)}</span>
                  </div>
                  <div className="rf-stat">
                    <span className="rf-stat-label">Mean Confidence</span>
                    <span className="rf-stat-value">{formatConfidencePercent(ml?.error_metrics.mean_confidence)}</span>
                  </div>
                </div>

                <div className="rf-table-wrap" tabIndex={0} role="region" aria-label="SageMaker 5-Train Batch Results">
                  <table className="rf-table">
                    <thead>
                      <tr>
                        <th scope="col">Train Service</th>
                        <th scope="col">FOGCAST Sim Delay</th>
                        <th scope="col">SageMaker P50</th>
                        <th scope="col">P10 – P90 Band</th>
                        <th scope="col">Signed Error</th>
                        <th scope="col">Confidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(ml?.predictions ?? []).map((row) => (
                        <tr key={row.service_id}>
                          <th scope="row" className="rf-mono">{row.service_id}</th>
                          <td>{formatMinutesText(row.simulated_delay_minutes, { fallback: "UNKNOWN" })}</td>
                          <td>{formatMinutesText(row.predicted_delay_minutes, { fallback: "UNKNOWN" })}</td>
                          <td>
                            {typeof row.interval_low_minutes === "number" && typeof row.interval_high_minutes === "number"
                              ? `${row.interval_low_minutes}m – ${row.interval_high_minutes}m`
                              : "UNKNOWN"}
                          </td>
                          <td>{formatMinutesText(row.signed_error_minutes, { signed: true, fallback: "UNKNOWN" })}</td>
                          <td>
                            <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                              <span>{formatConfidencePercent(row.confidence_score)}</span>
                              {typeof row.confidence_score === "number" && (
                                <div className="rf-bar-track" style={{ inlineSize: "60px" }} aria-hidden="true">
                                  <div
                                    className="rf-bar-fill"
                                    style={{ inlineSize: `${Math.max(0, Math.min(100, row.confidence_score * 100))}%` }}
                                  />
                                </div>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <details className="rf-details" style={{ marginBlockStart: "0.75rem" }}>
                  <summary>Expand Technical Endpoint &amp; Fallback Diagnostics</summary>
                  <div className="rf-details-body rf-mono" style={{ fontSize: "0.8rem" }}>
                    Endpoint: {formatUnknownSafe(ml?.endpoint_name, "NOT AVAILABLE")} · Invocations:{" "}
                    {ml?.invocation_count ?? 0} · Fallback Reason:{" "}
                    {formatUnknownSafe(ml?.reason_code, "NOT AVAILABLE")}
                  </div>
                </details>
              </section>

              {/* 2. Amazon Bedrock Scenario Director & AI Analyst */}
              <section className="rf-card" aria-label="Bedrock Scenario Director and Analyst">
                <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
                  <div>
                    <h3 style={{ margin: 0 }}>
                      AI Scenario Director &amp; Discrepancy Analysis (Cycle {activeCycle.cycle_index})
                    </h3>
                    <p className="rf-muted" style={{ margin: "0.15rem 0 0", fontSize: "0.82rem" }}>
                      Advisory analysis grounded in persisted five-engine &amp; ML evidence · Fallback state:{" "}
                      <strong>{ai?.director_source?.startsWith("BEDROCK") ? "Bedrock Active" : "Deterministic Fallback"}</strong>
                    </p>
                  </div>
                  <StatusBadge
                    tone={ai?.director_source?.startsWith("BEDROCK") ? "cyan" : "warning"}
                    label={`${formatUnknownSafe(ai?.composition_mode, "UNKNOWN")} · ${formatUnknownSafe(ai?.director_source, "UNKNOWN")}`}
                  />
                </div>

                <div className="rf-alert rf-alert--safe" style={{ marginBlockEnd: "0.85rem" }}>
                  <strong>Executive Evidence Summary:</strong>{" "}
                  {ai?.analyst_summary ?? ai?.executive_summary ?? "No AI analysis summary recorded for this cycle."}
                </div>

                <div className="rf-card-grid">
                  <div className="rf-card" style={{ background: "var(--rf-bg-inset)" }}>
                    <h4 style={{ marginBlockStart: 0 }}>Evidence Findings &amp; Explanations</h4>
                    <ul className="rf-bullet-list">
                      {(ai?.evidence_findings ?? (ai?.incident_explanation ? [ai.incident_explanation, ...(ai.weaknesses_identified ?? [])] : [])).map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>

                  <div className="rf-card" style={{ background: "var(--rf-bg-inset)" }}>
                    <h4 style={{ marginBlockStart: 0 }}>Discrepancies &amp; Weaknesses</h4>
                    <ul className="rf-bullet-list">
                      {(ai?.discrepancies ?? ai?.discrepancies_identified ?? []).map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>

                  <div className="rf-card" style={{ background: "var(--rf-bg-inset)" }}>
                    <h4 style={{ marginBlockStart: 0 }}>Disclosed Limitations &amp; Missing Evidence</h4>
                    <ul className="rf-bullet-list">
                      {[...(ai?.limitations ?? ai?.limitations_disclosed ?? []), ...(ai?.missing_evidence ?? [])].map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  </div>

                  <div className="rf-card" style={{ background: "var(--rf-bg-inset)" }}>
                    <h4 style={{ marginBlockStart: 0 }}>Next Cycle Plan &amp; Memory Applicability</h4>
                    {ai?.next_cycle_plan ? (
                      <p style={{ marginBlockStart: 0, fontSize: "0.86rem" }}>
                        Selected <strong>{ai.next_cycle_plan.template_id}</strong> (
                        {ai.next_cycle_plan.composition_mode ?? "SEED_TEMPLATE"} ·{" "}
                        {ai.next_cycle_plan.title}):{" "}
                        {ai.next_selection_rationale ?? ai.next_cycle_plan.rationale ?? "Bounded open-ended selection."}
                      </p>
                    ) : (
                      <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.86rem" }}>
                        Terminal cycle reached — no additional cycle queued.
                      </p>
                    )}
                    <p className="rf-muted" style={{ marginBlockEnd: 0, fontSize: "0.8rem" }}>
                      Recalled playbooks:{" "}
                      {(ai?.recalled_playbook_ids?.length ?? 0) > 0
                        ? ai?.recalled_playbook_ids?.join(", ")
                        : (ai?.recalled_playbooks?.length ?? 0) > 0
                          ? ai?.recalled_playbooks?.map((p) => p.playbook_id).filter(Boolean).join(", ")
                          : "None matched current conditions"}
                    </p>
                    {(comp?.recalled_playbook_evaluations?.length ?? 0) > 0 && (
                      <ul className="rf-bullet-list" style={{ marginBlockStart: "0.45rem", fontSize: "0.78rem" }}>
                        {comp?.recalled_playbook_evaluations?.map((ev, idx) => (
                          <li key={idx}>
                            <code>{ev.playbook_id}</code> ({ev.applicable ? "APPLICABLE" : "SKIPPED"}): {ev.reason}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              </section>

              {/* 3. Baseline vs Candidate Simulation-Only Improvement Comparison */}
              <section className="rf-card" aria-label="Baseline vs Candidate Improvement Comparison">
                <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
                  <div>
                    <h3 style={{ margin: 0 }}>Adaptive Candidate Simulation Comparison</h3>
                    <p className="rf-muted" style={{ margin: "0.15rem 0 0", fontSize: "0.82rem" }}>
                      {comp?.safety_note ??
                        "Candidate mitigation tested solely within synthetic simulation; safety rules unchanged."}
                    </p>
                  </div>
                  <StatusBadge
                    tone={comp?.improvement_validated ? "safe" : "neutral"}
                    label={comp?.improvement_validated ? "IMPROVEMENT VALIDATED" : "NO MEASURABLE DELTA"}
                  />
                </div>

                {comp && (
                  <div className="rf-table-wrap" tabIndex={0} role="region" aria-label="Baseline vs Candidate Metrics Table">
                    <table className="rf-table">
                      <thead>
                        <tr>
                          <th scope="col">Metric</th>
                          <th scope="col">Baseline</th>
                          <th scope="col">Candidate Mitigation</th>
                          <th scope="col">Delta</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <th scope="row">Mean Train Delay</th>
                          <td>{formatMinutesText(comp.baseline_metrics.mean_train_delay_minutes)}</td>
                          <td>{formatMinutesText(comp.candidate_metrics.mean_train_delay_minutes)}</td>
                          <td>{formatMinutesText(comp.deltas.mean_train_delay_minutes_delta, { signed: true })}</td>
                        </tr>
                        <tr>
                          <th scope="row">At-Risk Transfer Passengers</th>
                          <td>{formatUnknownSafe(comp.baseline_metrics.at_risk_passengers)}</td>
                          <td>{formatUnknownSafe(comp.candidate_metrics.at_risk_passengers)}</td>
                          <td>{formatUnknownSafe(comp.deltas.at_risk_passengers_delta)}</td>
                        </tr>
                        <tr>
                          <th scope="row">Eligible Passenger Notices</th>
                          <td>{formatUnknownSafe(comp.baseline_metrics.eligible_notice_passengers)}</td>
                          <td>{formatUnknownSafe(comp.candidate_metrics.eligible_notice_passengers)}</td>
                          <td>{formatUnknownSafe(comp.deltas.eligible_notice_passengers_delta)}</td>
                        </tr>
                        <tr>
                          <th scope="row">Step-Free Verified Delta</th>
                          <td>{formatUnknownSafe(comp.baseline_metrics.max_platform_pressure_ratio, "UNKNOWN")}</td>
                          <td>{formatUnknownSafe(comp.candidate_metrics.max_platform_pressure_ratio, "UNKNOWN")}</td>
                          <td>{formatUnknownSafe(comp.deltas.step_free_verified_passengers_delta)} pax</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}

          {/* 4. Historical Validated Playbooks Library */}
          <section className="rf-card" aria-label="Validated Simulation Playbooks">
            <h3 style={{ marginBlockStart: 0 }}>Validated Simulation Playbook Memory ({playbooks.length})</h3>
            {playbooks.length === 0 ? (
              <p className="rf-muted" style={{ margin: 0 }}>
                Validated playbooks appear automatically once cycles demonstrate measurable simulation
                improvements over baseline disruption waves.
              </p>
            ) : (
              <div className="rf-table-wrap" tabIndex={0}>
                <table className="rf-table">
                  <thead>
                    <tr>
                      <th scope="col">Experiment / Playbook</th>
                      <th scope="col">Scenario</th>
                      <th scope="col">Status</th>
                      <th scope="col">Delay Delta</th>
                      <th scope="col">At-Risk Delta</th>
                      <th scope="col">Validated At (IST)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {playbooks.map((pb) => {
                      const vStatus = pb.validation_status ?? "VALIDATED";
                      return (
                        <tr key={pb.playbook_id}>
                          <th scope="row" className="rf-mono">{pb.playbook_id}</th>
                          <td><code>{pb.template_id}</code></td>
                          <td>
                            <StatusBadge
                              tone={vStatus === "VALIDATED" ? "safe" : "warning"}
                              label={vStatus}
                            />
                          </td>
                          <td>{formatMinutesText(pb.deltas?.mean_train_delay_minutes_delta, { signed: true, fallback: "UNKNOWN" })}</td>
                          <td>{formatUnknownSafe(pb.deltas?.at_risk_passengers_delta, "UNKNOWN")}</td>
                          <td>{formatUtcToIstLabel(pb.validated_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
