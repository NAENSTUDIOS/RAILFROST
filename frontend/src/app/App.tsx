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

  const [viewMode, setViewMode] = useState<ViewMode>("split");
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
            <nav aria-label="Application view modes">
              <ul className="rf-nav-list">
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "split" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "split" ? "page" : undefined}
                    onClick={() => setViewMode("split")}
                  >
                    Split Live Demo
                  </button>
                </li>
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "passenger" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "passenger" ? "page" : undefined}
                    onClick={() => setViewMode("passenger")}
                  >
                    Passenger Mobile
                  </button>
                </li>
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "operations" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "operations" ? "page" : undefined}
                    onClick={() => setViewMode("operations")}
                  >
                    Operations Command
                  </button>
                </li>
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "ai" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "ai" ? "page" : undefined}
                    onClick={() => setViewMode("ai")}
                  >
                    AI Intelligence
                  </button>
                </li>
                <li>
                  <button
                    type="button"
                    className={`rf-btn ${viewMode === "studio" ? "rf-btn--active" : ""}`}
                    aria-current={viewMode === "studio" ? "page" : undefined}
                    onClick={() => setViewMode("studio")}
                  >
                    Simulation Studio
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
              <div className="rf-row" style={{ flexWrap: "wrap", gap: "0.35rem" }}>
                <button type="button" className="rf-btn" onClick={() => setViewMode("operations")}>Command Overview</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("operations")}>Network Operations</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("ai")}>Autonomous Intelligence</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("studio")}>Digital Twin / Optimisation</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("split")}>Passenger Impact</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("operations")}>Stations &amp; Facilities</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("ai")}>Evidence / Approvals / Audit</button>
                <button type="button" className="rf-btn" onClick={() => setViewMode("studio")}>Data Sources &amp; Settings</button>
              </div>
            </nav>
          )}
          {/* Active scenario quick bar ONLY in authorized operator/studio modes (never leak scenario_id in public Split or Passenger) */}
          {activeScenario && isOperatorAuthorized && (viewMode === "operations" || viewMode === "studio") && (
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

          {/* Render API notice ONCE in Split / Operations (Passenger mode displays passengerError cleanly inside PassengerMobilePage) */}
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

          {viewMode === "split" && (
            <PublicSplitDemo scenario={activeScenario} isPolling={isPolling} />
          )}

          {viewMode === "passenger" && (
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
          )}

          {viewMode === "operations" && (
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
          )}

          {viewMode === "ai" && (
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
          )}

          {viewMode === "studio" && (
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
          )}
        </main>
      </div>
    </>
  );
}
