import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RailfrostApiClient, RailfrostApiError } from "../api/client";
import { CognitoOperatorAuthClient, type OperatorSession } from "../api/cognitoAuth";
import {
  DATASET_VERSION,
  ENGINE_BUNDLE_VERSION,
  type CreateScenarioRequest,
  type ScenarioStatusResponse,
} from "../api/contracts";
import { AlertGatePanel } from "../components/AlertGatePanel";
import { PipelineTelemetryStrip } from "../components/PipelineTelemetryStrip";
import { ProvenanceBanner } from "../components/ProvenanceBanner";
import { ScenarioLabForm } from "../components/ScenarioLabForm";
import { StatusBadge } from "../components/StatusBadge";
import { FogbridgePanel } from "../features/fogbridge/FogbridgePanel";
import { FogcastPanel } from "../features/fogcast/FogcastPanel";
import { JourneyguardPanel } from "../features/journeyguard/JourneyguardPanel";
import { PlatformflowPanel } from "../features/platformflow/PlatformflowPanel";
import { OperationsCommandPage } from "../pages/OperationsCommandPage";
import { PassengerMobilePage } from "../pages/PassengerMobilePage";
import {
  createInitialTelemetryState,
  derivePipelineTelemetryFromServer,
  type ViewMode,
} from "../state/scenarioState";

export interface AppProps {
  apiClient?: RailfrostApiClient;
  authClient?: CognitoOperatorAuthClient;
  pollIntervalMs?: number;
}

const MAX_POLL_CYCLES = 40;
const NON_TERMINAL_STATES = new Set(["ACCEPTED", "PROCESSING", "RETRY_PENDING"]);

export function App({ apiClient: injectedApi, authClient: injectedAuth, pollIntervalMs = 1500 }: AppProps = {}) {
  const apiClient = useMemo(() => injectedApi ?? new RailfrostApiClient(), [injectedApi]);
  const authClient = useMemo(() => injectedAuth ?? new CognitoOperatorAuthClient(), [injectedAuth]);

  const [viewMode, setViewMode] = useState<ViewMode>("split");
  const [operatorSession, setOperatorSession] = useState<OperatorSession | null>(null);
  const [activeScenario, setActiveScenario] = useState<ScenarioStatusResponse | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isPolling, setIsPolling] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);
  const pollCountRef = useRef(0);

  const awsConfigured = apiClient.isConfigured();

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
        setApiError("Polling window elapsed; use manual refresh to check scenario progress.");
        return;
      }
      void fetchScenarioStatus(activeScenario.scenario_id).catch((err) => {
        setApiError(
          err instanceof RailfrostApiError
            ? `${err.errorCode}: ${err.message}`
            : "Error polling scenario status from AWS API."
        );
        setIsPolling(false);
      });
    }, pollIntervalMs);

    return () => clearInterval(timer);
  }, [activeScenario?.scenario_id, activeScenario?.state, fetchScenarioStatus, pollIntervalMs]);

  async function handleSubmitScenario(payload: CreateScenarioRequest, idempotencyKey?: string) {
    setApiError(null);
    setIsSubmitting(true);
    try {
      const accepted = await apiClient.createScenario(payload, { idempotencyKey });
      const initialResponse: ScenarioStatusResponse = {
        ...accepted,
        corridor_id: payload.corridor_id,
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
    } catch (err) {
      setApiError(
        err instanceof RailfrostApiError
          ? `${err.errorCode} (${err.statusCode}): ${err.message}`
          : "Unexpected error submitting scenario to AWS API."
      );
    } finally {
      setIsSubmitting(false);
    }
  }

  const telemetry = activeScenario
    ? derivePipelineTelemetryFromServer(activeScenario, awsConfigured)
    : createInitialTelemetryState(awsConfigured);

  const defaultProvenance = activeScenario?.provenance ?? {
    data_mode: "DEMO_DATA",
    dataset_version: DATASET_VERSION,
    engine_bundle_version: ENGINE_BUNDLE_VERSION,
    generated_at: new Date().toISOString(),
    input_hash: "PENDING_SCENARIO_SUBMISSION",
    freshness_status: "UNKNOWN",
    limitations: [
      "Synthetic corridor fixtures only (demo-corridor-v1); never live NTES/CRIS timings.",
      "Submit a scenario to inspect verified AWS EventBridge/SQS/Worker DynamoDB provenance.",
    ],
  };

  return (
    <>
      <a href="#rf-main" className="rf-skip-link visually-hidden">
        Skip to main content
      </a>

      <div className="rf-shell">
        <header className="rf-header">
          <div>
            <h1 className="rf-brand-title">RAILFROST v{ENGINE_BUNDLE_VERSION}</h1>
            <p className="rf-muted" style={{ margin: 0, fontSize: "0.88rem" }}>
              Winter Fog Disruption Decision Support &mdash; Event-Driven AWS Serverless Architecture (
              <code>ap-south-1</code>)
            </p>
          </div>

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
            </ul>
          </nav>
        </header>

        <main id="rf-main" tabIndex={-1} className="rf-stack">
          <PipelineTelemetryStrip
            scenarioId={activeScenario?.scenario_id ?? null}
            telemetry={telemetry}
            retryCount={activeScenario?.retry_count}
            maxReceiveCount={activeScenario?.max_receive_count}
            dlqArchived={activeScenario?.dlq_archived}
            failureReasonCode={activeScenario?.failure_reason_code}
          />

          {activeScenario && (
            <div className="rf-row" style={{ justifyContent: "space-between" }}>
              <StatusBadge
                tone="cyan"
                label={`Active Scenario: ${activeScenario.scenario_id} (${activeScenario.state})`}
              />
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
            <div className="rf-alert rf-alert--critical" role="alert">
              <strong>API Communication Notice:</strong> {apiError}
            </div>
          )}

          {viewMode === "split" && (
            <div className="rf-split-grid">
              <div className="rf-stack">
                <ScenarioLabForm
                  awsConfigured={awsConfigured}
                  isSubmitting={isSubmitting}
                  onSubmit={handleSubmitScenario}
                />

                {activeScenario?.bundle ? (
                  <>
                    <AlertGatePanel engine={activeScenario.bundle.engines.alert_gate} />
                    <FogcastPanel engine={activeScenario.bundle.engines.fogcast} />
                    <FogbridgePanel engine={activeScenario.bundle.engines.fogbridge} />
                    <PlatformflowPanel engine={activeScenario.bundle.engines.platformflow} />
                    <JourneyguardPanel engine={activeScenario.bundle.engines.journeyguard} />
                    <ProvenanceBanner provenance={defaultProvenance} awsConnected={awsConfigured} />
                  </>
                ) : (
                  <ProvenanceBanner provenance={defaultProvenance} awsConnected={awsConfigured} />
                )}
              </div>

              <aside aria-label="Passenger Mobile Live Preview">
                <PassengerMobilePage
                  scenario={activeScenario}
                  awsConfigured={awsConfigured}
                  isPolling={isPolling}
                  errorMessage={null}
                />
              </aside>
            </div>
          )}

          {viewMode === "passenger" && (
            <PassengerMobilePage
              scenario={activeScenario}
              awsConfigured={awsConfigured}
              isPolling={isPolling}
              errorMessage={apiError}
            />
          )}

          {viewMode === "operations" && (
            <OperationsCommandPage
              apiClient={apiClient}
              authClient={authClient}
              session={operatorSession}
              onSessionChange={setOperatorSession}
              activeScenario={activeScenario}
              onSelectScenario={fetchScenarioStatus}
            />
          )}
        </main>
      </div>
    </>
  );
}
