import { useState, type FormEvent } from "react";
import type { RailfrostApiClient } from "../api/client";
import type { CognitoOperatorAuthClient, OperatorSession } from "../api/cognitoAuth";
import {
  formatUtcToIstLabel,
  type CorridorResponse,
  type OperatorOverviewResponse,
  type ScenarioStatusResponse,
  type StationZonesResponse,
} from "../api/contracts";
import { ProvenanceBanner } from "../components/ProvenanceBanner";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";

export interface OperationsCommandPageProps {
  apiClient: RailfrostApiClient;
  authClient: CognitoOperatorAuthClient;
  session: OperatorSession | null;
  onSessionChange: (nextSession: OperatorSession | null) => void;
  activeScenario: ScenarioStatusResponse | null;
  onSelectScenario: (scenarioId: string) => Promise<void>;
}

export function OperationsCommandPage({
  apiClient,
  authClient,
  session,
  onSessionChange,
  activeScenario,
  onSelectScenario,
}: OperationsCommandPageProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [needsNewPassword, setNeedsNewPassword] = useState(false);
  const [authMessage, setAuthMessage] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [isSigningIn, setIsSigningIn] = useState(false);

  const [overview, setOverview] = useState<OperatorOverviewResponse | null>(null);
  const [corridor, setCorridor] = useState<CorridorResponse | null>(null);
  const [stationZones, setStationZones] = useState<StationZonesResponse | null>(null);
  const [opsError, setOpsError] = useState<string | null>(null);
  const [isLoadingOps, setIsLoadingOps] = useState(false);

  const [operatorNote, setOperatorNote] = useState(
    "Operator review verified against AWS SQS/DynamoDB pipeline evidence."
  );
  const [actionResultMessage, setActionResultMessage] = useState<string | null>(null);
  const [isSubmittingAction, setIsSubmittingAction] = useState(false);

  const cognitoSummary = authClient.getConfigSummary();

  async function handleSignIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError(null);
    setAuthMessage(null);
    setIsSigningIn(true);
    try {
      const result = await authClient.signIn(username, password);
      if (result.kind === "NEW_PASSWORD_REQUIRED") {
        setNeedsNewPassword(true);
        setAuthMessage(result.message);
      } else {
        setNeedsNewPassword(false);
        setPassword("");
        onSessionChange(result.session);
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Cognito sign-in failed.");
    } finally {
      setIsSigningIn(false);
    }
  }

  async function handleCompleteNewPassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError(null);
    setIsSigningIn(true);
    try {
      const nextSession = await authClient.completeNewPassword(newPassword);
      setNeedsNewPassword(false);
      setPassword("");
      setNewPassword("");
      onSessionChange(nextSession);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Password challenge update failed.");
    } finally {
      setIsSigningIn(false);
    }
  }

  function handleSignOut() {
    authClient.signOut();
    onSessionChange(null);
    setOverview(null);
    setActionResultMessage(null);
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
      setOpsError(
        err instanceof Error ? err.message : "Failed to load corridor and station zone data."
      );
    } finally {
      setIsLoadingOps(false);
    }
  }

  async function loadOperatorOverview() {
    if (!session || !session.hasOperatorRole) {
      setOpsError("Operator group membership ('operator') is required.");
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
      setOpsError(
        err instanceof Error ? err.message : "Failed to retrieve operator overview from AWS API."
      );
    } finally {
      setIsLoadingOps(false);
    }
  }

  async function triggerOperatorAction(
    action: "ACKNOWLEDGE" | "REPLAY_DUPLICATE_EVENT" | "REPROCESS_FAILED_SCENARIO"
  ) {
    if (!session || !session.hasOperatorRole) {
      setOpsError("Authenticated 'operator' Cognito role is required.");
      return;
    }
    if (!activeScenario) {
      setOpsError("Select a scenario first.");
      return;
    }
    if (!operatorNote.trim()) {
      setOpsError("Operator audit note is required.");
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
        setActionResultMessage(`Acknowledgement recorded at ${formatUtcToIstLabel(res.acknowledged_at)}.`);
      }
      await Promise.all([onSelectScenario(activeScenario.scenario_id), loadOperatorOverview()]);
    } catch (err) {
      setOpsError(err instanceof Error ? err.message : "Operator action failed.");
    } finally {
      setIsSubmittingAction(false);
    }
  }

  return (
    <div className="rf-stack" aria-label="Operations Command Center">
      <section className="rf-card" aria-label="Operator Cognito Authentication">
        <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
          <h2 style={{ margin: 0, fontSize: "1.05rem" }}>
            Operations Command — Cognito JWT Operator Gate ({cognitoSummary.region})
          </h2>
          <StatusBadge
            tone={
              session?.hasOperatorRole ? "safe" : session ? "critical" : "warning"
            }
            label={
              session?.hasOperatorRole
                ? "AUTHENTICATED: operator GROUP"
                : session
                  ? "FORBIDDEN: MISSING operator GROUP"
                  : "UNAUTHENTICATED (GUEST)"
            }
          />
        </div>

        {!cognitoSummary.configured && (
          <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.75rem" }}>
            <strong>Cognito Env Configuration Pending:</strong> Populate{" "}
            <code>VITE_RAILFROST_COGNITO_USER_POOL_ID</code> and{" "}
            <code>VITE_RAILFROST_COGNITO_CLIENT_ID</code> after CloudFormation stack deployment to
            enable live <code>ALLOW_USER_SRP_AUTH</code> operator sign-in. Tokens are held solely in
            memory and never stored in <code>localStorage</code>.
          </div>
        )}

        {authError && (
          <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockEnd: "0.75rem" }}>
            {authError}
          </div>
        )}
        {authMessage && (
          <div className="rf-alert rf-alert--warning" role="status" style={{ marginBlockEnd: "0.75rem" }}>
            {authMessage}
          </div>
        )}

        {!session ? (
          needsNewPassword ? (
            <form onSubmit={(e) => void handleCompleteNewPassword(e)}>
              <div className="rf-form-group">
                <label htmlFor="rf-cog-new-pass">Set Permanent Operator Password</label>
                <input
                  id="rf-cog-new-pass"
                  type="password"
                  autoComplete="new-password"
                  className="rf-input"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  required
                />
              </div>
              <button type="submit" className="rf-btn rf-btn--primary" disabled={isSigningIn}>
                {isSigningIn ? "Updating Password..." : "Confirm New Password"}
              </button>
            </form>
          ) : (
            <form onSubmit={(e) => void handleSignIn(e)}>
              <div className="rf-card-grid">
                <div className="rf-form-group">
                  <label htmlFor="rf-cog-user">Operator Username / Email</label>
                  <input
                    id="rf-cog-user"
                    type="text"
                    autoComplete="username"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    className="rf-input"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                  />
                </div>
                <div className="rf-form-group">
                  <label htmlFor="rf-cog-pass">Password (SRP Auth)</label>
                  <div className="rf-row">
                    <input
                      id="rf-cog-pass"
                      type={showPassword ? "text" : "password"}
                      autoComplete="current-password"
                      className="rf-input"
                      style={{ flex: "1 1 180px" }}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      required
                    />
                    <button
                      type="button"
                      className="rf-btn"
                      aria-pressed={showPassword}
                      onClick={() => setShowPassword((prev) => !prev)}
                    >
                      {showPassword ? "Hide" : "Show"}
                    </button>
                  </div>
                </div>
              </div>
              <div className="rf-row">
                <button
                  type="submit"
                  className="rf-btn rf-btn--primary"
                  disabled={isSigningIn || !cognitoSummary.configured}
                >
                  {isSigningIn ? "Signing In via Cognito SRP..." : "Sign In to Operator Command"}
                </button>
                <button
                  type="button"
                  className="rf-btn"
                  disabled={isLoadingOps || !apiClient.isConfigured()}
                  onClick={() => void loadCorridorAndZones()}
                >
                  Load Public Corridor & Zone Fixtures (S3)
                </button>
              </div>
            </form>
          )
        ) : (
          <div className="rf-row" style={{ justifyContent: "space-between" }}>
            <div className="rf-muted" style={{ fontSize: "0.86rem" }}>
              Auth Flow: <code>{session.authFlow}</code> | Groups:{" "}
              <code>{session.groups.join(", ") || "none"}</code>
            </div>
            <div className="rf-row">
              {session.hasOperatorRole && (
                <button
                  type="button"
                  className="rf-btn rf-btn--primary"
                  disabled={isLoadingOps || !apiClient.isConfigured()}
                  onClick={() => void loadOperatorOverview()}
                >
                  {isLoadingOps ? "Refreshing Overview..." : "Refresh Operator Overview"}
                </button>
              )}
              <button type="button" className="rf-btn" onClick={handleSignOut}>
                Sign Out
              </button>
            </div>
          </div>
        )}

        {session && !session.hasOperatorRole && (
          <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockStart: "0.75rem" }}>
            <strong>403 Forbidden (Fail-Closed):</strong> This account is authenticated but lacks
            membership in the Cognito <code>operator</code> group. Operator overview, replay, and
            recovery actions are disabled.
          </div>
        )}
      </section>

      {opsError && (
        <div className="rf-alert rf-alert--critical" role="alert">
          {opsError}
        </div>
      )}

      {session?.hasOperatorRole && overview && (
        <>
          <section className="rf-card" aria-label="DLQ Exhaustion and Retry Monitor">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
              <h3 style={{ margin: 0 }}>Operator Overview & DLQ Exhaustion Status</h3>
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
              <div tabIndex={0} role="region" aria-labelledby="dlq-table-caption" className="rf-table-wrap" style={{ marginBlockEnd: "0.85rem" }}>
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
                        <td className="rf-mono">{entry.event_id}</td>
                        <td className="rf-mono">{entry.receive_count}</td>
                        <td className="rf-mono">{entry.reason_code}</td>
                        <td>{formatUtcToIstLabel(entry.archived_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div tabIndex={0} role="region" aria-labelledby="ops-scenarios-caption" className="rf-table-wrap">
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
                      <td>
                        <StatusBadge tone={toneForStatus(item.state)} label={item.state} />
                      </td>
                      <td>
                        <StatusBadge
                          tone={toneForStatus(item.freshness_status)}
                          label={item.freshness_status}
                        />
                      </td>
                      <td>{item.alert_gate_decision ?? "PENDING"}</td>
                      <td className="rf-mono">
                        {item.failure_reason_code ?? item.last_error_code ?? "-"}
                        {item.retry_count !== undefined ? ` (rcv ${item.retry_count})` : ""}
                      </td>
                      <td>{formatUtcToIstLabel(item.updated_at)}</td>
                      <td>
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
          </section>

          <section className="rf-card" aria-label="Controlled Operator Actions">
            <h3 style={{ marginBlockEnd: "0.45rem" }}>
              Controlled Operator Actions:{" "}
              <span className="rf-mono">{activeScenario?.scenario_id ?? "None selected"}</span>
            </h3>
            <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.85rem" }}>
              Requires Cognito <code>operator</code> JWT. Duplicate replay preserves the exact
              original <code>event_id</code> for Powertools idempotency proof; failed-scenario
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
              <div className="rf-alert rf-alert--safe" role="status" style={{ marginBlockStart: "0.75rem" }}>
                {actionResultMessage}
              </div>
            )}
          </section>

          <ProvenanceBanner
            provenance={overview.provenance}
            awsConnected={apiClient.isConfigured()}
            title="Operations Overview Provenance"
          />
        </>
      )}

      {(corridor || stationZones) && (
        <section className="rf-card" aria-label="S3 Corridor and Station Zones">
          <h3 style={{ marginBlockEnd: "0.5rem" }}>
            Authoritative Private S3 Fixtures — {corridor?.corridor_name ?? stationZones?.station_id}
          </h3>
          {stationZones && (
            <div tabIndex={0} role="region" aria-labelledby="s3-zones-caption" className="rf-table-wrap">
              <table className="rf-table">
                <caption id="s3-zones-caption">
                  {stationZones.station_name} ({stationZones.station_id}) Configured Capacities &amp; Baselines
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
                  {stationZones.zones.map((z) => (
                    <tr key={z.zone_id}>
                      <th scope="row" className="rf-mono">
                        {z.zone_id}
                      </th>
                      <td>
                        <StatusBadge
                          tone={z.configured_capacity === "UNKNOWN" ? "unknown" : "neutral"}
                          label={String(z.configured_capacity)}
                        />
                      </td>
                      <td>
                        <StatusBadge
                          tone={
                            !z.baseline || z.baseline.occupancy_baseline === "UNKNOWN"
                              ? "unknown"
                              : "neutral"
                          }
                          label={
                            z.baseline ? String(z.baseline.occupancy_baseline) : "UNKNOWN"
                          }
                        />
                      </td>
                      <td>{z.capacity_source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
