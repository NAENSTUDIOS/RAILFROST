import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  CognitoJudgeAuthClient,
  type JudgeScenarioListResponse,
  type JudgeScenarioResponse,
  type JudgeSession,
} from "../api/cognitoAuth";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
import "./judgeWorkspace.css";

type AuthMode = "sign-in" | "sign-up" | "verify";

const ENGINE_NAMES = [
  "FOGCAST",
  "FOGBRIDGE",
  "PLATFORMFLOW",
  "JOURNEYGUARD",
  "ALERT_GATE",
];

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function resultEnginePanels(response: JudgeScenarioResponse | null) {
  const bundle = asRecord(response?.bundle);
  return {
    ...asRecord(bundle.engines),
    alert_gate: bundle.alert_gate,
  };
}

export function JudgeWorkspacePage() {
  const authClient = useMemo(() => new CognitoJudgeAuthClient(), []);
  const [session, setSession] = useState<JudgeSession | null>(null);
  const [authMode, setAuthMode] = useState<AuthMode>("sign-in");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmationCode, setConfirmationCode] = useState("");
  const [scenarioType, setScenarioType] = useState("DENSE_WINTER_FOG");
  const [severity, setSeverity] = useState("HIGH");
  const [delayMinutes, setDelayMinutes] = useState("30");
  const [history, setHistory] = useState<JudgeScenarioListResponse | null>(null);
  const [selected, setSelected] = useState<JudgeScenarioResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const loadHistory = useCallback(async (activeSession: JudgeSession) => {
    const response = await authClient.listScenarios(activeSession);
    setHistory(response);
    return response;
  }, [authClient]);

  const loadScenario = useCallback(async (
    scenarioId: string,
    activeSession: JudgeSession
  ) => {
    const response = await authClient.getScenario(scenarioId, activeSession);
    setSelected(response);
    return response;
  }, [authClient]);

  useEffect(() => {
    if (!session || !selected?.scenario_id || ["COMPLETE", "FAILED"].includes(selected.state)) {
      return;
    }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const [latest] = await Promise.all([
          loadScenario(selected.scenario_id, session),
          loadHistory(session),
        ]);
        if (active && ["COMPLETE", "FAILED"].includes(latest.state)) {
          return;
        }
      } catch (requestError) {
        if (active) {
          setError(requestError instanceof Error ? requestError.message : "Judge refresh failed.");
        }
      }
      if (active) {
        timer = setTimeout(() => void refresh(), 1800);
      }
    };
    timer = setTimeout(() => void refresh(), 1800);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [loadHistory, loadScenario, selected?.scenario_id, selected?.state, session]);

  async function handleAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      if (authMode === "sign-up") {
        await authClient.signUp(email, password);
        setAuthMode("verify");
        setMessage("Check your email for the confirmation code, then verify your address.");
      } else if (authMode === "verify") {
        await authClient.confirmSignUp(email, confirmationCode);
        setAuthMode("sign-in");
        setPassword("");
        setConfirmationCode("");
        setMessage("Email verified. Sign in to open your private Judge Workspace.");
      } else {
        const signedIn = await authClient.signIn(email, password);
        setSession(signedIn);
        setPassword("");
        const response = await loadHistory(signedIn);
        const firstScenario = response.scenarios[0];
        if (firstScenario) {
          await loadScenario(firstScenario.scenario_id, signedIn);
        }
      }
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Judge authentication failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleResendCode() {
    setError(null);
    setMessage(null);
    try {
      await authClient.resendCode(email);
      setMessage("A new confirmation code was requested.");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Could not resend confirmation code.");
    }
  }

  async function handleCreateScenario(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!session) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const created = await authClient.createScenario(
        {
          corridor_id: "DEMO-FOG-CORRIDOR-1",
          occurred_at: new Date().toISOString(),
          data_mode: "SIMULATED",
          disruption: {
            disruption_type: scenarioType,
            severity,
            seed_delay_minutes: Number(delayMinutes),
            origin_station_id: "DEMO-STN-01",
            affected_service_id: "DEMO-SVC-101",
          },
          passenger_routing_preferences: {
            step_free_required: true,
            avoid_crowded_zones: true,
          },
          origin_node_id: "NODE-PF-1",
          destination_node_id: "NODE-PF-2",
        },
        session
      );
      setSelected(created);
      await loadHistory(session);
      setMessage("Synthetic scenario accepted for bounded deterministic assessment.");
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Scenario submission failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSelectScenario(scenarioId: string) {
    if (!session) return;
    setError(null);
    try {
      await loadScenario(scenarioId, session);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : "Could not load this scenario.");
    }
  }

  function handleSignOut() {
    authClient.signOut();
    setSession(null);
    setHistory(null);
    setSelected(null);
    setPassword("");
    setMessage(null);
    setError(null);
  }

  const panels = resultEnginePanels(selected);

  return (
    <main className="rf-judge-workspace">
      <div className="rf-judge-workspace-banner" role="note">
        JUDGE WORKSPACE — RESTRICTED — SYNTHETIC DATA — NO OPERATOR PERMISSIONS
      </div>
      <header className="rf-preview-header">
        <div>
          <p className="rf-eyebrow">RAILFROST · PRIVATE JUDGE IDENTITY</p>
          <h1>Judge Workspace</h1>
          <p className="rf-muted">
            Register and verify your email to submit bounded synthetic scenarios and view only
            your own execution history.
          </p>
        </div>
        <div className="rf-row">
          <a className="rf-btn" href="/judge">Public Read-Only Preview</a>
          <a className="rf-btn" href="/">Command Center Login</a>
        </div>
      </header>

      {!session ? (
        <section className="rf-card" aria-labelledby="judge-auth-heading">
          <div className="rf-row" style={{ justifyContent: "space-between" }}>
            <h2 id="judge-auth-heading">
              {authMode === "verify" ? "Verify your email" : authMode === "sign-up" ? "Create judge account" : "Judge sign-in"}
            </h2>
            <StatusBadge tone={authClient.isConfigured() ? "safe" : "warning"} label={authClient.isConfigured() ? "COGNITO CONFIGURED" : "COGNITO NOT CONFIGURED"} />
          </div>
          {!authClient.isConfigured() && (
            <p className="rf-alert rf-alert--warning">
              Judge registration and sign-in require the dedicated Judge Cognito pool configuration.
            </p>
          )}
          {error && <p className="rf-alert rf-alert--critical" role="alert">{error}</p>}
          {message && <p className="rf-alert rf-alert--warning" role="status">{message}</p>}
          <form onSubmit={(event) => void handleAuth(event)}>
            <div className="rf-card-grid">
              <div className="rf-form-group">
                <label htmlFor="judge-email">Email address</label>
                <input
                  id="judge-email"
                  className="rf-input"
                  type="email"
                  autoComplete="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                />
              </div>
              {authMode !== "verify" && (
                <div className="rf-form-group">
                  <label htmlFor="judge-password">Password</label>
                  <input
                    id="judge-password"
                    className="rf-input"
                    type="password"
                    autoComplete={authMode === "sign-up" ? "new-password" : "current-password"}
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    required
                  />
                </div>
              )}
              {authMode === "verify" && (
                <div className="rf-form-group">
                  <label htmlFor="judge-confirmation-code">Email confirmation code</label>
                  <input
                    id="judge-confirmation-code"
                    className="rf-input"
                    autoComplete="one-time-code"
                    value={confirmationCode}
                    onChange={(event) => setConfirmationCode(event.target.value)}
                    required
                  />
                </div>
              )}
            </div>
            <div className="rf-row">
              <button className="rf-btn rf-btn--primary" type="submit" disabled={busy || !authClient.isConfigured()}>
                {busy ? "Please wait..." : authMode === "verify" ? "Verify Email" : authMode === "sign-up" ? "Register" : "Sign In"}
              </button>
              {authMode === "sign-in" && (
                <button className="rf-btn" type="button" onClick={() => setAuthMode("sign-up")}>Register</button>
              )}
              {authMode === "sign-up" && (
                <button className="rf-btn" type="button" onClick={() => setAuthMode("sign-in")}>Back to Sign In</button>
              )}
              {authMode === "verify" && (
                <button className="rf-btn" type="button" onClick={() => void handleResendCode()}>Resend Code</button>
              )}
            </div>
          </form>
        </section>
      ) : (
        <>
          <section className="rf-card rf-judge-workspace-summary">
            <div>
              <p className="rf-eyebrow">SIGNED IN AS JUDGE</p>
              <strong>{session.email || "Verified judge account"}</strong>
            </div>
            <div className="rf-judge-quota">
              <span>Scenarios remaining today</span>
              <strong>{history?.quota.scenarios_remaining_today ?? "—"}</strong>
              <span>Concurrent executions: {history?.quota.active_executions ?? "—"} / {history?.quota.max_concurrent_executions ?? "—"}</span>
            </div>
            <button type="button" className="rf-btn" onClick={handleSignOut}>Sign Out</button>
          </section>

          {error && <p className="rf-alert rf-alert--critical" role="alert">{error}</p>}
          {message && <p className="rf-alert rf-alert--warning" role="status">{message}</p>}

          {!authClient.isApiConfigured() && (
            <p className="rf-alert rf-alert--warning">
              Judge API base URL is not configured. Authentication is available, but scenario operations remain disabled.
            </p>
          )}

          <div className="rf-judge-workspace-grid">
            <section className="rf-card">
              <p className="rf-eyebrow">SCENARIO LAB</p>
              <h2>Submit a synthetic disruption</h2>
              <p className="rf-muted">
                Uses the validated demo corridor and deterministic engine pipeline. AI/ML advisory,
                passenger notifications, simulations, and operator actions are unavailable here.
              </p>
              <form onSubmit={(event) => void handleCreateScenario(event)}>
                <div className="rf-form-group">
                  <label htmlFor="judge-disruption-type">Disruption preset</label>
                  <select
                    id="judge-disruption-type"
                    className="rf-input"
                    value={scenarioType}
                    onChange={(event) => setScenarioType(event.target.value)}
                  >
                    <option value="DENSE_WINTER_FOG">Dense winter fog</option>
                    <option value="SIGNAL_FAILURE">Signal failure</option>
                    <option value="TRACK_OBSTRUCTION">Track obstruction</option>
                  </select>
                </div>
                <div className="rf-card-grid">
                  <div className="rf-form-group">
                    <label htmlFor="judge-severity">Severity</label>
                    <select id="judge-severity" className="rf-input" value={severity} onChange={(event) => setSeverity(event.target.value)}>
                      <option value="LOW">Low</option>
                      <option value="MEDIUM">Medium</option>
                      <option value="HIGH">High</option>
                      <option value="SEVERE">Severe</option>
                    </select>
                  </div>
                  <div className="rf-form-group">
                    <label htmlFor="judge-delay">Estimated seed delay (minutes)</label>
                    <input
                      id="judge-delay"
                      className="rf-input"
                      type="number"
                      min="0"
                      max="180"
                      value={delayMinutes}
                      onChange={(event) => setDelayMinutes(event.target.value)}
                      required
                    />
                  </div>
                </div>
                <button
                  className="rf-btn rf-btn--primary"
                  type="submit"
                  disabled={busy || !authClient.isApiConfigured() || !history?.quota.scenarios_remaining_today}
                >
                  {busy ? "Submitting..." : "Run Deterministic Assessment"}
                </button>
              </form>
            </section>

            <section className="rf-card">
              <p className="rf-eyebrow">PRIVATE EXECUTION HISTORY</p>
              <h2>Your scenarios</h2>
              {!history?.scenarios.length ? (
                <p className="rf-muted">No scenarios in your account yet.</p>
              ) : (
                <ul className="rf-judge-history">
                  {history.scenarios.map((scenario) => (
                    <li key={scenario.scenario_id}>
                      <button type="button" className="rf-judge-history-item" onClick={() => void handleSelectScenario(scenario.scenario_id)}>
                        <span>{scenario.scenario_id}</span>
                        <StatusBadge tone={toneForStatus(scenario.state)} label={scenario.state} />
                        <span className="rf-muted">{scenario.freshness_status}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {selected && (
            <section className="rf-card">
              <div className="rf-row" style={{ justifyContent: "space-between" }}>
                <div>
                  <p className="rf-eyebrow">EXECUTION RESULT</p>
                  <h2>{selected.scenario_id}</h2>
                </div>
                <StatusBadge tone={toneForStatus(selected.state)} label={selected.state} />
              </div>
              <p className="rf-muted">
                This result is served by the authenticated Judge API. It is not a precomputed
                snapshot or a claim of AWS verification outside the configured deployment.
              </p>
              {Object.keys(panels).length > 0 ? (
                <div className="rf-judge-engine-grid">
                  {ENGINE_NAMES.map((name) => {
                    const panel = Object.values(panels).find(
                      (value) => asRecord(value).engine_name === name
                    );
                    const panelData = asRecord(panel);
                    return (
                      <article className="rf-card" key={name}>
                        <h3>{name}</h3>
                        <StatusBadge
                          tone={toneForStatus(String(panelData.status ?? "UNKNOWN"))}
                          label={String(panelData.status ?? "UNKNOWN")}
                        />
                        <details className="rf-preview-details">
                          <summary>Inspect result evidence</summary>
                          <pre className="rf-preview-json">{pretty(panelData.result ?? panelData)}</pre>
                        </details>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <p className="rf-muted">Processing or no validated engine result is available yet.</p>
              )}
            </section>
          )}
        </>
      )}
      <footer className="rf-preview-footer">
        <span>JUDGE IDENTITY · OWNER-SCOPED SCENARIOS · SYNTHETIC DATA ONLY</span>
        <a href="/judge">Open public read-only preview</a>
      </footer>
    </main>
  );
}
