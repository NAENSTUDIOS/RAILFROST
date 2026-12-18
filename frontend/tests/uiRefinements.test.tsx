import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RailfrostApiClient } from "../src/api/client";
import { CognitoOperatorAuthClient, sessionFromIdToken } from "../src/api/cognitoAuth";
import type {
  EngineResult,
  PlatformflowResultPayload,
  ScenarioStatusResponse,
} from "../src/api/contracts";
import { App } from "../src/app/App";
import { PlatformflowPanel } from "../src/features/platformflow/PlatformflowPanel";
import { PassengerMobilePage } from "../src/pages/PassengerMobilePage";
import {
  formatDelaySummaryForPassenger,
  formatMinutesText,
  formatRatioPercent,
  formatSignedCount,
  formatUnknownSafe,
} from "../src/utils/formatting";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function makeFakeJwt(payload: Record<string, unknown>): string {
  const encode = (obj: Record<string, unknown>) =>
    btoa(JSON.stringify(obj)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${encode({ alg: "RS256", typ: "JWT" })}.${encode(payload)}.sig`;
}

function makeScenario(overrides: Partial<ScenarioStatusResponse> = {}): ScenarioStatusResponse {
  const prov = {
    data_mode: "ESTIMATED_SIMULATION" as const,
    dataset_version: "demo-corridor-v1",
    engine_bundle_version: "2.0.0",
    generated_at: "2026-12-17T03:05:05Z",
    input_hash: "f".repeat(64),
    freshness_status: "FRESH" as const,
    limitations: ["Synthetic demo fixture only."],
  };

  return {
    scenario_id: "scn_secret_123",
    state: "COMPLETE",
    event_id: "evt_secret_456",
    corridor_id: "DEMO-FOG-CORRIDOR-1",
    occurred_at: "2026-12-17T03:05:00Z",
    pipeline_telemetry: [
      { stage: "COMMAND_ACCEPTED", timestamp: "2026-12-17T03:05:00Z", status: "SUCCEEDED" },
      {
        stage: "EVENTBRIDGE_PUBLISH_ACCEPTED",
        timestamp: "2026-12-17T03:05:01Z",
        status: "SUCCEEDED",
        eventbridge_event_id: "eb-trace-999",
      },
      {
        stage: "SQS_MESSAGE_RECEIVED",
        timestamp: "2026-12-17T03:05:02Z",
        status: "SUCCEEDED",
        message_id: "sqs-secret-777",
        receive_count: 1,
      },
    ],
    failure_reason_code: "INTERNAL_TRACE_SHOULD_STAY_HIDDEN",
    bundle: {
      summary: {
        ...prov,
        scenario_id: "scn_secret_123",
        event_id: "evt_secret_456",
        state: "COMPLETE",
        alert_gate_decision: "PASSENGER_INFO",
        notification_eligible: true,
        dispatch_status: "NOT_DISPATCHED_POLICY_ONLY",
        fogbridge_risk_band: "SAFE",
        journeyguard_route_status: "ROUTE_FOUND",
        duration_ms: 9,
        provenance: prov,
      },
      engines: {
        fogcast: {
          ...prov,
          engine_name: "FOGCAST",
          status: "OK",
          source_id: "demo-corridor-v1-services",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          engine_version: "2.0.0",
          rule_id: "FOGCAST_CORRIDOR_PROPAGATION_V2",
          explanation: "FOGCAST trace",
          warnings: [],
          result: {
            affected_stations: ["DEMO-STN-01", "DEMO-STN-03"],
            leg_estimates: [
              {
                service_id: "DEMO-SVC-101",
                leg_index: 1,
                from_station_id: "DEMO-STN-01",
                to_station_id: "DEMO-STN-03",
                scheduled_departure_utc: "2026-12-17T06:00:00Z",
                scheduled_arrival_utc: "2026-12-17T07:05:00Z",
                predicted_departure_utc: "2026-12-17T06:10:00Z",
                predicted_arrival_utc: "2026-12-17T07:15:00Z",
                departure_delay_minutes: 10,
                estimated_delay_minutes: 10,
                scheduled_dwell_minutes: 5,
                minimum_turnaround_minutes: 10,
                status: "PROPAGATED",
              },
            ],
          },
        },
        fogbridge: {
          ...prov,
          engine_name: "FOGBRIDGE",
          status: "OK",
          source_id: "demo-corridor-v1-transfer",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          engine_version: "2.0.0",
          rule_id: "FOGBRIDGE_TRANSFER_RISK_V2",
          explanation: "FOGBRIDGE trace",
          warnings: [],
          result: {
            from_service_id: "DEMO-SVC-101",
            to_service_id: "DEMO-SVC-201",
            transfer_station_id: "DEMO-STN-03",
            predicted_arrival_utc: "2026-12-17T07:15:00Z",
            connecting_departure_utc: "2026-12-17T07:50:00Z",
            remaining_transfer_minutes: 35,
            minimum_transfer_minutes: 15,
            buffer_after_minimum: 20,
            risk_band: "SAFE",
            arithmetic_trace: "35m - 15m = 20m SAFE",
            threshold_disclaimer: "Prototype thresholds only.",
          },
        },
        platformflow: {
          ...prov,
          engine_name: "PLATFORMFLOW",
          status: "OK",
          source_id: "demo-corridor-v1-baselines",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          engine_version: "2.0.0",
          rule_id: "PLATFORMFLOW_ZONE_PRESSURE_V2",
          explanation: "PLATFORMFLOW trace",
          warnings: [],
          result: {
            window_minutes: 15,
            zone_estimates: [],
          },
        },
        journeyguard: {
          ...prov,
          engine_name: "JOURNEYGUARD",
          status: "OK",
          source_id: "demo-corridor-v1-graphs",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          engine_version: "2.0.0",
          rule_id: "JOURNEYGUARD_ACCESSIBLE_ROUTING_V2",
          explanation: "JOURNEYGUARD trace",
          warnings: [],
          result: {
            station_id: "DEMO-STN-03",
            origin_node_id: "NODE-ENTRANCE-MAIN",
            destination_node_id: "NODE-PF-1",
            step_free_required: true,
            avoid_crowded_zones: true,
            route_status: "ROUTE_FOUND",
            reason_code: "VERIFIED_STEP_FREE_PATH",
            total_walk_minutes: 6,
            total_preference_cost: 6,
            steps: [
              {
                edge_id: "EDGE-RAMP-PF1",
                from_node: "NODE-ENTRANCE-MAIN",
                to_node: "NODE-PF-1",
                walk_minutes: 6,
                crowd_preference_penalty: 0,
                preference_cost: 6,
                step_free: true,
                availability_status: "AVAILABLE",
                target_zone_id: "ZONE-PF-1",
                target_pressure_band: "NORMAL",
                target_staffing_status: "AVAILABLE",
              },
            ],
            excluded_unknown_edges: [],
            excluded_inaccessible_edges: ["EDGE-STAIRS-PF1"],
            excluded_unavailable_edges: [],
            penalty_note: "Uncalibrated prototype weight.",
          },
        },
        alert_gate: {
          ...prov,
          engine_name: "ALERT_GATE",
          status: "PASSENGER_INFO",
          source_id: "railfrost-alert-gate",
          source_timestamp: "2026-12-17T03:05:05Z",
          schema_version: "2.0.0",
          engine_version: "2.0.0",
          rule_id: "ALERT_GATE_ELIGIBILITY_POLICY_V2",
          explanation: "Passenger info eligible.",
          warnings: [],
          result: {
            decision: "PASSENGER_INFO",
            notification_eligible: true,
            dispatch_status: "NOT_DISPATCHED_POLICY_ONLY",
            delivered: false,
            sns_transport_enabled: false,
            decision_table_version: "V2_6_PRIORITY_LOCKED",
            priority_evaluated: 6,
            reason_codes: ["ALL_CRITICAL_INPUTS_FRESH"],
            input_freshness_summary: { context_overall: "FRESH" },
            overall_freshness_status: "FRESH",
            priority_4_flags: { material_risk: false, incomplete_context: false, triggered: false },
            connection_notice: {
              included: true,
              risk_band: "SAFE",
              remaining_transfer_minutes: 35,
              buffer_after_minimum: 20,
              summary: "Safe margin.",
            },
            route_guidance: {
              included: true,
              route_status: "ROUTE_FOUND",
              step_free_required: true,
              steps: [
                {
                  edge_id: "EDGE-RAMP-PF1",
                  from_node: "NODE-ENTRANCE-MAIN",
                  to_node: "NODE-PF-1",
                  walk_minutes: 6,
                  crowd_preference_penalty: 0,
                  preference_cost: 6,
                  step_free: true,
                  availability_status: "AVAILABLE",
                  target_zone_id: "ZONE-PF-1",
                  target_pressure_band: "NORMAL",
                  target_staffing_status: "AVAILABLE",
                },
              ],
              excluded_unknown_edges: [],
              note: "Verified step-free ramp.",
            },
            crowd_advisory: {
              included: true,
              pressure_status: "NORMAL",
              summary: "Normal concourse crowding.",
            },
          },
        },
      },
    },
    ...prov,
    provenance: prov,
    ...overrides,
  };
}

describe("Safe UNKNOWN / NaN / null formatters & PLATFORMFLOW panel regression", () => {
  it("never outputs undefined, null, or NaN for omitted backend zone fields", () => {
    expect(formatUnknownSafe(undefined)).toBe("UNKNOWN");
    expect(formatUnknownSafe(null, "NOT AVAILABLE")).toBe("NOT AVAILABLE");
    expect(formatUnknownSafe(Number.NaN)).toBe("UNKNOWN");
    expect(formatMinutesText("UNKNOWN")).toBe("NOT AVAILABLE");
    expect(formatRatioPercent(null)).toBe("NOT AVAILABLE");
    expect(formatSignedCount(Number.NaN, "+")).toBe("UNKNOWN");
    expect(formatDelaySummaryForPassenger(undefined)).toBe("Delay estimate unavailable");

    // Mirrors exact dict emitted by backend _unknown_zone_entry (omits baseline/exits/group_size)
    const engine: EngineResult<PlatformflowResultPayload> = {
      engine_name: "PLATFORMFLOW",
      engine_version: "2.0.0",
      status: "UNKNOWN",
      data_mode: "ESTIMATED_SIMULATION",
      dataset_version: "demo-corridor-v1",
      engine_bundle_version: "2.0.0",
      generated_at: "2026-12-17T03:05:05Z",
      input_hash: "a".repeat(64),
      freshness_status: "UNKNOWN",
      limitations: ["Synthetic fixtures only."],
      source_id: "corridor:DEMO-FOG-CORRIDOR-1:zones",
      source_timestamp: null,
      schema_version: "2.0.0",
      rule_id: "PLATFORMFLOW_ZONE_PRESSURE_V2",
      explanation: "Annex lacks baseline and capacity.",
      warnings: ["DEMO-STN-03:ZONE-WAITING-ANNEX:UNKNOWN_CAPACITY"],
      result: {
        window_minutes: 15,
        zone_estimates: [
          {
            station_id: "DEMO-STN-03",
            zone_id: "ZONE-WAITING-ANNEX",
            window_start_utc: "2026-12-17T07:30:00Z",
            window_end_utc: "2026-12-17T07:45:00Z",
            arrivals_t: 1,
            departures_t: 0,
            estimated_occupancy: "UNKNOWN",
            configured_capacity: "UNKNOWN",
            pressure_ratio: null,
            pressure_band: "UNKNOWN",
            reason_code: "UNKNOWN_CAPACITY",
          } as unknown as PlatformflowResultPayload["zone_estimates"][number],
        ],
      },
    };

    const { container } = render(<PlatformflowPanel engine={engine} />);
    const rendered = container.textContent ?? "";
    expect(rendered).not.toMatch(/\bundefined\b/i);
    expect(rendered).not.toMatch(/\bnull\b/i);
    expect(rendered).not.toMatch(/\bNaN\b/);
    expect(screen.getAllByText("UNKNOWN").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("NOT AVAILABLE").length).toBeGreaterThanOrEqual(1);
  });
});

describe("Passenger Mobile privacy, safety & human-translation guarantees", () => {
  const FORBIDDEN_TECHNICAL_PATTERNS = [
    /\bscn_/i,
    /\bevt_/i,
    /\beb-trace/i,
    /\bsqs-secret/i,
    /EventBridge/i,
    /\bDynamoDB\b/i,
    /\bSQS\b/,
    /\bLambda\b/i,
    /NOT_DISPATCHED_POLICY_ONLY/,
    /\bSUPPRESS\b/,
    /\bSHA-256\b/i,
    /f{16,}/,
    /INTERNAL_TRACE_SHOULD_STAY_HIDDEN/,
    /ALL_CRITICAL_INPUTS_FRESH/,
    /\bFOGCAST\b/,
    /\bFOGBRIDGE\b/,
    /\bPLATFORMFLOW\b/,
    /\bJOURNEYGUARD\b/,
    /\bALERT_GATE\b/,
  ];

  it("hides stale/unverified arrival and route timings on STALE telemetry and leaks zero internal technical traces", () => {
    const stale = makeScenario({ freshness_status: "STALE" });
    stale.provenance.freshness_status = "STALE";
    stale.bundle!.engines.alert_gate.result.decision = "SUPPRESS";
    stale.bundle!.engines.alert_gate.result.overall_freshness_status = "STALE";
    stale.bundle!.engines.fogcast.freshness_status = "STALE";

    const { container } = render(<PassengerMobilePage scenario={stale} isPolling={false} />);
    const text = container.textContent ?? "";

    expect(text).toMatch(/Guidance Withheld/i);
    expect(text).toMatch(/Outdated timetable data/i);
    expect(text).toMatch(/Synthetic demonstration corridor/i);
    // Must not present stale arrival/delay figures as confirmed guidance
    expect(text).not.toMatch(/Delayed by approx\. 10 min/i);
    expect(text).not.toMatch(/Comfortable Connection Window/i);
    expect(text).not.toMatch(/Verified Route/i);

    for (const pattern of FORBIDDEN_TECHNICAL_PATTERNS) {
      expect(text).not.toMatch(pattern);
    }
  });

  it("shows human delay, connection buffer, and verified step-free instructions strictly when data is FRESH", () => {
    const fresh = makeScenario();
    const { container } = render(<PassengerMobilePage scenario={fresh} isPolling={false} />);
    const text = container.textContent ?? "";

    expect(text).toMatch(/Advisory Ready/i);
    expect(text).toMatch(/Comfortable Connection Window/i);
    expect(text).toMatch(/Delayed by approx\. 10 min/i);
    expect(text).toMatch(/Main Station Entrance/i);
    expect(text).toMatch(/Platform 1/i);
    expect(text).toMatch(/Synthetic demonstration corridor/i);

    for (const pattern of FORBIDDEN_TECHNICAL_PATTERNS) {
      expect(text).not.toMatch(pattern);
    }
  });
});

describe("Idempotency-Key lifecycle, 409 conflict recovery & single error surface", () => {
  it("generates unique keys per input, preserves key on retry, rotates on changed inputs, and never auto-submits after 409", async () => {
    const seenKeys: string[] = [];
    let forceConflictNext = false;

    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/v1/scenarios") && init?.method === "POST") {
        const headers = (init.headers ?? {}) as Record<string, string>;
        seenKeys.push(headers["Idempotency-Key"] ?? "");

        if (forceConflictNext) {
          forceConflictNext = false;
          return new Response(
            JSON.stringify({
              error: {
                code: "IDEMPOTENCY_KEY_CONFLICT",
                message: "Idempotency-Key was previously used with different scenario inputs.",
              },
            }),
            { status: 409, headers: { "Content-Type": "application/json" } }
          );
        }

        const acceptedScenario = makeScenario({ state: "ACCEPTED" });
        return new Response(
          JSON.stringify({
            scenario_id: acceptedScenario.scenario_id,
            state: "ACCEPTED",
            event_id: "evt_001",
            pipeline_telemetry: acceptedScenario.pipeline_telemetry,
            ...acceptedScenario.provenance,
            provenance: acceptedScenario.provenance,
          }),
          { status: 202 }
        );
      }
      if (url.includes("/v1/scenarios/scn_secret_123")) {
        return new Response(JSON.stringify(makeScenario()), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    };

    const token = makeFakeJwt({
      sub: "op-idem-1",
      "cognito:username": "railfrost-command-operator",
      aud: "operator-command-client",
      "cognito:groups": ["operator"],
    });
    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    const auth = {
      getConfigSummary: () => ({
        region: "ap-south-1",
        configured: true,
        codeAuthConfigured: true,
        designatedOperatorUsername: "railfrost-command-operator",
        commandClientId: "operator-command-client",
      }),
      isConfigured: () => true,
      isCodeAuthConfigured: () => true,
      signIn: vi.fn(),
      redeemAccessCode: vi.fn(async () => sessionFromIdToken(token, "ALLOW_CUSTOM_AUTH")),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    render(<App apiClient={api} authClient={auth} pollIntervalMs={10_000} />);

    fireEvent.click(screen.getByRole("button", { name: "Operations Command" }));
    fireEvent.change(screen.getByLabelText(/Command Center Access Code/i), {
      target: { value: "AAAA-BBBB-CCCC-DDDD-1111-2222-3333-4444" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Unlock Command Center/i }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Sign Out/i })).toBeInTheDocument());

    // 1. Initial submit gets unique opaque key K1
    const runBtn = screen.getByRole("button", { name: /Run Scenario via AWS Pipeline/i });
    fireEvent.click(runBtn);
    await waitFor(() => expect(seenKeys).toHaveLength(1));
    expect(seenKeys[0]).toMatch(/^idem_/);

    // 2. Retry identical inputs preserves exact key K1
    fireEvent.click(runBtn);
    await waitFor(() => expect(seenKeys).toHaveLength(2));
    expect(seenKeys[1]).toBe(seenKeys[0]);

    // 3. Changing scenario input assigns a DIFFERENT unique key K2 != K1
    fireEvent.change(screen.getByLabelText(/Seed Delay at DEMO-STN-01/i), { target: { value: "15" } });
    fireEvent.click(runBtn);
    await waitFor(() => expect(seenKeys).toHaveLength(3));
    expect(seenKeys[2]).not.toBe(seenKeys[0]);
    expect(seenKeys[2]).toMatch(/^idem_/);

    // 4. Simulate 409 conflict on manual key reuse -> friendly UI alert, NO duplicate alert, NO auto-resubmit
    fireEvent.change(screen.getByLabelText(/Optional Manual HTTP/i), {
      target: { value: seenKeys[0]! },
    });
    forceConflictNext = true;
    fireEvent.click(runBtn);

    await waitFor(() => {
      const alerts = screen.getAllByRole("alert");
      expect(alerts).toHaveLength(1);
      expect(alerts[0]).toHaveTextContent(/Submission Paused — Request Key Already Used/i);
    });
    expect(seenKeys).toHaveLength(4); // Strictly zero automatic retry after 409

    // Clicking Passenger Mobile renders ONLY 1 friendly non-technical alert (no duplicate top banner)
    fireEvent.click(screen.getByRole("button", { name: "Passenger Mobile" }));
    const mobileAlerts = screen.getAllByRole("alert");
    expect(mobileAlerts).toHaveLength(1);
    expect(mobileAlerts[0]).not.toHaveTextContent(/409/);
    expect(mobileAlerts[0]).not.toHaveTextContent(/IDEMPOTENCY_KEY_CONFLICT/);
  });
});
