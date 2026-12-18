import { describe, expect, it, vi } from "vitest";
import { RailfrostApiClient, RailfrostApiError } from "../src/api/client";
import { SCENARIO_LAB_PRESETS } from "../src/state/scenarioState";

describe("RailfrostApiClient", () => {
  it("fails closed when API base URL is unconfigured", async () => {
    const client = new RailfrostApiClient({ baseUrl: "" });
    expect(client.isConfigured()).toBe(false);
    await expect(client.getScenario("scn_001")).rejects.toMatchObject({
      errorCode: "API_BASE_URL_UNCONFIGURED",
    });
  });

  it("rejects unauthenticated createScenario without calling fetch", async () => {
    const mockFetch = vi.fn<typeof fetch>();
    const client = new RailfrostApiClient({
      baseUrl: "https://api.example.execute-api.ap-south-1.amazonaws.com/",
      fetchImpl: mockFetch,
    });
    const preset = SCENARIO_LAB_PRESETS[0]!;

    await expect(client.createScenario(preset.payload)).rejects.toMatchObject({
      statusCode: 401,
      errorCode: "AUTHENTICATION_REQUIRED",
    });
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("submits authenticated POST /v1/scenarios with Bearer JWT and Idempotency-Key while keeping GET routes public", async () => {
    const calls: Array<{ url: string; headers: Record<string, string>; body?: string }> = [];
    const mockFetch: typeof fetch = async (input, init) => {
      calls.push({
        url: String(input),
        headers: (init?.headers ?? {}) as Record<string, string>,
        body: init?.body as string | undefined,
      });
      if (String(input).endsWith("/v1/scenarios")) {
        return new Response(
          JSON.stringify({
            scenario_id: "scn_api_001",
            state: "ACCEPTED",
            event_id: "evt_api_001",
            pipeline_telemetry: [],
            data_mode: "SIMULATED",
            dataset_version: "demo-corridor-v1",
            engine_bundle_version: "2.0.0",
            generated_at: "2026-12-17T03:05:00Z",
            input_hash: "a".repeat(64),
            freshness_status: "FRESH",
            limitations: ["Demo"],
          }),
          { status: 202, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ scenario_id: "scn_api_001", state: "COMPLETE" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    };

    const client = new RailfrostApiClient({
      baseUrl: "https://api.example.execute-api.ap-south-1.amazonaws.com/",
      fetchImpl: mockFetch,
    });
    const preset = SCENARIO_LAB_PRESETS[0]!;
    const res = await client.createScenario(preset.payload, {
      idToken: "cognito-id-token-123",
      idempotencyKey: "req_key_123",
    });

    expect(res.scenario_id).toBe("scn_api_001");
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe(
      "https://api.example.execute-api.ap-south-1.amazonaws.com/v1/scenarios"
    );
    expect(calls[0]!.headers.Authorization).toBe("Bearer cognito-id-token-123");
    expect(calls[0]!.headers["Idempotency-Key"]).toBe("req_key_123");

    await client.getScenario("scn_api_001");
    await client.getCorridor("DEMO-FOG-CORRIDOR-1");
    await client.getStationZones("DEMO-STN-03");
    expect(calls[1]!.headers.Authorization).toBeUndefined();
    expect(calls[2]!.headers.Authorization).toBeUndefined();
    expect(calls[3]!.headers.Authorization).toBeUndefined();

    await expect(
      client.createScenario(
        {
          ...preset.payload,
          disruption: { ...preset.payload.disruption, seed_delay_minutes: -5 },
        },
        { idToken: "cognito-id-token-123" }
      )
    ).rejects.toMatchObject({ errorCode: "CLIENT_VALIDATION_ERROR" });
  });

  it("retries transient 503 GET errors and surfaces structured HTTP error responses", async () => {
    let attempts = 0;
    const mockFetch: typeof fetch = async () => {
      attempts += 1;
      if (attempts === 1) {
        return new Response(
          JSON.stringify({ error: { code: "DYNAMODB_TRANSPORT_ERROR", message: "Retry" } }),
          { status: 503 }
        );
      }
      return new Response(JSON.stringify({ corridor_id: "DEMO-FOG-CORRIDOR-1" }), {
        status: 200,
      });
    };

    const client = new RailfrostApiClient({
      baseUrl: "https://example.invalid",
      fetchImpl: mockFetch,
      retryDelayMs: 1,
      maxGetRetries: 2,
    });
    const data = await client.getCorridor("DEMO-FOG-CORRIDOR-1");
    expect(attempts).toBe(2);
    expect(data.corridor_id).toBe("DEMO-FOG-CORRIDOR-1");

    const clientErr = new RailfrostApiClient({
      baseUrl: "https://example.invalid",
      fetchImpl: async () =>
        new Response(
          JSON.stringify({ error: { code: "SCENARIO_NOT_FOUND", message: "Missing scenario" } }),
          { status: 404 }
        ),
      retryDelayMs: 1,
    });
    await expect(clientErr.getScenario("scn_missing")).rejects.toBeInstanceOf(RailfrostApiError);
  });

  it("rejects operator requests when JWT token is missing and handles timeouts", async () => {
    const client = new RailfrostApiClient({
      baseUrl: "https://example.invalid",
      timeoutMs: 25,
      retryDelayMs: 1,
      maxGetRetries: 0,
      fetchImpl: vi.fn<typeof fetch>((_input, init) => {
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        });
      }),
    });

    await expect(client.getOperatorOverview("")).rejects.toMatchObject({
      statusCode: 401,
      errorCode: "MISSING_OPERATOR_TOKEN",
    });

    await expect(client.getScenario("scn_timeout")).rejects.toMatchObject({
      errorCode: "REQUEST_TIMEOUT",
    });
  });
});
