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

  it("searches passenger services with a required date and optional filters", async () => {
    const mockFetch = vi.fn<typeof fetch>(async (input, init) => {
      expect(String(input)).toBe(
        "https://api.example.execute-api.ap-south-1.amazonaws.com/v1/passenger/services?service_date=2026-12-20&origin_stop_id=HYB&destination_stop_id=WL&limit=7"
      );
      expect(init?.method).toBe("GET");
      expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer passenger-id-token");

      return new Response(
        JSON.stringify({
          services: [{ trip_instance_id: "trip-20261220-01" }],
          data_mode: "STATIC_SCHEDULE",
          availability_status: "AVAILABLE",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }
      );
    });

    const client = new RailfrostApiClient({
      baseUrl: "https://api.example.execute-api.ap-south-1.amazonaws.com/",
      fetchImpl: mockFetch,
    });

    const result = await client.searchPassengerServices("passenger-id-token", {
      service_date: "2026-12-20",
      origin_stop_id: "HYB",
      destination_stop_id: "WL",
      limit: 7,
    });

    expect(result.data_mode).toBe("STATIC_SCHEDULE");
    expect(result.availability_status).toBe("AVAILABLE");
    expect(result.services).toHaveLength(1);
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it("rejects passenger service searches without authentication or service date", async () => {
    const mockFetch = vi.fn<typeof fetch>();
    const client = new RailfrostApiClient({
      baseUrl: "https://api.example.execute-api.ap-south-1.amazonaws.com/",
      fetchImpl: mockFetch,
    });

    await expect(
      client.searchPassengerServices("", { service_date: "2026-12-20" })
    ).rejects.toMatchObject({
      statusCode: 401,
      errorCode: "PASSENGER_AUTH_REQUIRED",
    });

    await expect(
      client.searchPassengerServices("passenger-id-token", { service_date: " " })
    ).rejects.toMatchObject({
      statusCode: 400,
      errorCode: "CLIENT_VALIDATION_ERROR",
    });

    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("selects a multi-leg passenger itinerary with authenticated identity", async () => {
    const payload = {
      legs: [
        {
          trip_instance_id: "trip-instance-001",
          service_date: "2026-12-20",
          board_stop_id: "station-A",
          board_stop_sequence: 1,
          alight_stop_id: "station-B",
          alight_stop_sequence: 2,
        },
        {
          trip_instance_id: "trip-instance-002",
          service_date: "2026-12-20",
          board_stop_id: "station-B",
          board_stop_sequence: 1,
          alight_stop_id: "station-C",
          alight_stop_sequence: 3,
        },
      ],
    };

    const mockFetch = vi.fn<typeof fetch>(async (input, init) => {
      expect(String(input)).toBe(
        "https://api.example.execute-api.ap-south-1.amazonaws.com/v1/passenger/itineraries"
      );
      expect(init?.method).toBe("POST");
      expect(new Headers(init?.headers).get("Authorization")).toBe(
        "Bearer passenger-id-token"
      );
      expect(JSON.parse(String(init?.body))).toEqual(payload);

      return new Response(
        JSON.stringify({
          journey: {
            journey_id: "journey-multileg-001",
            journey_schema_version: 2,
            status: "SELECTED",
            leg_count: 2,
            connection_count: 1,
            schedule_status: "SCHEDULED",
            realtime_status: "UNAVAILABLE",
            legs: [
              { ...payload.legs[0], leg_id: "leg-001", journey_id: "journey-multileg-001", leg_order: 1, service_id: "service-001", source_id: "SYNTHETIC_TEST_SCHEDULE", schedule_status: "SCHEDULED", realtime_status: "UNAVAILABLE" },
              { ...payload.legs[1], leg_id: "leg-002", journey_id: "journey-multileg-001", leg_order: 2, service_id: "service-002", source_id: "SYNTHETIC_TEST_SCHEDULE", schedule_status: "SCHEDULED", realtime_status: "UNAVAILABLE" },
            ],
            connections: [
              {
                connection_id: "connection-001",
                journey_id: "journey-multileg-001",
                connection_order: 1,
                from_leg_id: "leg-001",
                to_leg_id: "leg-002",
                minimum_transfer_minutes: 0,
                available_transfer_minutes: null,
                status: "UNKNOWN",
              },
            ],
          },
          data_mode: "SYNTHETIC",
          realtime_status: "UNAVAILABLE",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    });

    const client = new RailfrostApiClient({
      baseUrl: "https://api.example.execute-api.ap-south-1.amazonaws.com/",
      fetchImpl: mockFetch,
    });

    const result = await client.selectPassengerJourney(
      payload,
      "passenger-id-token"
    );

    expect(result.journey.legs).toHaveLength(2);
    expect(result.journey.connections).toHaveLength(1);
    expect(result.journey.connections?.[0]?.status).toBe("UNKNOWN");
    expect(result.realtime_status).toBe("UNAVAILABLE");
    expect(mockFetch).toHaveBeenCalledTimes(1);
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
