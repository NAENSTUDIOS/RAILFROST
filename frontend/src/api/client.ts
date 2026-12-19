import type {
  CorridorResponse,
  CreateScenarioRequest,
  CreateScenarioResponse,
  OperatorAcknowledgeRequest,
  OperatorAcknowledgeResponse,
  OperatorOverviewResponse,
  PassengerItinerariesResponse,
  PassengerItineraryResponse,
  PassengerJourneysResponse,
  PassengerJourneySelectionPayload,
  PassengerJourneySelectionResponse,
  PauseResumeSimulationResponse,
  PublicErrorResponse,
  ScenarioStatusResponse,
  SimulationCatalogResponse,
  SimulationRunBundleResponse,
  StartSimulationRequest,
  StartSimulationResponse,
  StationZonesResponse,
  StopSimulationResponse,
} from "./contracts";

export class RailfrostApiError extends Error {
  public readonly statusCode: number;
  public readonly errorCode: string;
  public readonly isRetryable: boolean;

  constructor(
    message: string,
    options: { statusCode: number; errorCode: string; isRetryable?: boolean }
  ) {
    super(message);
    this.name = "RailfrostApiError";
    this.statusCode = options.statusCode;
    this.errorCode = options.errorCode;
    this.isRetryable = Boolean(options.isRetryable);
  }
}

export interface ApiClientConfig {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
  maxGetRetries?: number;
  retryDelayMs?: number;
}

const DEFAULT_TIMEOUT_MS = 12_000;
const RETRYABLE_HTTP_STATUS = new Set([429, 502, 503, 504]);

export function resolveApiBaseUrl(explicitBaseUrl?: string): string {
  const candidate =
    explicitBaseUrl !== undefined
      ? explicitBaseUrl
      : import.meta.env.VITE_RAILFROST_API_BASE_URL ?? "";
  return candidate.trim().replace(/\/+$/, "");
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export class RailfrostApiClient {
  private readonly baseUrl: string;
  private readonly fetchFn: typeof fetch;
  private readonly timeoutMs: number;
  private readonly maxGetRetries: number;
  private readonly retryDelayMs: number;

  constructor(config: ApiClientConfig = {}) {
    this.baseUrl = resolveApiBaseUrl(config.baseUrl);
    this.fetchFn = config.fetchImpl ?? ((input, init) => fetch(input, init));
    this.timeoutMs = config.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    this.maxGetRetries = config.maxGetRetries ?? 2;
    this.retryDelayMs = config.retryDelayMs ?? 350;
  }

  public isConfigured(): boolean {
    return this.baseUrl.length > 0;
  }

  public getConfiguredBaseUrl(): string {
    return this.baseUrl;
  }

  private assertConfigured(): string {
    if (!this.baseUrl) {
      throw new RailfrostApiError(
        "AWS API base URL (VITE_RAILFROST_API_BASE_URL) is not configured in this build.",
        { statusCode: 0, errorCode: "API_BASE_URL_UNCONFIGURED", isRetryable: false }
      );
    }
    return this.baseUrl;
  }

  private async requestJson<TResponse>(
    path: string,
    init: {
      method: "GET" | "POST";
      body?: unknown;
      idToken?: string;
      idempotencyKey?: string;
      allowRetries?: boolean;
    }
  ): Promise<TResponse> {
    const base = this.assertConfigured();
    const url = `${base}${path}`;
    const maxAttempts =
      init.method === "GET" && init.allowRetries !== false ? 1 + this.maxGetRetries : 1;

    let lastError: RailfrostApiError | null = null;

    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      const controller = new AbortController();
      const timeoutHandle = setTimeout(() => controller.abort(), this.timeoutMs);

      const headers: Record<string, string> = {
        Accept: "application/json",
      };
      if (init.body !== undefined) {
        headers["Content-Type"] = "application/json";
      }
      if (init.idToken) {
        headers.Authorization = `Bearer ${init.idToken}`;
      }
      if (init.idempotencyKey) {
        headers["Idempotency-Key"] = init.idempotencyKey;
      }

      try {
        const response = await this.fetchFn(url, {
          method: init.method,
          headers,
          body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
          signal: controller.signal,
        });

        clearTimeout(timeoutHandle);

        const rawText = await response.text();
        let parsed: unknown = null;
        if (rawText) {
          try {
            parsed = JSON.parse(rawText);
          } catch {
            throw new RailfrostApiError("Server returned non-JSON response payload.", {
              statusCode: response.status,
              errorCode: "INVALID_SERVER_JSON",
              isRetryable: false,
            });
          }
        }

        if (!response.ok) {
          const errPayload = parsed as Partial<PublicErrorResponse> | null;
          const code = errPayload?.error?.code ?? `HTTP_${response.status}`;
          const message =
            errPayload?.error?.message ?? `Request failed with HTTP ${response.status}.`;
          const isRetryable = RETRYABLE_HTTP_STATUS.has(response.status);
          const apiErr = new RailfrostApiError(message, {
            statusCode: response.status,
            errorCode: code,
            isRetryable,
          });
          if (isRetryable && attempt < maxAttempts) {
            lastError = apiErr;
            await delay(this.retryDelayMs * attempt);
            continue;
          }
          throw apiErr;
        }

        if (!parsed || typeof parsed !== "object") {
          throw new RailfrostApiError("Empty JSON response received from AWS API.", {
            statusCode: response.status,
            errorCode: "EMPTY_RESPONSE_BODY",
            isRetryable: false,
          });
        }
        return parsed as TResponse;
      } catch (err) {
        clearTimeout(timeoutHandle);
        if (err instanceof RailfrostApiError) {
          if (err.isRetryable && attempt < maxAttempts) {
            lastError = err;
            await delay(this.retryDelayMs * attempt);
            continue;
          }
          throw err;
        }
        const isAbort = err instanceof Error && err.name === "AbortError";
        const netErr = new RailfrostApiError(
          isAbort
            ? `AWS API request timed out after ${this.timeoutMs} ms.`
            : "Network error reaching AWS API endpoint.",
          {
            statusCode: 0,
            errorCode: isAbort ? "REQUEST_TIMEOUT" : "NETWORK_ERROR",
            isRetryable: true,
          }
        );
        lastError = netErr;
        if (attempt < maxAttempts) {
          await delay(this.retryDelayMs * attempt);
          continue;
        }
        throw netErr;
      }
    }

    throw (
      lastError ??
      new RailfrostApiError("Request exhausted retries.", {
        statusCode: 0,
        errorCode: "RETRY_EXHAUSTED",
      })
    );
  }

  public async createScenario(
    payload: CreateScenarioRequest,
    options: { idToken?: string; idempotencyKey?: string } = {}
  ): Promise<CreateScenarioResponse> {
    const cleanToken = options.idToken?.trim() ?? "";
    if (!cleanToken) {
      throw new RailfrostApiError(
        "Designated Command Center operator authentication (ALLOW_CUSTOM_AUTH) is required to submit scenarios (POST /v1/scenarios).",
        { statusCode: 401, errorCode: "AUTHENTICATION_REQUIRED" }
      );
    }
    if (!payload.corridor_id.trim()) {
      throw new RailfrostApiError("corridor_id is required.", {
        statusCode: 400,
        errorCode: "CLIENT_VALIDATION_ERROR",
      });
    }
    if (
      !Number.isFinite(payload.disruption.seed_delay_minutes) ||
      payload.disruption.seed_delay_minutes < 0
    ) {
      throw new RailfrostApiError("Seed delay minutes must be a finite number >= 0.", {
        statusCode: 400,
        errorCode: "CLIENT_VALIDATION_ERROR",
      });
    }
    return this.requestJson<CreateScenarioResponse>("/v1/scenarios", {
      method: "POST",
      body: payload,
      idToken: cleanToken,
      idempotencyKey: options.idempotencyKey,
      allowRetries: false,
    });
  }

  public async getScenario(scenarioId: string): Promise<ScenarioStatusResponse> {
    const cleanId = encodeURIComponent(scenarioId.trim());
    if (!cleanId) {
      throw new RailfrostApiError("scenarioId is required.", {
        statusCode: 400,
        errorCode: "CLIENT_VALIDATION_ERROR",
      });
    }
    return this.requestJson<ScenarioStatusResponse>(`/v1/scenarios/${cleanId}`, {
      method: "GET",
    });
  }

  public async getCorridor(
    corridorId: string,
    datasetVersion?: string
  ): Promise<CorridorResponse> {
    const cleanId = encodeURIComponent(corridorId.trim());
    const qs = datasetVersion
      ? `?dataset_version=${encodeURIComponent(datasetVersion)}`
      : "";
    return this.requestJson<CorridorResponse>(`/v1/corridors/${cleanId}${qs}`, {
      method: "GET",
    });
  }

  public async getStationZones(
    stationId: string,
    datasetVersion?: string
  ): Promise<StationZonesResponse> {
    const cleanId = encodeURIComponent(stationId.trim());
    const qs = datasetVersion
      ? `?dataset_version=${encodeURIComponent(datasetVersion)}`
      : "";
    return this.requestJson<StationZonesResponse>(
      `/v1/stations/${cleanId}/zones${qs}`,
      { method: "GET" }
    );
  }

  public async getOperatorOverview(
    idToken: string,
    limit = 25
  ): Promise<OperatorOverviewResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError(
        "Operator authentication is required before calling /v1/operator/overview.",
        { statusCode: 401, errorCode: "MISSING_OPERATOR_TOKEN" }
      );
    }
    return this.requestJson<OperatorOverviewResponse>(
      `/v1/operator/overview?limit=${Math.max(1, Math.min(100, limit))}`,
      { method: "GET", idToken }
    );
  }

  public async acknowledgeScenario(
    scenarioId: string,
    request: OperatorAcknowledgeRequest,
    idToken: string
  ): Promise<OperatorAcknowledgeResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError(
        "Operator authentication is required for operator recovery or replay actions.",
        { statusCode: 401, errorCode: "MISSING_OPERATOR_TOKEN" }
      );
    }
    const cleanId = encodeURIComponent(scenarioId.trim());
    return this.requestJson<OperatorAcknowledgeResponse>(
      `/v1/operator/scenarios/${cleanId}/acknowledge`,
      {
        method: "POST",
        body: request,
        idToken,
        allowRetries: false,
      }
    );
  }

  /* ---------- RAILFROST 3.0 Operator Simulation, AI & Isolated Passenger APIs ---------- */

  public async listSimulations(idToken: string): Promise<SimulationCatalogResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<SimulationCatalogResponse>("/v1/operator/simulations", {
      method: "GET",
      idToken,
    });
  }

  public async getSimulationRun(
    runId: string,
    idToken: string
  ): Promise<SimulationRunBundleResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<SimulationRunBundleResponse>(
      `/v1/operator/simulations/${encodeURIComponent(runId.trim())}`,
      { method: "GET", idToken }
    );
  }

  public async startSimulation(
    request: StartSimulationRequest,
    idToken: string
  ): Promise<StartSimulationResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<StartSimulationResponse>("/v1/operator/simulations", {
      method: "POST",
      body: request,
      idToken,
      allowRetries: false,
    });
  }

  public async stopSimulation(
    runId: string,
    idToken: string,
    options?: { note?: string; dlq_sk?: string }
  ): Promise<StopSimulationResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<StopSimulationResponse>(
      `/v1/operator/simulations/${encodeURIComponent(runId.trim())}/stop`,
      { method: "POST", body: options ?? {}, idToken, allowRetries: false }
    );
  }

  public async pauseSimulation(
    runId: string,
    idToken: string
  ): Promise<PauseResumeSimulationResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<PauseResumeSimulationResponse>(
      `/v1/operator/simulations/${encodeURIComponent(runId.trim())}/pause`,
      { method: "POST", body: {}, idToken, allowRetries: false }
    );
  }

  public async resumeSimulation(
    runId: string,
    idToken: string
  ): Promise<PauseResumeSimulationResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<PauseResumeSimulationResponse>(
      `/v1/operator/simulations/${encodeURIComponent(runId.trim())}/resume`,
      { method: "POST", body: {}, idToken, allowRetries: false }
    );
  }

  public async recoverSimulationDlq(
    runId: string,
    idToken: string,
    options: { note: string; dlq_sk?: string }
  ): Promise<PauseResumeSimulationResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<PauseResumeSimulationResponse>(
      `/v1/operator/simulations/${encodeURIComponent(runId.trim())}/resume`,
      {
        method: "POST",
        body: {
          action: "RECOVER_DLQ_CYCLE",
          note: options.note,
          dlq_sk: options.dlq_sk,
        },
        idToken,
        allowRetries: false,
      }
    );
  }

  public async listPassengerJourneys(idToken: string): Promise<PassengerJourneysResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Passenger Cognito authentication is required.", {
        statusCode: 401,
        errorCode: "PASSENGER_AUTH_REQUIRED",
      });
    }
    return this.requestJson<PassengerJourneysResponse>("/v1/passenger/journeys", {
      method: "GET",
      idToken,
    });
  }

  public async listPassengerItineraries(
    idToken: string
  ): Promise<PassengerItinerariesResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Passenger Cognito authentication is required.", {
        statusCode: 401,
        errorCode: "PASSENGER_AUTH_REQUIRED",
      });
    }
    return this.requestJson<PassengerItinerariesResponse>(
      "/v1/passenger/itineraries",
      { method: "GET", idToken }
    );
  }

  public async getPassengerItinerary(
    journeyId: string,
    idToken: string
  ): Promise<PassengerItineraryResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Passenger Cognito authentication is required.", {
        statusCode: 401,
        errorCode: "PASSENGER_AUTH_REQUIRED",
      });
    }

    if (!journeyId.trim()) {
      throw new RailfrostApiError("A journey ID is required.", {
        statusCode: 400,
        errorCode: "CLIENT_VALIDATION_ERROR",
      });
    }

    return this.requestJson<PassengerItineraryResponse>(
      `/v1/passenger/itineraries/${encodeURIComponent(journeyId)}`,
      { method: "GET", idToken }
    );
  }

  public async fetchPublicNetworkState(): Promise<Record<string, unknown>> {
    return this.requestJson<Record<string, unknown>>("/v1/network/state", {
      method: "GET",
    });
  }

  public async advanceOperatorNetwork(
    minutes: number,
    idToken: string
  ): Promise<Record<string, unknown>> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Command Center authentication is required.", {
        statusCode: 401,
        errorCode: "MISSING_OPERATOR_TOKEN",
      });
    }
    return this.requestJson<Record<string, unknown>>("/v1/operator/network/advance", {
      method: "POST",
      body: { minutes },
      idToken,
      allowRetries: false,
    });
  }

  public async searchPassengerServices(
    idToken: string,
    query: {
      service_date: string;
      origin_stop_id?: string;
      destination_stop_id?: string;
      limit?: number;
    }
  ): Promise<{
    services: Array<Record<string, unknown>>;
    data_mode: string;
    availability_status?: string;
    message?: string;
  }> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Passenger Cognito authentication is required.", {
        statusCode: 401,
        errorCode: "PASSENGER_AUTH_REQUIRED",
      });
    }
    if (!query.service_date || !query.service_date.trim()) {
      throw new RailfrostApiError("A service date is required to search passenger services.", {
        statusCode: 400,
        errorCode: "CLIENT_VALIDATION_ERROR",
      });
    }

    const params = new URLSearchParams();
    params.set("service_date", query.service_date);
    if (query.origin_stop_id !== undefined) {
      params.set("origin_stop_id", query.origin_stop_id);
    }
    if (query.destination_stop_id !== undefined) {
      params.set("destination_stop_id", query.destination_stop_id);
    }
    if (query.limit !== undefined) {
      params.set("limit", String(query.limit));
    }

    return this.requestJson<{
      services: Array<Record<string, unknown>>;
      data_mode: string;
      availability_status?: string;
      message?: string;
    }>(
      `/v1/passenger/services?${params.toString()}`,
      { method: "GET", idToken }
    );
  }

  public async selectPassengerJourney(
    payload: PassengerJourneySelectionPayload,
    idToken: string
  ): Promise<PassengerJourneySelectionResponse> {
    if (!idToken.trim()) {
      throw new RailfrostApiError("Passenger Cognito authentication is required.", {
        statusCode: 401,
        errorCode: "PASSENGER_AUTH_REQUIRED",
      });
    }

    return this.requestJson<PassengerJourneySelectionResponse>(
      "/v1/passenger/itineraries",
      { method: "POST", body: payload, idToken, allowRetries: false }
    );
  }
}
