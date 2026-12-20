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
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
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
  const [selectedStationId, setSelectedStationId] = useState("DEMO-STN-03");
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

  const sectionMeta: Record<TeamSection, { title: string; subtitle: string }> = {
    overview: {
      title: "Command Overview",
      subtitle: "Monitor network conditions, synthetic disruption activity, and operational intelligence.",
    },
    network: {
      title: "Network Operations",
      subtitle: "Corridor topology, active synthetic train runs, block sections, and delay propagation.",
    },
    intelligence: {
      title: "Autonomous Intelligence",
      subtitle: "Five-engine deterministic assessment pipeline with advisory ML/AI evidence.",
    },
    twin: {
      title: "Digital Twin / Optimisation",
      subtitle: "Bounded multi-cycle corridor simulation, scenario comparison, and validated playbooks.",
    },
    impact: {
      title: "Passenger Impact",
      subtitle: "Operational state synchronized with privacy-safe traveller impact projections.",
    },
    facilities: {
      title: "Stations & Facilities",
      subtitle: "Verified step-free access, lift/ramp status, and accessibility graph constraints.",
    },
    audit: {
      title: "Evidence / Approvals / Audit",
      subtitle: "Cryptographic SHA-256 provenance envelopes, freshness state, and policy limitations.",
    },
    settings: {
      title: "Data Sources & Settings",
      subtitle: "Synthetic-only data governance, active dataset bundle, and AWS stack configuration.",
    },
  };

  const facList = Array.isArray(facilitiesData?.facilities)
    ? (facilitiesData.facilities as Array<Record<string, unknown>>)
    : [];
  const constraintList = Array.isArray(facilitiesData?.accessibility_constraints)
    ? (facilitiesData.accessibility_constraints as Array<Record<string, unknown>>)
    : [];
  const activeFreshness = activeScenario?.provenance?.freshness_status ?? "UNAVAILABLE";

  const renderTopSwitcher = () => (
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
  );

  return (
    <>
      <a href="#rf-main" className="rf-skip-link visually-hidden">
        Skip to main content
      </a>

      <div className={viewMode === "passenger" ? "rf-shell" : "rf-enterprise-shell"}>
        {viewMode !== "passenger" && (
          <aside className="rf-enterprise-sidebar" aria-label="Command Center Navigation">
            <div className="rf-sidebar-brand">
              <h1>RAILFROST</h1>
              <p>Railway Intelligence Platform</p>
            </div>

            <nav aria-label="Railway Team Dashboard sections" className="rf-sidebar-nav">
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
                  className="rf-sidebar-btn"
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
            </nav>

            <div style={{ borderTop: "1px solid rgba(255,255,255,0.12)", paddingTop: "12px", fontSize: "0.78rem", color: "#B6C6D9" }}>
              <div><strong>Environment:</strong> Synthetic Corridor</div>
              <div><strong>Dataset:</strong> demo-corridor-v1</div>
              <div><strong>Operator:</strong> {isOperatorAuthorized ? "Authorized (operator)" : "Sign-in required"}</div>
            </div>
          </aside>
        )}

        <div className="rf-enterprise-main">
          <header className="rf-enterprise-topbar">
            <div>
              {viewMode === "passenger" ? (
                <>
                  <h1 className="rf-brand-title" style={{ margin: 0, fontSize: "1.15rem" }}>RAILFROST</h1>
                  <div style={{ fontSize: "0.8rem", color: "var(--rf-text-muted)" }}>
                    Passenger Journey Companion · Synthetic Environment
                  </div>
                </>
              ) : (
                <>
                  <div style={{ fontWeight: 700, fontSize: "1.05rem", color: "var(--rf-text-primary)" }}>
                    {sectionMeta[teamSection].title}
                  </div>
                  <div style={{ fontSize: "0.8rem", color: "var(--rf-text-muted)" }}>
                    {sectionMeta[teamSection].subtitle}
                    {lastSyncedAt ? ` · Last synced ${formatUtcToIstLabel(lastSyncedAt)}` : ""}
                  </div>
                </>
              )}
            </div>
            <div className="rf-row" style={{ gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
              {viewMode !== "passenger" && (
                <>
                  <StatusBadge tone="warning" label="SYNTHETIC DATA" />
                  <StatusBadge tone={toneForStatus(activeFreshness)} label={`Freshness: ${activeFreshness}`} />
                </>
              )}
              {renderTopSwitcher()}
            </div>
          </header>

          <main
            id="rf-main"
            tabIndex={-1}
            className={
              viewMode === "passenger"
                ? "rf-stack rf-passenger-has-bottom-nav"
                : "rf-enterprise-content rf-stack"
            }
          >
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
            {activeScenario && isOperatorAuthorized && (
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

            {apiError && (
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
                  <div className="rf-row" style={{ justifyContent: "space-between", alignItems: "center" }}>
                    <div>
                      <h2 style={{ margin: 0 }}>Stations &amp; Facilities (Live API)</h2>
                      <p className="rf-muted" style={{ margin: "4px 0 0" }}>
                        Semantic step-free accessibility, lift verification, and graph constraints from <code>GET /v1/stations/&#123;stationId&#125;/facilities</code>.
                      </p>
                    </div>
                    <div className="rf-row" style={{ gap: "0.5rem" }}>
                      {["DEMO-STN-03"].map((st) => (
                        <button
                          key={st}
                          type="button"
                          className={`rf-btn ${selectedStationId === st ? "rf-btn--active" : ""}`}
                          onClick={() => void loadStationFacilities(st)}
                        >
                          Load {st}
                        </button>
                      ))}
                    </div>
                  </div>

                  {facilitiesLoading && <p className="rf-muted">Loading station facilities...</p>}
                  {facilitiesError && <p role="alert">Facilities error: {facilitiesError}</p>}

                  {facList.length > 0 && (
                    <>
                      <h3 style={{ marginTop: "1rem", marginBottom: "0.25rem" }}>Station Facility Nodes ({facList.length})</h3>
                      <div className="rf-facility-grid">
                        {facList.map((f, idx) => {
                          const fId = String(f.facility_id ?? idx);
                          const fType = String(f.type ?? "facility");
                          const fStatus = String(f.status ?? "UNKNOWN").toUpperCase();
                          const isStepFree = Boolean(f.step_free);
                          return (
                            <div key={fId} className="rf-facility-tile">
                              <div style={{ fontWeight: 700, fontSize: "0.9rem" }}>{fId}</div>
                              <div className="rf-muted" style={{ fontSize: "0.8rem", textTransform: "capitalize" }}>
                                Type: {fType.replace("_", " ")}
                              </div>
                              <div className="rf-row" style={{ gap: "0.35rem", flexWrap: "wrap" }}>
                                <StatusBadge
                                  tone={fStatus === "OPERATIONAL" || fStatus === "AVAILABLE" ? "safe" : toneForStatus(fStatus)}
                                  label={fStatus}
                                />
                                <StatusBadge
                                  tone={isStepFree ? "safe" : "warning"}
                                  label={isStepFree ? "Step-Free" : "Not Step-Free"}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </>
                  )}

                  {constraintList.length > 0 && (
                    <>
                      <h3 style={{ marginTop: "1.25rem", marginBottom: "0.5rem" }}>
                        Accessibility Constraints &amp; Restricted Edges ({constraintList.length})
                      </h3>
                      <div style={{ overflowX: "auto" }}>
                        <table className="rf-table">
                          <thead>
                            <tr>
                              <th>Edge ID</th>
                              <th>From Node</th>
                              <th>To Node</th>
                              <th>Step-Free</th>
                              <th>Status</th>
                            </tr>
                          </thead>
                          <tbody>
                            {constraintList.map((c, idx) => (
                              <tr key={String(c.edge_id ?? idx)}>
                                <td className="rf-mono">{String(c.edge_id ?? "UNKNOWN")}</td>
                                <td className="rf-mono">{String(c.from_node ?? "—")}</td>
                                <td className="rf-mono">{String(c.to_node ?? "—")}</td>
                                <td>
                                  <StatusBadge
                                    tone={Boolean(c.step_free) ? "safe" : "warning"}
                                    label={Boolean(c.step_free) ? "YES" : "NO"}
                                  />
                                </td>
                                <td>
                                  <StatusBadge
                                    tone={toneForStatus(String(c.status ?? "UNKNOWN"))}
                                    label={String(c.status ?? "UNKNOWN")}
                                  />
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}

                  {facilitiesData && (
                    <details className="rf-details" style={{ marginTop: "1rem" }}>
                      <summary>Raw Facilities Evidence Payload (JSON)</summary>
                      <pre className="rf-mono" style={{ fontSize: "0.8rem", overflowX: "auto" }}>
                        {JSON.stringify(facilitiesData, null, 2)}
                      </pre>
                    </details>
                  )}
                </div>
              </section>
            )}

            {teamSection === "audit" && (
              <section aria-label="Evidence / Approvals / Audit" className="rf-stack">
                <div className="rf-card">
                  <h2 style={{ marginTop: 0 }}>Evidence, Approvals &amp; Audit Trail</h2>
                  <p className="rf-muted">
                    Cryptographic provenance envelopes and deterministic policy constraints for active scenarios.
                  </p>
                  {activeScenario?.provenance ? (
                    <>
                      <div className="rf-kv-grid">
                        <div className="rf-kv-box">
                          <div className="rf-kv-label">Scenario ID</div>
                          <div className="rf-kv-value rf-mono">{activeScenario.scenario_id}</div>
                        </div>
                        <div className="rf-kv-box">
                          <div className="rf-kv-label">Data Mode &amp; Dataset</div>
                          <div className="rf-kv-value">
                            {activeScenario.provenance.data_mode} · {activeScenario.provenance.dataset_version}
                          </div>
                        </div>
                        <div className="rf-kv-box">
                          <div className="rf-kv-label">Freshness Status</div>
                          <div className="rf-kv-value">
                            <StatusBadge
                              tone={toneForStatus(activeScenario.provenance.freshness_status)}
                              label={activeScenario.provenance.freshness_status}
                            />
                          </div>
                        </div>
                        <div className="rf-kv-box">
                          <div className="rf-kv-label">Generated Timestamp</div>
                          <div className="rf-kv-value">
                            {formatUtcToIstLabel(activeScenario.provenance.generated_at)}
                          </div>
                        </div>
                      </div>
                      <div className="rf-kv-box" style={{ marginTop: "12px" }}>
                        <div className="rf-kv-label">Canonical Input Hash (SHA-256)</div>
                        <div className="rf-kv-value rf-mono" style={{ fontSize: "0.82rem" }}>
                          {activeScenario.provenance.input_hash}
                        </div>
                      </div>
                      <details className="rf-details" style={{ marginTop: "1rem" }}>
                        <summary>Full Provenance Envelope (JSON)</summary>
                        <pre className="rf-mono" style={{ fontSize: "0.8rem", overflowX: "auto" }}>
                          {JSON.stringify(activeScenario.provenance, null, 2)}
                        </pre>
                      </details>
                    </>
                  ) : (
                    <div className="rf-alert rf-alert--unknown" role="status">
                      No active scenario loaded yet. Run or select a scenario in <strong>Command Overview</strong> to inspect its SHA-256 provenance envelope and audit trail.
                    </div>
                  )}
                </div>
              </section>
            )}

            {teamSection === "settings" && (
              <section aria-label="Data Sources & Settings" className="rf-stack">
                <div className="rf-card">
                  <h2 style={{ marginTop: 0 }}>Data Sources &amp; Synthetic Governance</h2>
                  <p className="rf-muted">
                    RAILFROST uses internally generated synthetic railway data. It is a simulation and decision-support platform, not a source of live train operations.
                  </p>
                  <div className="rf-kv-grid">
                    <div className="rf-kv-box">
                      <div className="rf-kv-label">Data Mode</div>
                      <div className="rf-kv-value">SYNTHETIC / DEMO_DATA only</div>
                    </div>
                    <div className="rf-kv-box">
                      <div className="rf-kv-label">Active Dataset</div>
                      <div className="rf-kv-value">demo-corridor-v1 (v2.0.0)</div>
                    </div>
                    <div className="rf-kv-box">
                      <div className="rf-kv-label">AWS Deployment</div>
                      <div className="rf-kv-value">ap-south-1 · railfrost-demo</div>
                    </div>
                    <div className="rf-kv-box">
                      <div className="rf-kv-label">Auth Isolation</div>
                      <div className="rf-kv-value">Separate Operator (CUSTOM_AUTH) &amp; Passenger (SRP) Pools</div>
                    </div>
                  </div>
                </div>
              </section>
            )}
              </>
            )}
          </main>
        </div>
      </div>
    </>
  );
}
