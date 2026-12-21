import {
  createCognitoAuth,
  inMemoryStorageAdapter,
  type CognitoAuth,
} from "amazon-cognito-identity-js";

export interface CognitoClientConfig {
  userPoolId: string;
  clientId: string;
  commandClientId?: string;
  designatedOperatorUsername?: string;
  region: string;
}

export interface OperatorSession {
  idToken: string;
  groups: string[];
  hasOperatorRole: boolean;
  expiresAtEpoch: number;
  authFlow: "ALLOW_USER_SRP_AUTH" | "ALLOW_CUSTOM_AUTH";
  username?: string;
  clientId?: string;
}

export interface CognitoOperatorSummary {
  region: string;
  configured: boolean;
  codeAuthConfigured: boolean;
  designatedOperatorUsername?: string;
  commandClientId?: string;
}

export interface PassengerSession {
  idToken: string;
  email: string;
  sub: string;
  groups: string[];
  hasPassengerRole: boolean;
  expiresAtEpoch: number;
  authFlow: "ALLOW_USER_SRP_AUTH";
}

export interface JudgeSession {
  idToken: string;
  email: string;
  sub: string;
  groups: string[];
  expiresAtEpoch: number;
  authFlow: "ALLOW_USER_SRP_AUTH";
}

export interface JudgeScenarioSummary {
  scenario_id: string;
  occurred_at: string;
  state: string;
  freshness_status: string;
  updated_at: string;
}

export interface JudgeScenarioListResponse {
  scenarios: JudgeScenarioSummary[];
  quota: {
    scenarios_today: number;
    scenarios_remaining_today: number;
    active_executions: number;
    max_concurrent_executions: number;
  };
}

export interface JudgeScenarioResponse {
  scenario_id: string;
  state: string;
  bundle?: {
    summary: Record<string, unknown>;
    engines: Record<string, unknown>;
  } | null;
  [key: string]: unknown;
}

export type SignInResult =
  | { kind: "AUTHENTICATED"; session: OperatorSession }
  | { kind: "NEW_PASSWORD_REQUIRED"; message: string };

export function readCognitoConfigFromEnv(): CognitoClientConfig {
  const clientId = (import.meta.env.VITE_RAILFROST_COGNITO_CLIENT_ID ?? "").trim();
  const cmdClient = (import.meta.env.VITE_RAILFROST_COGNITO_COMMAND_CLIENT_ID ?? "").trim();
  return {
    userPoolId: (import.meta.env.VITE_RAILFROST_COGNITO_USER_POOL_ID ?? "").trim(),
    clientId,
    commandClientId: cmdClient || clientId,
    designatedOperatorUsername:
      (import.meta.env.VITE_RAILFROST_DESIGNATED_OPERATOR_USERNAME ?? "railfrost-command-operator").trim() ||
      "railfrost-command-operator",
    region: (import.meta.env.VITE_RAILFROST_AWS_REGION ?? "ap-south-1").trim() || "ap-south-1",
  };
}

export function readPassengerCognitoConfigFromEnv(): CognitoClientConfig {
  return {
    userPoolId: (import.meta.env.VITE_RAILFROST_PAX_USER_POOL_ID ?? "").trim(),
    clientId: (import.meta.env.VITE_RAILFROST_PAX_CLIENT_ID ?? "").trim(),
    region: (import.meta.env.VITE_RAILFROST_AWS_REGION ?? "ap-south-1").trim() || "ap-south-1",
  };
}

export function readJudgeCognitoConfigFromEnv(): CognitoClientConfig {
  return {
    userPoolId: (
      import.meta.env.VITE_JUDGE_USER_POOL_ID ??
      import.meta.env.VITE_RAILFROST_JUDGE_COGNITO_USER_POOL_ID ??
      ""
    ).trim(),
    clientId: (
      import.meta.env.VITE_JUDGE_CLIENT_ID ??
      import.meta.env.VITE_RAILFROST_JUDGE_COGNITO_CLIENT_ID ??
      ""
    ).trim(),
    region: (import.meta.env.VITE_RAILFROST_AWS_REGION ?? "ap-south-1").trim() || "ap-south-1",
  };
}

export function isCognitoConfigured(config: CognitoClientConfig): boolean {
  return config.userPoolId.length > 0 && config.clientId.length > 0;
}

/**
 * Decode non-secret JWT group/expiration claims for UI gating only.
 * Authoritative JWT signature verification is always enforced server-side by
 * Amazon API Gateway HTTP API JwtAuthorizer and Command Lambda.
 */
export function parseJwtClaims(token: string): Record<string, unknown> | null {
  const parts = token.split(".");
  if (parts.length !== 3 || !parts[1]) {
    return null;
  }
  try {
    const normalized = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = normalized.padEnd(normalized.length + ((4 - (normalized.length % 4)) % 4), "=");
    const jsonText = atob(padded);
    const parsed = JSON.parse(jsonText);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function parseCognitoGroups(rawGroups: unknown): string[] {
  if (Array.isArray(rawGroups)) {
    return rawGroups.map((g) => String(g).trim()).filter(Boolean);
  }
  if (typeof rawGroups !== "string") {
    return [];
  }
  const trimmed = rawGroups.trim();
  if (!trimmed) {
    return [];
  }
  if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
    return trimmed
      .slice(1, -1)
      .split(/[\s,]+/)
      .map((s) => s.replace(/^['"]|['"]$/g, "").trim())
      .filter(Boolean);
  }
  return trimmed
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function sessionFromIdToken(
  idToken: string,
  authFlow: "ALLOW_USER_SRP_AUTH" | "ALLOW_CUSTOM_AUTH" = "ALLOW_USER_SRP_AUTH"
): OperatorSession {
  const claims = parseJwtClaims(idToken);
  if (!claims || typeof claims.sub !== "string" || !claims.sub.trim()) {
    throw new Error("Operator ID token is missing required subject claim.");
  }
  const groups = parseCognitoGroups(claims["cognito:groups"]);
  const exp = typeof claims.exp === "number" ? claims.exp : 0;
  const cogUsername =
    typeof claims["cognito:username"] === "string" ? claims["cognito:username"].trim() : "";
  const plainUsername = typeof claims.username === "string" ? claims.username.trim() : "";
  const username = cogUsername || plainUsername || undefined;
  const audClaim = claims.aud;
  const clientId =
    typeof audClaim === "string"
      ? audClaim.trim() || undefined
      : Array.isArray(audClaim) && typeof audClaim[0] === "string"
        ? audClaim[0].trim() || undefined
        : typeof claims.client_id === "string"
          ? claims.client_id.trim() || undefined
          : undefined;
  return {
    idToken,
    groups,
    hasOperatorRole: groups.includes("operator"),
    expiresAtEpoch: exp,
    authFlow,
    username,
    clientId,
  };
}

export function isAuthorizedOperatorSession(
  session: OperatorSession | null | undefined,
  expectedUsername = "railfrost-command-operator",
  expectedCommandClientId?: string
): boolean {
  if (!session || !session.idToken.trim()) {
    return false;
  }
  if (!session.hasOperatorRole) {
    return false;
  }
  if (session.authFlow !== "ALLOW_CUSTOM_AUTH") {
    return false;
  }
  const cleanUser = expectedUsername.trim() || "railfrost-command-operator";
  if (!session.username || session.username !== cleanUser) {
    return false;
  }
  const cleanClient = expectedCommandClientId?.trim();
  if (cleanClient && session.clientId !== cleanClient) {
    return false;
  }
  return true;
}

export function sessionFromPassengerIdToken(idToken: string, emailFallback = ""): PassengerSession {
  const claims = parseJwtClaims(idToken);
  if (!claims || typeof claims.sub !== "string" || !claims.sub.trim()) {
    throw new Error("Passenger ID token is missing required subject claim.");
  }
  const groups = parseCognitoGroups(claims["cognito:groups"]);
  const exp = typeof claims.exp === "number" ? claims.exp : 0;
  const claimEmail = typeof claims.email === "string" ? claims.email : emailFallback;
  return {
    idToken,
    email: claimEmail,
    sub: claims.sub.trim(),
    groups,
    hasPassengerRole: groups.includes("passenger"),
    expiresAtEpoch: exp,
    authFlow: "ALLOW_USER_SRP_AUTH",
  };
}

export function sessionFromJudgeIdToken(idToken: string, emailFallback = ""): JudgeSession {
  const claims = parseJwtClaims(idToken);
  if (!claims || typeof claims.sub !== "string" || !claims.sub.trim()) {
    throw new Error("Judge ID token is missing required subject claim.");
  }
  const groups = parseCognitoGroups(claims["cognito:groups"]);
  if (!groups.includes("judge")) {
    throw new Error("This Cognito identity is not assigned to the judge group.");
  }
  return {
    idToken,
    email: typeof claims.email === "string" ? claims.email : emailFallback,
    sub: claims.sub.trim(),
    groups,
    expiresAtEpoch: typeof claims.exp === "number" ? claims.exp : 0,
    authFlow: "ALLOW_USER_SRP_AUTH",
  };
}

/**
 * In-memory Cognito SRP client (v10 SDK with inMemoryStorageAdapter; zero localStorage tokens).
 */
export class CognitoOperatorAuthClient {
  private readonly config: CognitoClientConfig;
  private auth: CognitoAuth | null = null;
  private customAuth: CognitoAuth | null = null;
  private pendingNewPassword = false;

  constructor(config: CognitoClientConfig = readCognitoConfigFromEnv()) {
    this.config = config;
  }

  public isConfigured(): boolean {
    return isCognitoConfigured(this.config);
  }

  public isCodeAuthConfigured(): boolean {
    const cmdId = (this.config.commandClientId ?? this.config.clientId).trim();
    return this.config.userPoolId.trim().length > 0 && cmdId.length > 0;
  }

  public getConfigSummary(): CognitoOperatorSummary {
    return {
      region: this.config.region,
      configured: this.isConfigured(),
      codeAuthConfigured: this.isCodeAuthConfigured(),
      designatedOperatorUsername:
        (this.config.designatedOperatorUsername ?? "railfrost-command-operator").trim() ||
        "railfrost-command-operator",
      commandClientId: (this.config.commandClientId ?? "").trim() || undefined,
    };
  }

  private getOrCreateCustomAuth(): CognitoAuth {
    if (!this.customAuth) {
      this.customAuth = createCognitoAuth({
        userPoolId: this.config.userPoolId,
        clientId: (this.config.commandClientId ?? this.config.clientId).trim(),
        region: this.config.region,
        tokenStorage: inMemoryStorageAdapter,
      });
    }
    return this.customAuth;
  }

  public async redeemAccessCode(accessCode: string): Promise<OperatorSession> {
    if (!this.isCodeAuthConfigured()) {
      throw new Error(
        "Command Center CUSTOM_AUTH is not configured (set VITE_RAILFROST_COGNITO_USER_POOL_ID and VITE_RAILFROST_COGNITO_COMMAND_CLIENT_ID)."
      );
    }
    const cleanCode = accessCode.trim();
    if (!cleanCode) {
      throw new Error("A 128-bit Command Center Access Code is required.");
    }
    const designatedUser =
      (this.config.designatedOperatorUsername ?? "railfrost-command-operator").trim() ||
      "railfrost-command-operator";
    const auth = this.getOrCreateCustomAuth();

    const initOut = await auth.signIn({
      username: designatedUser,
      options: { authFlowType: "CUSTOM_WITHOUT_SRP" },
    });

    if (initOut.nextStep.signInStep === "CONFIRM_SIGN_IN_WITH_CUSTOM_CHALLENGE") {
      const challengeOut = await auth.confirmSignIn({ challengeResponse: cleanCode });
      if (!challengeOut.isSignedIn && challengeOut.nextStep.signInStep !== "DONE") {
        throw new Error(
          "Command Center Access Code was rejected, expired, or exceeded maximum attempts."
        );
      }
    } else if (!initOut.isSignedIn && initOut.nextStep.signInStep !== "DONE") {
      throw new Error(`Unexpected Command Center challenge step: ${initOut.nextStep.signInStep}`);
    }

    const cognitoSession = await auth.fetchAuthSession();
    const idToken = cognitoSession.tokens?.idToken?.toString();
    if (!idToken) {
      throw new Error("Cognito did not issue a Command Center ID token after code verification.");
    }
    return sessionFromIdToken(idToken, "ALLOW_CUSTOM_AUTH");
  }

  private getOrCreateAuth(): CognitoAuth {
    if (!this.auth) {
      this.auth = createCognitoAuth({
        userPoolId: this.config.userPoolId,
        clientId: this.config.clientId,
        region: this.config.region,
        tokenStorage: inMemoryStorageAdapter,
      });
    }
    return this.auth;
  }

  public async signIn(username: string, password: string): Promise<SignInResult> {
    if (!this.isConfigured()) {
      throw new Error(
        "Cognito authentication is not configured (VITE_RAILFROST_COGNITO_USER_POOL_ID / CLIENT_ID missing)."
      );
    }
    const cleanUser = username.trim();
    if (!cleanUser || !password) {
      throw new Error("Operator username and password are required.");
    }

    const auth = this.getOrCreateAuth();
    this.pendingNewPassword = false;

    const output = await auth.signIn({
      username: cleanUser,
      password,
      options: { authFlowType: "USER_SRP_AUTH" },
    });

    if (output.isSignedIn || output.nextStep.signInStep === "DONE") {
      const cognitoSession = await auth.fetchAuthSession();
      const idToken = cognitoSession.tokens?.idToken?.toString();
      if (!idToken) {
        throw new Error("Cognito did not return an ID token for operator authorization.");
      }
      return { kind: "AUTHENTICATED", session: sessionFromIdToken(idToken) };
    }

    if (output.nextStep.signInStep === "CONFIRM_SIGN_IN_WITH_NEW_PASSWORD_REQUIRED") {
      this.pendingNewPassword = true;
      return {
        kind: "NEW_PASSWORD_REQUIRED",
        message:
          "First sign-in for admin-created Cognito account requires setting a new password.",
      };
    }

    throw new Error(`Unsupported Cognito sign-in step: ${output.nextStep.signInStep}`);
  }

  public async completeNewPassword(newPassword: string): Promise<OperatorSession> {
    if (!this.pendingNewPassword || !this.auth) {
      throw new Error("No pending password update challenge is active.");
    }
    if (!newPassword.trim()) {
      throw new Error("New password must not be empty.");
    }
    const out = await this.auth.confirmSignIn({ challengeResponse: newPassword });
    if (!out.isSignedIn && out.nextStep.signInStep !== "DONE") {
      throw new Error(`Unexpected Cognito confirmation step: ${out.nextStep.signInStep}`);
    }
    this.pendingNewPassword = false;
    const cognitoSession = await this.auth.fetchAuthSession();
    const idToken = cognitoSession.tokens?.idToken?.toString();
    if (!idToken) {
      throw new Error("Cognito did not return an ID token after updating password.");
    }
    return sessionFromIdToken(idToken);
  }

  public async forgotPassword(email: string): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail) {
      throw new Error("Passenger email is required for password recovery.");
    }
    const auth = this.getOrCreateAuth();
    await auth.resetPassword({ username: cleanEmail });
  }

  public async confirmForgotPassword(
    email: string,
    confirmationCode: string,
    newPassword: string
  ): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const cleanEmail = email.trim().toLowerCase();
    const cleanCode = confirmationCode.trim();
    if (!cleanEmail || !cleanCode || !newPassword) {
      throw new Error("Email, verification code, and new password are required.");
    }
    const auth = this.getOrCreateAuth();
    await auth.confirmResetPassword({
      username: cleanEmail,
      confirmationCode: cleanCode,
      newPassword,
    });
  }

  public signOut(): void {
    this.pendingNewPassword = false;
    if (this.auth) {
      void this.auth.signOut().catch(() => undefined);
    }
    if (this.customAuth) {
      void this.customAuth.signOut().catch(() => undefined);
    }
  }
}

export class CognitoJudgeAuthClient {
    private readonly config: CognitoClientConfig;
    private readonly apiBaseUrl: string;
    private auth: CognitoAuth | null = null;

    constructor(
      config: CognitoClientConfig = readJudgeCognitoConfigFromEnv(),
      apiBaseUrl = (
        import.meta.env.VITE_JUDGE_API_URL ??
        import.meta.env.VITE_RAILFROST_JUDGE_API_BASE_URL ??
        ""
      ).trim()
    ) {
      this.config = config;
      this.apiBaseUrl = apiBaseUrl.replace(/\/+$/, "");
    }

    public isConfigured(): boolean {
      return this.config.userPoolId.trim().length > 0 && this.config.clientId.trim().length > 0;
    }

    public isApiConfigured(): boolean {
      return this.apiBaseUrl.length > 0;
    }

    private getOrCreateAuth(): CognitoAuth {
      if (!this.auth) {
        this.auth = createCognitoAuth({
          userPoolId: this.config.userPoolId,
          clientId: this.config.clientId,
          region: this.config.region,
          tokenStorage: inMemoryStorageAdapter,
        });
      }
      return this.auth;
    }

    public async signUp(email: string, password: string): Promise<void> {
      if (!this.isConfigured()) {
        throw new Error("Judge Cognito is not configured.");
      }
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail || !password) {
        throw new Error("Email address and password are required for judge registration.");
      }
      await this.getOrCreateAuth().signUp({
        username: cleanEmail,
        password,
        options: { userAttributes: { email: cleanEmail } },
      });
    }

    public async confirmSignUp(email: string, confirmationCode: string): Promise<void> {
      if (!this.isConfigured()) {
        throw new Error("Judge Cognito is not configured.");
      }
      const cleanEmail = email.trim().toLowerCase();
      const cleanCode = confirmationCode.trim();
      if (!cleanEmail || !cleanCode) {
        throw new Error("Email address and verification code are required.");
      }
      await this.getOrCreateAuth().confirmSignUp({
        username: cleanEmail,
        confirmationCode: cleanCode,
      });
    }

    public async resendCode(email: string): Promise<void> {
      if (!this.isConfigured()) {
        throw new Error("Judge Cognito is not configured.");
      }
      await this.getOrCreateAuth().resendSignUpCode({
        username: email.trim().toLowerCase(),
      });
    }

    public async signIn(email: string, password: string): Promise<JudgeSession> {
      if (!this.isConfigured()) {
        throw new Error("Judge Cognito is not configured.");
      }
      const cleanEmail = email.trim().toLowerCase();
      if (!cleanEmail || !password) {
        throw new Error("Judge email and password are required.");
      }
      const auth = this.getOrCreateAuth();
      const output = await auth.signIn({
        username: cleanEmail,
        password,
        options: { authFlowType: "USER_SRP_AUTH" },
      });
      if (!output.isSignedIn && output.nextStep.signInStep !== "DONE") {
        throw new Error(`Judge sign-in incomplete: ${output.nextStep.signInStep}`);
      }
      const session = await auth.fetchAuthSession();
      const idToken = session.tokens?.idToken?.toString();
      if (!idToken) {
        throw new Error("Cognito did not return a Judge ID token.");
      }
      return sessionFromJudgeIdToken(idToken, cleanEmail);
    }

    public signOut(): void {
      if (this.auth) {
        void this.auth.signOut().catch(() => undefined);
      }
    }

    public async listScenarios(session: JudgeSession): Promise<JudgeScenarioListResponse> {
      return this.request<JudgeScenarioListResponse>("/v1/judge/scenarios", session.idToken);
    }

    public async getScenario(
      scenarioId: string,
      session: JudgeSession
    ): Promise<JudgeScenarioResponse> {
      return this.request<JudgeScenarioResponse>(
        `/v1/judge/scenarios/${encodeURIComponent(scenarioId)}/results`,
        session.idToken
      );
    }

    public async createScenario(
      scenario: Record<string, unknown>,
      session: JudgeSession
    ): Promise<JudgeScenarioResponse> {
      if (!globalThis.crypto?.randomUUID) {
        throw new Error("This browser cannot create a secure scenario idempotency key.");
      }
      return this.request<JudgeScenarioResponse>(
        "/v1/judge/scenarios",
        session.idToken,
        {
          method: "POST",
          headers: { "Idempotency-Key": globalThis.crypto.randomUUID() },
          body: JSON.stringify(scenario),
        }
      );
    }

    private async request<T>(
      path: string,
      idToken: string,
      options: RequestInit = {}
    ): Promise<T> {
      if (!this.isApiConfigured()) {
        throw new Error("Judge API is not configured.");
      }
      const response = await fetch(`${this.apiBaseUrl}${path}`, {
        ...options,
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${idToken}`,
          ...options.headers,
        },
      });
      const payload = (await response.json()) as Record<string, unknown>;
      if (!response.ok) {
        const error = payload.error;
        const message =
          typeof error === "object" && error !== null && "message" in error
            ? String((error as { message: unknown }).message)
            : `Judge API request failed with HTTP ${response.status}.`;
        throw new Error(message);
      }
      return payload as T;
    }
  }

export class CognitoPassengerAuthClient {
  private readonly config: CognitoClientConfig;
  private auth: CognitoAuth | null = null;

  constructor(config: CognitoClientConfig = readPassengerCognitoConfigFromEnv()) {
    this.config = config;
  }

  public isConfigured(): boolean {
    return this.config.userPoolId.trim().length > 0 && this.config.clientId.trim().length > 0;
  }

  public getConfigSummary(): { region: string; configured: boolean } {
    return { region: this.config.region, configured: this.isConfigured() };
  }

  private getOrCreateAuth(): CognitoAuth {
    if (!this.auth) {
      this.auth = createCognitoAuth({
        userPoolId: this.config.userPoolId,
        clientId: this.config.clientId,
        region: this.config.region,
        tokenStorage: inMemoryStorageAdapter,
      });
    }
    return this.auth;
  }

  public async signUp(email: string, password: string): Promise<{ isComplete: boolean; destination?: string }> {
    if (!this.isConfigured()) {
      throw new Error(
        "Passenger Cognito Pool is not configured (set VITE_RAILFROST_PAX_USER_POOL_ID and VITE_RAILFROST_PAX_CLIENT_ID)."
      );
    }
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !password) {
      throw new Error("Email address and password are required for passenger registration.");
    }
    const auth = this.getOrCreateAuth();
    const out = await auth.signUp({
      username: cleanEmail,
      password,
      options: { userAttributes: { email: cleanEmail } },
    });
    return {
      isComplete: Boolean(out.isSignUpComplete),
      destination: out.nextStep?.signUpStep === "CONFIRM_SIGN_UP" ? cleanEmail : undefined,
    };
  }

  public async confirmSignUp(email: string, confirmationCode: string): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const cleanEmail = email.trim().toLowerCase();
    const cleanCode = confirmationCode.trim();
    if (!cleanEmail || !cleanCode) {
      throw new Error("Email address and verification code are required.");
    }
    const auth = this.getOrCreateAuth();
    await auth.confirmSignUp({
      username: cleanEmail,
      confirmationCode: cleanCode,
    });
  }

  public async resendCode(email: string): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const auth = this.getOrCreateAuth();
    await auth.resendSignUpCode({ username: email.trim().toLowerCase() });
  }

  public async signIn(email: string, password: string): Promise<PassengerSession> {
    if (!this.isConfigured()) {
      throw new Error(
        "Passenger Cognito Pool is not configured (set VITE_RAILFROST_PAX_USER_POOL_ID and VITE_RAILFROST_PAX_CLIENT_ID)."
      );
    }
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !password) {
      throw new Error("Passenger email and password are required.");
    }
    const auth = this.getOrCreateAuth();
    const out = await auth.signIn({
      username: cleanEmail,
      password,
      options: { authFlowType: "USER_SRP_AUTH" },
    });
    if (!out.isSignedIn && out.nextStep.signInStep !== "DONE") {
      throw new Error(`Sign-in incomplete: ${out.nextStep.signInStep}`);
    }
    const sess = await auth.fetchAuthSession();
    const idToken = sess.tokens?.idToken?.toString();
    if (!idToken) {
      throw new Error("Cognito did not return a Passenger ID token.");
    }
    return sessionFromPassengerIdToken(idToken, cleanEmail);
  }

  public async forgotPassword(email: string): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail) {
      throw new Error("Passenger email is required for password recovery.");
    }
    const auth = this.getOrCreateAuth();
    await auth.resetPassword({ username: cleanEmail });
  }

  public async confirmForgotPassword(
    email: string,
    confirmationCode: string,
    newPassword: string
  ): Promise<void> {
    if (!this.isConfigured()) {
      throw new Error("Passenger Cognito Pool is not configured.");
    }
    const cleanEmail = email.trim().toLowerCase();
    const cleanCode = confirmationCode.trim();
    if (!cleanEmail || !cleanCode || !newPassword) {
      throw new Error("Email, verification code, and new password are required.");
    }
    const auth = this.getOrCreateAuth();
    await auth.confirmResetPassword({
      username: cleanEmail,
      confirmationCode: cleanCode,
      newPassword,
    });
  }

  public signOut(): void {
    if (this.auth) {
      void this.auth.signOut().catch(() => undefined);
    }
  }
}
