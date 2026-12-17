import {
  createCognitoAuth,
  inMemoryStorageAdapter,
  type CognitoAuth,
} from "amazon-cognito-identity-js";

export interface CognitoClientConfig {
  userPoolId: string;
  clientId: string;
  region: string;
}

export interface OperatorSession {
  idToken: string;
  groups: string[];
  hasOperatorRole: boolean;
  expiresAtEpoch: number;
  authFlow: "ALLOW_USER_SRP_AUTH";
}

export type SignInResult =
  | { kind: "AUTHENTICATED"; session: OperatorSession }
  | { kind: "NEW_PASSWORD_REQUIRED"; message: string };

export function readCognitoConfigFromEnv(): CognitoClientConfig {
  return {
    userPoolId: (import.meta.env.VITE_RAILFROST_COGNITO_USER_POOL_ID ?? "").trim(),
    clientId: (import.meta.env.VITE_RAILFROST_COGNITO_CLIENT_ID ?? "").trim(),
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

export function sessionFromIdToken(idToken: string): OperatorSession {
  const claims = parseJwtClaims(idToken);
  if (!claims || typeof claims.sub !== "string" || !claims.sub.trim()) {
    throw new Error("Operator ID token is missing required subject claim.");
  }
  const groups = parseCognitoGroups(claims["cognito:groups"]);
  const exp = typeof claims.exp === "number" ? claims.exp : 0;
  return {
    idToken,
    groups,
    hasOperatorRole: groups.includes("operator"),
    expiresAtEpoch: exp,
    authFlow: "ALLOW_USER_SRP_AUTH",
  };
}

/**
 * In-memory Cognito SRP client (v10 SDK with inMemoryStorageAdapter; zero localStorage tokens).
 */
export class CognitoOperatorAuthClient {
  private readonly config: CognitoClientConfig;
  private auth: CognitoAuth | null = null;
  private pendingNewPassword = false;

  constructor(config: CognitoClientConfig = readCognitoConfigFromEnv()) {
    this.config = config;
  }

  public isConfigured(): boolean {
    return isCognitoConfigured(this.config);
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

  public signOut(): void {
    this.pendingNewPassword = false;
    if (this.auth) {
      void this.auth.signOut().catch(() => undefined);
    }
  }
}
