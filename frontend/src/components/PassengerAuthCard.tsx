import { useState, type FormEvent } from "react";
import type { CognitoPassengerAuthClient, PassengerSession } from "../api/cognitoAuth";
import { StatusBadge } from "./StatusBadge";

export interface PassengerAuthCardProps {
  authClient: CognitoPassengerAuthClient;
  session: PassengerSession | null;
  onSessionChange: (next: PassengerSession | null) => void;
}

type PassengerAuthTab = "signin" | "register" | "verify" | "forgot";

export function PassengerAuthCard({
  authClient,
  session,
  onSessionChange,
}: PassengerAuthCardProps) {
  const [tab, setTab] = useState<PassengerAuthTab>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [verifyCode, setVerifyCode] = useState("");
  const [resetRequested, setResetRequested] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const summary = authClient.getConfigSummary();

  async function handleSignIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setIsBusy(true);
    try {
      const next = await authClient.signIn(email, password);
      setPassword("");
      onSessionChange(next);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Passenger sign-in failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleRegister(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setIsBusy(true);
    try {
      const out = await authClient.signUp(email, password);
      if (out.isComplete) {
        setInfoMsg("Registration complete. Sign in with your email and password.");
        setTab("signin");
      } else {
        setInfoMsg(
          "Verification code sent to your email. Enter it below to confirm your passenger account."
        );
        setTab("verify");
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Passenger registration failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleVerify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setIsBusy(true);
    try {
      await authClient.confirmSignUp(email, verifyCode);
      setVerifyCode("");
      setInfoMsg("Email verified. Your passenger account is ready — sign in below.");
      setTab("signin");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Verification code check failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleRequestReset(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setIsBusy(true);
    try {
      await authClient.forgotPassword(email);
      setResetRequested(true);
      setInfoMsg("Recovery code dispatched to your registered email. Enter code and new password below.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Password recovery request failed.");
    } finally {
      setIsBusy(false);
    }
  }

  async function handleConfirmReset(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setIsBusy(true);
    try {
      await authClient.confirmForgotPassword(email, verifyCode, password);
      setResetRequested(false);
      setVerifyCode("");
      setPassword("");
      setInfoMsg("Password updated cleanly. Sign in with your new password.");
      setTab("signin");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Password reset confirmation failed.");
    } finally {
      setIsBusy(false);
    }
  }

  function handleSignOut() {
    authClient.signOut();
    setResetRequested(false);
    setPassword("");
    setVerifyCode("");
    setErrorMsg(null);
    setInfoMsg(null);
    onSessionChange(null);
  }

  return (
    <section className="rf-card" aria-label="Passenger Portal Account">
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
        <div>
          <h3 className="rf-card-subtitle" style={{ margin: 0 }}>
            Passenger Account ({summary.region})
          </h3>
          <p className="rf-muted" style={{ margin: "0.15rem 0 0", fontSize: "0.8rem" }}>
            Self-registration automatically isolates your saved journeys under the{" "}
            <code>passenger</code> role. No operator access is granted.
          </p>
        </div>
        <StatusBadge
          tone={session ? (session.hasPassengerRole ? "safe" : "warning") : "neutral"}
          label={
            session
              ? session.hasPassengerRole
                ? "SIGNED IN (PASSENGER)"
                : "PASSENGER GROUP PENDING"
              : "GUEST VIEW"
          }
        />
      </div>

      {!summary.configured && (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.65rem" }}>
          Configure <code>VITE_RAILFROST_PAX_USER_POOL_ID</code> and{" "}
          <code>VITE_RAILFROST_PAX_CLIENT_ID</code> for Passenger Cognito self-signup and login.
        </div>
      )}

      {errorMsg && (
        <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockEnd: "0.65rem" }}>
          {errorMsg}
        </div>
      )}
      {infoMsg && (
        <div className="rf-alert rf-alert--safe" role="status" style={{ marginBlockEnd: "0.65rem" }}>
          {infoMsg}
        </div>
      )}

      {session ? (
        <div className="rf-row" style={{ justifyContent: "space-between" }}>
          <span className="rf-muted" style={{ fontSize: "0.86rem" }}>
            Signed in as <strong>{session.email || "Passenger Account"}</strong>
          </span>
          <button type="button" className="rf-btn" onClick={handleSignOut}>
            Sign Out Passenger
          </button>
        </div>
      ) : (
        <>
          <div className="rf-row" style={{ marginBlockEnd: "0.65rem" }}>
            <button
              type="button"
              className={`rf-btn ${tab === "signin" ? "rf-btn--active" : ""}`}
              onClick={() => setTab("signin")}
            >
              Passenger Sign In
            </button>
            <button
              type="button"
              className={`rf-btn ${tab === "register" ? "rf-btn--active" : ""}`}
              onClick={() => setTab("register")}
            >
              Create Passenger Account
            </button>
            <button
              type="button"
              className={`rf-btn ${tab === "verify" ? "rf-btn--active" : ""}`}
              onClick={() => setTab("verify")}
            >
              Verify Email
            </button>
            <button
              type="button"
              className={`rf-btn ${tab === "forgot" ? "rf-btn--active" : ""}`}
              onClick={() => setTab("forgot")}
            >
              Forgot Password
            </button>
          </div>

          {tab === "signin" && (
            <form onSubmit={(e) => void handleSignIn(e)} className="rf-stack" style={{ gap: "0.6rem" }}>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-signin-email">Passenger Email</label>
                <input
                  id="rf-pax-signin-email"
                  type="email"
                  autoComplete="email"
                  className="rf-input"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </div>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-signin-pass">Passenger Password</label>
                <input
                  id="rf-pax-signin-pass"
                  type="password"
                  autoComplete="current-password"
                  className="rf-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>
              <button
                type="submit"
                className="rf-btn rf-btn--primary"
                disabled={isBusy || !summary.configured}
              >
                {isBusy ? "Signing In..." : "Sign In to Passenger Portal"}
              </button>
            </form>
          )}

          {tab === "register" && (
            <form onSubmit={(e) => void handleRegister(e)} className="rf-stack" style={{ gap: "0.6rem" }}>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-reg-email">Registration Email</label>
                <input
                  id="rf-pax-reg-email"
                  type="email"
                  autoComplete="email"
                  className="rf-input"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </div>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-reg-pass">Password (min 10 chars, upper/lower/digit/symbol)</label>
                <input
                  id="rf-pax-reg-pass"
                  type="password"
                  autoComplete="new-password"
                  minLength={10}
                  className="rf-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>
              <button
                type="submit"
                className="rf-btn rf-btn--primary"
                disabled={isBusy || !summary.configured}
              >
                {isBusy ? "Registering..." : "Create Account & Send Verification"}
              </button>
            </form>
          )}

          {tab === "verify" && (
            <form onSubmit={(e) => void handleVerify(e)} className="rf-stack" style={{ gap: "0.6rem" }}>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-ver-email">Registered Email</label>
                <input
                  id="rf-pax-ver-email"
                  type="email"
                  className="rf-input"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </div>
              <div className="rf-form-group">
                <label htmlFor="rf-pax-ver-code">Email Verification Code</label>
                <input
                  id="rf-pax-ver-code"
                  type="text"
                  autoComplete="one-time-code"
                  className="rf-input rf-mono"
                  value={verifyCode}
                  onChange={(e) => setVerifyCode(e.target.value)}
                  required
                />
              </div>
              <div className="rf-row">
                <button
                  type="submit"
                  className="rf-btn rf-btn--primary"
                  disabled={isBusy || !summary.configured}
                >
                  {isBusy ? "Confirming..." : "Confirm Email Code"}
                </button>
                <button
                  type="button"
                  className="rf-btn"
                  disabled={isBusy || !email.trim() || !summary.configured}
                  onClick={() => void authClient.resendCode(email)}
                >
                  Resend Code
                </button>
              </div>
            </form>
          )}

          {tab === "forgot" && (
            <form
              onSubmit={(e) => void (resetRequested ? handleConfirmReset(e) : handleRequestReset(e))}
              className="rf-stack"
              style={{ gap: "0.6rem" }}
            >
              <div className="rf-form-group">
                <label htmlFor="rf-pax-forgot-email">Recovery Email</label>
                <input
                  id="rf-pax-forgot-email"
                  type="email"
                  className="rf-input"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </div>
              {resetRequested && (
                <>
                  <div className="rf-form-group">
                    <label htmlFor="rf-pax-forgot-code">Recovery Verification Code</label>
                    <input
                      id="rf-pax-forgot-code"
                      type="text"
                      className="rf-input rf-mono"
                      value={verifyCode}
                      onChange={(e) => setVerifyCode(e.target.value)}
                      required
                    />
                  </div>
                  <div className="rf-form-group">
                    <label htmlFor="rf-pax-forgot-pass">New Password (min 10 chars)</label>
                    <input
                      id="rf-pax-forgot-pass"
                      type="password"
                      minLength={10}
                      className="rf-input"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      required
                    />
                  </div>
                </>
              )}
              <button
                type="submit"
                className="rf-btn rf-btn--primary"
                disabled={isBusy || !summary.configured}
              >
                {isBusy
                  ? "Submitting..."
                  : resetRequested
                    ? "Confirm New Password"
                    : "Send Password Recovery Code"}
              </button>
            </form>
          )}
        </>
      )}
    </section>
  );
}
