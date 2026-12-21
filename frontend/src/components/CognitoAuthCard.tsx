import { useState, type FormEvent, type ReactNode } from "react";
import {
  isAuthorizedOperatorSession,
  type CognitoOperatorAuthClient,
  type OperatorSession,
} from "../api/cognitoAuth";
import { StatusBadge } from "./StatusBadge";

export interface CognitoAuthCardProps {
  authClient: CognitoOperatorAuthClient;
  session: OperatorSession | null;
  onSessionChange: (nextSession: OperatorSession | null) => void;
  mode: "submission" | "operator";
  extraUnauthActions?: ReactNode;
  extraAuthActions?: ReactNode;
}

export function CognitoAuthCard({
  authClient,
  session,
  onSessionChange,
  mode,
  extraUnauthActions,
  extraAuthActions,
}: CognitoAuthCardProps) {
  // Submission mode state (legacy v2 Scenario Lab SRP flow)
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [needsNewPassword, setNeedsNewPassword] = useState(false);

  // Command Center mode state (strictly code-only CUSTOM_AUTH — zero email or password inputs)
  const [accessCode, setAccessCode] = useState("");

  const [authMessage, setAuthMessage] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [isSigningIn, setIsSigningIn] = useState(false);

  const cognitoSummary = authClient.getConfigSummary();
  const isOperatorMode = mode === "operator";
  const isConfigured = isOperatorMode
    ? cognitoSummary.codeAuthConfigured ?? cognitoSummary.configured
    : cognitoSummary.configured;
  const isAuthorizedOperator = isAuthorizedOperatorSession(
    session,
    cognitoSummary.designatedOperatorUsername,
    cognitoSummary.commandClientId
  );

  async function handleRedeemCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAuthError(null);
    setAuthMessage(null);
    setIsSigningIn(true);
    try {
      const redeemed = await authClient.redeemAccessCode(accessCode);
      setAccessCode("");
      onSessionChange(redeemed);
    } catch (err) {
      setAccessCode("");
      setAuthError(
        err instanceof Error
          ? err.message
          : "Command Center Access Code verification failed."
      );
    } finally {
      setIsSigningIn(false);
    }
  }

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
    setNeedsNewPassword(false);
    setPassword("");
    setNewPassword("");
    setAccessCode("");
    setAuthError(null);
    setAuthMessage(null);
    onSessionChange(null);
  }

  const badgeTone = session ? (isAuthorizedOperator ? "safe" : "critical") : "warning";

  const badgeLabel = session
    ? isAuthorizedOperator
      ? "COMMAND UNLOCKED: operator"
      : !session.hasOperatorRole
        ? "FORBIDDEN: MISSING operator GROUP"
        : session.authFlow !== "ALLOW_CUSTOM_AUTH"
          ? "FORBIDDEN: COMMAND CODE AUTH REQUIRED"
          : "FORBIDDEN: DESIGNATED OPERATOR REQUIRED"
    : isOperatorMode
      ? "LOCKED — ONE-TIME ACCESS CODE REQUIRED"
      : "DESIGNATED OPERATOR SIGN-IN REQUIRED";

  const isCompactSignedIn = Boolean(session) && !isOperatorMode && isAuthorizedOperator;

  return (
    <section
      className={isCompactSignedIn ? "rf-card rf-card--compact" : "rf-card"}
      aria-label={isOperatorMode ? "Command Center Code-Only Authentication" : "Cognito User Authentication"}
    >
      <div
        className="rf-row"
        style={{
          justifyContent: "space-between",
          marginBlockEnd: isCompactSignedIn ? "0.25rem" : "0.65rem",
        }}
      >
        <h2 style={{ margin: 0, fontSize: isCompactSignedIn ? "0.95rem" : "1.05rem" }}>
          {isOperatorMode
            ? `Command Center Access (${cognitoSummary.region})`
            : `Cognito User Session (${cognitoSummary.region})`}
        </h2>
        <StatusBadge tone={badgeTone} label={badgeLabel} />
      </div>

      {!isConfigured && (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.75rem" }}>
          <strong>Cognito Env Pending:</strong>{" "}
          {isOperatorMode
            ? "Set VITE_RAILFROST_COGNITO_USER_POOL_ID and VITE_RAILFROST_COGNITO_COMMAND_CLIENT_ID for ALLOW_CUSTOM_AUTH code unlock."
            : "Set VITE_RAILFROST_COGNITO_USER_POOL_ID and VITE_RAILFROST_COGNITO_CLIENT_ID after stack deploy (tokens stay strictly in memory)."}
        </div>
      )}

      {isOperatorMode && !session && (
        <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.84rem" }}>
          Code-only designated operator authentication (Cognito <code>CUSTOM_AUTH</code>). Enter a
          128-bit single-use Command Center Access Code (10-minute expiry, 5 max attempts,
          hash-verified server-side).
        </p>
      )}

      {!isOperatorMode && !session && (
        <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.84rem" }}>
          Scenario submission (<code>POST /v1/scenarios</code>) requires the designated{" "}
          <code>operator</code> account unlocked via <code>OperatorCommandClient</code>. Public
          read-only corridor, station-zone, and scenario views stay open.
        </p>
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
        isOperatorMode ? (
          <form onSubmit={(e) => void handleRedeemCode(e)}>
            <div className="rf-form-group">
              <label htmlFor="rf-op-access-code">Command Center Access Code</label>
              <input
                id="rf-op-access-code"
                type="text"
                autoComplete="one-time-code"
                autoCorrect="off"
                autoCapitalize="characters"
                spellCheck={false}
                placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX"
                className="rf-input rf-mono"
                value={accessCode}
                onChange={(e) => setAccessCode(e.target.value)}
                required
              />
            </div>
            <div className="rf-row">
              <button
                type="submit"
                className="rf-btn rf-btn--primary"
                disabled={isSigningIn || !isConfigured}
              >
                {isSigningIn ? "Verifying Access Code..." : "Unlock Command Center"}
              </button>
              <a className="rf-btn" href="/judge">
                Explore as Judge — Read Only
              </a>
              {extraUnauthActions}
            </div>
          </form>
        ) : needsNewPassword ? (
          <form onSubmit={(e) => void handleCompleteNewPassword(e)}>
            <div className="rf-form-group">
              <label htmlFor="rf-cog-new-pass">Set Permanent Password</label>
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
                <label htmlFor="rf-cog-user">Cognito Username / Email</label>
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
                disabled={isSigningIn || !isConfigured}
              >
                {isSigningIn ? "Signing In via Cognito SRP..." : "Sign In with Cognito SRP"}
              </button>
              {extraUnauthActions}
            </div>
          </form>
        )
      ) : (
        <div className="rf-row" style={{ justifyContent: "space-between" }}>
          <div className="rf-muted" style={{ fontSize: "0.84rem" }}>
            Auth: <code>{session.authFlow}</code> · Groups:{" "}
            <code>{session.groups.join(", ") || "none"}</code>
          </div>
          <div className="rf-row">
            {extraAuthActions}
            <button type="button" className="rf-btn" onClick={handleSignOut}>
              Sign Out
            </button>
          </div>
        </div>
      )}

      {session && !isAuthorizedOperator && (
        <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockStart: "0.75rem" }}>
          <strong>403 Forbidden (Fail-Closed):</strong> This account is authenticated but does not
          satisfy the designated operator identity, Cognito <code>operator</code> group, and{" "}
          <code>OperatorCommandClient</code> custom-auth requirement. Scenario submission,
          Operations, AI, and Simulation actions remain disabled.
        </div>
      )}
    </section>
  );
}
