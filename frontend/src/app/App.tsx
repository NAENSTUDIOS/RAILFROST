import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RailfrostApiClient, RailfrostApiError } from "../api/client";
import {
  CognitoOperatorAuthClient,
  CognitoPassengerAuthClient,
  isAuthorizedOperatorSession,
  type OperatorSession,
  type PassengerSession,
} from "../api/cognitoAuth";
import {
  formatUtcToIstLabel,
  type CreateScenarioRequest,
  type DisruptionSpec,
  type ScenarioStatusResponse,
  type SimulationCatalogResponse,
  type SimulationRunBundleResponse,
  type StartSimulationResponse,
} from "../api/contracts";
import { translateApiError, type TranslatedApiError } from "../api/errorMessages";
import { PublicSplitDemo } from "../components/PublicSplitDemo";
import { StatusBadge } from "../components/StatusBadge";
import { THEME_STORAGE_KEY, type RailfrostTheme } from "../design-system";
import { AiIntelligencePage } from "../pages/AiIntelligencePage";
import { OperationsCommandPage } from "../pages/OperationsCommandPage";
import { PassengerMobilePage } from "../pages/PassengerMobilePage";
import { SimulationStudioPage } from "../pages/SimulationStudioPage";
import {
  createInitialTelemetryState,
  derivePipelineTelemetryFromServer,
  type ViewMode,
} from "../state/scenarioState";

export interface AppProps {
  apiClient?: RailfrostApiClient;
  authClient?: CognitoOperatorAuthClient;
  passengerAuthClient?: CognitoPassengerAuthClient;
  pollIntervalMs?: number;
}

const MAX_POLL_CYCLES = 40;
const NON_TERMINAL_STATES = new Set(["ACCEPTED", "PROCESSING", "RETRY_PENDING"]);

export function App({
  apiClient: injectedApi,
  authClient: injectedAuth,
  passengerAuthClient: injectedPaxAuth,
  pollIntervalMs = 1500,
}: AppProps = {}) {
  const apiClient = useMemo(() => injectedApi ?? new RailfrostApiClient(), [injectedApi]);
  const authClient = useMemo(() => injectedAuth ?? new CognitoOperatorAuthClient(), [injectedAuth]);
  const passengerAuthClient = useMemo(
    () => injectedPaxAuth ?? new CognitoPassengerAuthClient(),
    [injectedPaxAuth]
  );

  type TeamSection =
    | "overview"
    | "network"
    | "intelligence"
    | "twin"
    | "impact"
    | "facilities"
    | "audit"
    | "settings";
  const [viewMode, setViewMode] = useState<ViewMode>("operations");
  const [teamSection, setTeamSection] = useState<TeamSection>("overview");
  const [showSplitDemo, setShowSplitDemo] = useState(false);
  const [selectedStationId, setSelectedStationId] = useState("NDLS");
  const [facilitiesData, setFacilitiesData] = useState<Record<string, unknown> | null>(null);
  const [facilitiesLoading, setFacilitiesLoading] = useState(false);
  const [facilitiesError, setFacilitiesError] = useState<string | null>(null);

  const loadStationFacilities = async (stationId: string) => {
    setSelectedStationId(stationId);
    setFacilitiesLoading(true);
    setFacilitiesError(null);
    try {
      const base = (import.meta.env.VITE_API_BASE_URL || "https://zz4srbb37j.execute-api.ap-south-1.amazonaws.com").replace(/\/$/, "");
      const res = await fetch(`${base}/v1/stations/${encodeURIComponent(stationId)}/facilities`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as Record<string, unknown>;
      setFacilitiesData(data);
    } catch (err) {
      setFacilitiesError(err instanceof Error ? err.message : "Failed to load facilities");
    } finally {
      setFacilitiesLoading(false);
    }
  };
  const [operatorSession, setOperatorSession] = useState<OperatorSession | null>(null);
  const [passengerSession, setPassengerSession] = useState<PassengerSession | null>(null);
  const [activeScenario, setActiveScenario] = useState<ScenarioStatusResponse | null>(null);
  const [lastDisruption, setLastDisruption] = useState<DisruptionSpec | null>(null);
  const [simCatalog, setSimCatalog] = useState<SimulationCatalogResponse | null>(null);
  const [activeSimRun, setActiveSimRun] = useState<SimulationRunBundleResponse | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isPolling, setIsPolling] = useState(false);
  const [apiError, setApiError] = useState<TranslatedApiError | null>(null);
  const [conflictTrigger, setConflictTrigger] = useState(0);
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);
  const [theme, setTheme] = useState<RailfrostTheme>(() => {
    try {
      const saved = typeof window !== "undefined" ? window.localStorage.getItem(THEME_STORAGE_KEY) : null;
      return saved === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });
  const pollCountRef = useRef(0);
  const latestAcceptedRunVersionRef = useRef<Map<string, { stateVersion: number; updatedAt: string }>>(
    new Map()
  );

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.documentElement.dataset.theme = theme;
    }
    try {
      if (typeof window !== "undefined") {
        window.localStorage.setItem(THEME_STORAGE_KEY, theme);
      }
    } catch {
      // Ignore storage failures in restricted browser environments
    }
  }, [theme]);

  const awsConfigured = apiClient.isConfigured();
  const authSummary = authClient.getConfigSummary();
  const isOperatorAuthorized = isAuthorizedOperatorSession(
    operatorSession,
    authSummary.designatedOperatorUsername,
    authSummary.commandClientId
  );

  const fetchScenarioStatus = useCallback(
    async (scenarioId: string) => {
      const latest = await apiClient.getScenario(scenarioId);
      setActiveScenario(latest);
      if (!NON_TERMINAL_STATES.has(latest.state)) {
        setIsPolling(false);
      }
    },
    [apiClient]
  );

  useEffect(() => {
    if (!activeScenario || !NON_TERMINAL_STATES.has(activeScenario.state)) {
      setIsPolling(false);
      return;
    }
    setIsPolling(true);
    pollCountRef.current = 0;

    const timer = setInterval(() => {
      pollCountRef.current += 1;
      if (pollCountRef.current > MAX_POLL_CYCLES) {
        clearInterval(timer);
        setIsPolling(false);
        setApiError({
          title: "Status Polling Paused",
          userMessage:
            "Processing exceeded the automatic polling window. Use Refresh Status to check the latest result.",
          passengerMessage:
            "Updates are taking slightly longer than expected. Refresh in a moment or check station boards.",
          category: "network",
          isRetryable: true,
          isIdempotencyConflict: false,
        });
        return;
      }
      void fetchScenarioStatus(activeScenario.scenario_id).catch((err) => {
        setApiError(translateApiError(err));
        setIsPolling(false);
      });
    }, pollIntervalMs);

    return () => clearInterval(timer);
  }, [activeScenario?.scenario_id, activeScenario?.state, fetchScenarioStatus, pollIntervalMs]);

  function handleSessionChange(nextSession: OperatorSession | null) {
    setOperatorSession(nextSession);
    if (nextSession) {
      setApiError(null);
    } else {
      setSimCatalog(null);
      setActiveSimRun(null);
    }
  }

  const acceptRunIfNotStale = useCallback((bundle: SimulationRunBundleResponse): boolean => {
    const runId = bundle.meta.run_id;
    const incomingSv = typeof bundle.meta.state_version === "number" ? bundle.meta.state_version : 1;
    const incomingUpdated = bundle.meta.updated_at || "";
    const prev = latestAcceptedRunVersionRef.current.get(runId);
    if (prev) {
      if (incomingSv < prev.stateVersion) {
        return false;
      }
      if (incomingSv === prev.stateVersion && incomingUpdated && prev.updatedAt && incomingUpdated < prev.updatedAt) {
        return false;
      }
    }
    latestAcceptedRunVersionRef.current.set(runId, { stateVersion: incomingSv, updatedAt: incomingUpdated });
    setActiveSimRun(bundle);
    setLastSyncedAt(bundle.meta.persisted_at ?? bundle.meta.updated_at ?? bundle.generated_at);
    return true;
  }, []);

  const refreshSimulationRun = useCallback(
    async (runId: string) => {
      if (!isOperatorAuthorized || !operatorSession || !apiClient.isConfigured()) return;
      const bundle = await apiClient.getSimulationRun(runId, operatorSession.idToken);
      acceptRunIfNotStale(bundle);
    },
    [apiClient, isOperatorAuthorized, operatorSession, acceptRunIfNotStale]
  );

  const refreshSimulationCatalog = useCallback(async () => {
    if (!isOperatorAuthorized || !operatorSession || !apiClient.isConfigured()) return;
    const cat = await apiClient.listSimulations(operatorSession.idToken);
    setSimCatalog(cat);
    const firstRun = cat.runs[0];
    if (!activeSimRun && firstRun) {
      const bundle = await apiClient.getSimulationRun(firstRun.run_id, operatorSession.idToken);
      acceptRunIfNotStale(bundle);
    }
  }, [apiClient, isOperatorAuthorized, operatorSession, activeSimRun, acceptRunIfNotStale]);

  function handleSimulationStarted(started: StartSimulationResponse) {
    acceptRunIfNotStale({
      ...started,
      meta: {
        run_id: started.run_id,
        corridor_id: started.corridor_id,
        state: started.state,
        state_version: 1,
        stop_requested: false,
        current_cycle: started.current_cycle,
        max_cycles: started.max_cycles,
        interval_seconds: started.interval_seconds,
        started_at: started.generated_at,
        updated_at: started.generated_at,
        persisted_at: started.generated_at,
      },
      cycles: [],
    });
  }

  useEffect(() => {
    if (
      !activeSimRun ||
      activeSimRun.meta.state !== "RUNNING" ||
      !isOperatorAuthorized ||
      !apiClient.isConfigured()
    ) {
      return;
    }
    const timer = setInterval(() => {
      void refreshSimulationRun(activeSimRun.meta.run_id).catch(() => undefined);
    }, Math.max(2500, pollIntervalMs));
    return () => clearInterval(timer);
  }, [activeSimRun, operatorSession, apiClient, refreshSimulationRun, pollIntervalMs]);

  async function handleSubmitScenario(
    payload: CreateScenarioRequest,
    idempotencyKey: string
  ): Promise<"accepted" | "conflict" | "error"> {
    setApiError(null);
    if (!operatorSession?.idToken.trim()) {
      setApiError(
        translateApiError(
          new RailfrostApiError("Cognito authentication required.", {
            statusCode: 401,
            errorCode: "AUTHENTICATION_REQUIRED",
          })
        )
      );
      return "error";
    }
    if (!isOperatorAuthorized) {
      const errCode = !operatorSession.hasOperatorRole
        ? "OPERATOR_GROUP_REQUIRED"
        : operatorSession.authFlow !== "ALLOW_CUSTOM_AUTH"
          ? "OPERATOR_CLIENT_REQUIRED"
          : "DESIGNATED_OPERATOR_REQUIRED";
      setApiError(
        translateApiError(
          new RailfrostApiError(
            "Only the designated operator authenticated via Command Center CUSTOM_AUTH can submit scenarios.",
            {
              statusCode: 403,
              errorCode: errCode,
            }
          )
        )
      );
      return "error";
    }
    setIsSubmitting(true);
    try {
      const accepted = await apiClient.createScenario(payload, {
        idToken: operatorSession.idToken,
        idempotencyKey,
      });
      setLastDisruption(payload.disruption);
      const initialResponse: ScenarioStatusResponse = {
        ...accepted,
        corridor_id: payload.corridor_id,
        occurred_at: payload.occurred_at ?? accepted.generated_at,
        route_query: {
          origin_node_id: payload.origin_node_id,
          destination_node_id: payload.destination_node_id,
        },
        bundle: null,
      };
      setActiveScenario(initialResponse);
      setIsPolling(NON_TERMINAL_STATES.has(accepted.state));
      // Immediately fetch once in case fast SQS worker execution already persisted updates.
      void fetchScenarioStatus(accepted.scenario_id).catch(() => undefined);
      return "accepted";
    } catch (err) {
      const translated = translateApiError(err);
      setApiError(translated);
      if (translated.isIdempotencyConflict) {
        setConflictTrigger((n) => n + 1);
        return "conflict";
      }
      return "error";
    } finally {
      setIsSubmitting(false);
    }
  }

  const telemetry = activeScenario
    ? derivePipelineTelemetryFromServer(activeScenario, awsConfigured)
    : createInitialTelemetryState(awsConfigured);

  return (
    <>
      <a href="#rf-main" className="rf-skip-link visually-hidden">
        Skip to main content
      </a>

      <div className="rf-shell">
        <header className="rf-header">
          <div className="rf-brand-block">
            <h1 className="rf-brand-title">RAILFROST</h1>
            <p className="rf-muted rf-brand-subtitle">
              Railway Disruption Intelligence Platform
              {lastSyncedAt ? ` · Last synced ${formatUtcToIstLabel(lastSyncedAt)}` : ""}
            </p>
          </div>

          <div className="rf-header-actions">
            <nav aria-label="Primary dashboard switcher">
              <ul className="rf-nav-list">
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode !== "passenger" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode !== "passenger" ? "page" : undefined}
                    onClick={() => {
                      setViewMode("operations");
                      setTeamSection("overview");
                    }}
                  >
                    Command Center
                  </button>
                </li>
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "passenger" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "passenger" ? "page" : undefined}
                    onClick={() => setViewMode("passenger")}
                  >
                    Passenger Dashboard
                  </button>
                </li>
              </ul>
            </nav>
            <button
              type="button"
              className="rf-btn"
              aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
              onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
            >
              {theme === "light" ? "Dark Mode" : "Light Mode"}
            </button>
          </div>
        </header>

        <main id="rf-main" tabIndex={-1} className="rf-stack">
          {viewMode !== "passenger" && (
            <nav aria-label="Railway Team Dashboard sections" className="rf-status-toolbar">
              <div className="rf-row" style={{ flexWrap: "nowrap", overflowX: "auto", gap: "0.35rem", width: "100%" }}>
                {(
                  [
                    ["overview", "Command Overview"],
                    ["network", "Network Operations"],
                    ["intelligence", "Autonomous Intelligence"],
                    ["twin", "Digital Twin / Optimisation"],
                    ["impact", "Passenger Impact"],
                    ["facilities", "Stations & Facilities"],
                    ["audit", "Evidence / Approvals / Audit"],
                    ["settings", "Data Sources & Settings"],
                  ] as const
                ).map(([secId, label]) => (
                  <button
                    key={secId}
                    type="button"
                    style={{ whiteSpace: "nowrap" }}
                    className={`rf-btn ${teamSection === secId ? "rf-btn--active" : ""}`}
                    aria-current={teamSection === secId ? "page" : undefined}
                    onClick={() => {
                      setTeamSection(secId);
                      if (secId === "facilities" && !facilitiesData) {
                        void loadStationFacilities(selectedStationId);
                      }
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </nav>
          )}

          {activeScenario && isOperatorAuthorized && viewMode !== "passenger" && (
            <div className="rf-status-toolbar">
              <div className="rf-row">
                <StatusBadge
                  tone="cyan"
                  label={`Active Scenario: ${activeScenario.scenario_id} (${activeScenario.state})`}
                />
                {isPolling && <StatusBadge tone="cyan" label="Refreshing Live AWS State..." />}
              </div>
              <button
                type="button"
                className="rf-btn"
                disabled={!awsConfigured}
                onClick={() => void fetchScenarioStatus(activeScenario.scenario_id)}
              >
                Refresh Status from AWS
              </button>
            </div>
          )}

          {apiError && viewMode !== "passenger" && (
            <div
              className={`rf-alert ${
                apiError.isIdempotencyConflict || apiError.category === "auth"
                  ? "rf-alert--warning"
                  : "rf-alert--critical"
              }`}
              role="alert"
            >
              <div>
                <strong>{apiError.title}:</strong> {apiError.userMessage}
              </div>
              {apiError.technicalSummary && (
                <details className="rf-details" style={{ marginBlockStart: "0.45rem" }}>
                  <summary>Technical Diagnostic Reference</summary>
                  <div className="rf-details-body rf-mono" style={{ fontSize: "0.8rem" }}>
                    {apiError.technicalSummary}
                  </div>
                </details>
              )}
            </div>
          )}

          {viewMode === "passenger" ? (
            <PassengerMobilePage
              scenario={activeScenario}
              isPolling={isPolling}
              passengerError={apiError}
              isPreview={false}
              apiClient={apiClient}
              passengerAuthClient={passengerAuthClient}
              passengerSession={passengerSession}
              onPassengerSessionChange={setPassengerSession}
            />
          ) : (
            <>
              {teamSection === "overview" && (
                <section aria-label="Command Overview" className="rf-stack">
                  <div className="rf-status-toolbar">
                    <div>
                      <strong>Command Overview</strong> — Unified Railway Control Room
                    </div>
                    <button
                      type="button"
                      className={`rf-btn ${showSplitDemo ? "rf-btn--active" : ""}`}
                      onClick={() => setShowSplitDemo((prev) => !prev)}
                    >
                      {showSplitDemo ? "Hide Split Live Demo" : "Open Split Live Demo"}
                    </button>
                  </div>
                  {showSplitDemo && <PublicSplitDemo scenario={activeScenario} isPolling={isPolling} />}
                  <OperationsCommandPage
                    apiClient={apiClient}
                    authClient={authClient}
                    session={operatorSession}
                    onSessionChange={handleSessionChange}
                    activeScenario={activeScenario}
                    disruptionContext={lastDisruption}
                    telemetry={telemetry}
                    isPolling={isPolling}
                    onSelectScenario={fetchScenarioStatus}
                    activeSimulationRun={activeSimRun}
                    awsConfigured={awsConfigured}
                    isSubmitting={isSubmitting}
                    conflictTrigger={conflictTrigger}
                    onSubmitScenario={handleSubmitScenario}
                  />
                </section>
              )}

              {teamSection === "network" && (
                <section aria-label="Network Operations" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Network Operations — Corridor Control</h2>
                    <p className="rf-muted">
                      Active synthetic corridor: <strong>DEMO-FOG-CORRIDOR-1</strong> (demo-corridor-v1).
                      Submit controlled disruptions below to propagate delays through EventBridge -&gt; SQS -&gt; Worker Lambda.
                    </p>
                  </div>
                  <OperationsCommandPage
                    apiClient={apiClient}
                    authClient={authClient}
                    session={operatorSession}
                    onSessionChange={handleSessionChange}
                    activeScenario={activeScenario}
                    disruptionContext={lastDisruption}
                    telemetry={telemetry}
                    isPolling={isPolling}
                    onSelectScenario={fetchScenarioStatus}
                    activeSimulationRun={activeSimRun}
                    awsConfigured={awsConfigured}
                    isSubmitting={isSubmitting}
                    conflictTrigger={conflictTrigger}
                    onSubmitScenario={handleSubmitScenario}
                  />
                </section>
              )}

              {teamSection === "intelligence" && (
                <section aria-label="Autonomous Intelligence" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Autonomous Intelligence (Advisory Only)</h2>
                    <p className="rf-muted">
                      AI risk scoring and recovery recommendations require explicit human operator approval before operational execution.
                    </p>
                  </div>
                  <AiIntelligencePage
                    apiClient={apiClient}
                    authClient={authClient}
                    session={operatorSession}
                    onSessionChange={handleSessionChange}
                    activeRun={activeSimRun}
                    catalog={simCatalog}
                    onRefreshCatalog={refreshSimulationCatalog}
                    onSelectRun={refreshSimulationRun}
                  />
                </section>
              )}

              {teamSection === "twin" && (
                <section aria-label="Digital Twin / Optimisation" className="rf-stack">
                  <SimulationStudioPage
                    apiClient={apiClient}
                    authClient={authClient}
                    session={operatorSession}
                    onSessionChange={handleSessionChange}
                    activeRun={activeSimRun}
                    catalog={simCatalog}
                    onRefreshCatalog={refreshSimulationCatalog}
                    onSelectRun={refreshSimulationRun}
                    onRunStarted={handleSimulationStarted}
                  />
                </section>
              )}

              {teamSection === "impact" && (
                <section aria-label="Passenger Impact" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Passenger Impact — Live Interlinked View</h2>
                    <p className="rf-muted">
                      Side-by-side operational state and traveller transfer risk projection.
                    </p>
                  </div>
                  <PublicSplitDemo scenario={activeScenario} isPolling={isPolling} />
                </section>
              )}

              {teamSection === "facilities" && (
                <section aria-label="Stations & Facilities" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Stations &amp; Facilities (Live API)</h2>
                    <p className="rf-muted">
                      Inspect step-free access, lifts, escalators, ramps, and annex capacity from <code>GET /v1/stations/&#123;stationId&#125;/facilities</code>.
                    </p>
                    <div className="rf-row" style={{ gap: "0.5rem", marginBlock: "0.75rem" }}>
                      {["NDLS", "CNB", "PRYJ", "DDU"].map((st) => (
                        <button
                          key={st}
                          type="button"
                          className={`rf-btn ${selectedStationId === st ? "rf-btn--active" : ""}`}
                          onClick={() => void loadStationFacilities(st)}
                        >
                          {st}
                        </button>
                      ))}
                    </div>
                    {facilitiesLoading && <p className="rf-muted">Loading station facilities...</p>}
                    {facilitiesError && <p role="alert">Facilities error: {facilitiesError}</p>}
                    {facilitiesData && (
                      <pre className="rf-mono" style={{ fontSize: "0.82rem", overflowX: "auto" }}>
                        {JSON.stringify(facilitiesData, null, 2)}
                      </pre>
                    )}
                  </div>
                </section>
              )}

              {teamSection === "audit" && (
                <section aria-label="Evidence / Approvals / Audit" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Evidence, Approvals &amp; Audit Trail</h2>
                    <p className="rf-muted">
                      Provenance envelopes and operator sign-off records for active scenarios.
                    </p>
                    <pre className="rf-mono" style={{ fontSize: "0.82rem", overflowX: "auto" }}>
                      {JSON.stringify(
                        activeScenario?.provenance ?? {
                          status: "NO_ACTIVE_SCENARIO",
                          policy: "All operational actions require operator JWT + audit log.",
                        },
                        null,
                        2
                      )}
                    </pre>
                  </div>
                </section>
              )}

              {teamSection === "settings" && (
                <section aria-label="Data Sources & Settings" className="rf-stack">
                  <div className="rf-card">
                    <h2 style={{ marginTop: 0 }}>Data Sources &amp; Synthetic Governance</h2>
                    <ul>
                      <li><strong>Data Mode:</strong> SYNTHETIC / DEMO_DATA only (no live operational railway feeds)</li>
                      <li><strong>Active Dataset:</strong> demo-corridor-v1 (GTFS reference purged)</li>
                      <li><strong>AWS Region:</strong> ap-south-1 (Stack: railfrost-demo)</li>
                      <li><strong>Auth Isolation:</strong> Separate Cognito pools for Operators (CUSTOM_AUTH) and Passengers</li>
                    </ul>
                  </div>
                </section>
              )}
            </>
          )}
        </main>
      </div>
    </>
  );
}
