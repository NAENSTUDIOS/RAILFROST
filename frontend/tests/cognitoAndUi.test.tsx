import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RailfrostApiClient } from "../src/api/client";
import {
  CognitoOperatorAuthClient,
  parseCognitoGroups,
  sessionFromIdToken,
} from "../src/api/cognitoAuth";
import type { ScenarioStatusResponse } from "../src/api/contracts";
import { App } from "../src/app/App";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function makeFakeJwt(payload: Record<string, unknown>): string {
  const encode = (obj: Record<string, unknown>) =>
    btoa(JSON.stringify(obj)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${encode({ alg: "RS256", typ: "JWT" })}.${encode(payload)}.sig`;
}

function buildScenarioResponse(overrides: Partial<ScenarioStatusResponse> = {}): ScenarioStatusResponse {
  const provenance = {
    data_mode: "ESTIMATED_SIMULATION" as const,
    dataset_version: "demo-corridor-v1",
    engine_bundle_version: "2.0.0",
    generated_at: "2026-12-17T03:05:05Z",
    input_hash: "b".repeat(64),
    freshness_status: "UNKNOWN" as const,
    limitations: ["Synthetic demo data only."],
  };

  return {
    scenario_id: "scn_ui_001",
    state: "COMPLETE",
    event_id: "evt_ui_001",
    corridor_id: "DEMO-FOG-CORRIDOR-1",
    occurred_at: "2026-12-17T03:05:00Z",
    pipeline_telemetry: [
      { stage: "COMMAND_ACCEPTED", timestamp: "2026-12-17T03:05:00Z", status: "SUCCEEDED" },
      { stage: "EVENTBRIDGE_PUBLISH_ACCEPTED", timestamp: "2026-12-17T03:05:01Z", status: "SUCCEEDED", eventbridge_event_id: "eb-1" },
      { stage: "SQS_MESSAGE_RECEIVED", timestamp: "2026-12-17T03:05:02Z", status: "SUCCEEDED", receive_count: 1 },
      { stage: "WORKER_STARTED", timestamp: "2026-12-17T03:05:02Z", status: "SUCCEEDED" },
      { stage: "ENGINE_EXECUTION_COMPLETED", timestamp: "2026-12-17T03:05:04Z", status: "SUCCEEDED", duration_ms: 12 },
      { stage: "RESULTS_PERSISTED", timestamp: "2026-12-17T03:05:05Z", status: "SUCCEEDED" },
      { stage: "SCENARIO_COMPLETED", timestamp: "2026-12-17T03:05:05Z", status: "SUCCEEDED", alert_gate_decision: "REVIEW_REQUIRED" },
    ],
    bundle: {
      summary: {
        ...provenance,
        scenario_id: "scn_ui_001",
        event_id: "evt_ui_001",
        state: "COMPLETE",
        alert_gate_decision: "REVIEW_REQUIRED",
        notification_eligible: false,
        dispatch_status: "NOT_DISPATCHED_POLICY_ONLY",
        fogbridge_risk_band: "AT_RISK",
        journeyguard_route_status: "NO_KNOWN_STEP_FREE_ROUTE",
        duration_ms: 12,
        provenance,
      },
      engines: {
        fogcast: {
          ...provenance,
          engine_name: "FOGCAST",
          engine_version: "2.0.0",
          status: "OK",
          source_id: "demo-corridor-v1-services",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          rule_id: "FOGCAST_CORRIDOR_PROPAGATION_V2",
          explanation: "Seed 45m propagated across DEMO-SVC-101.",
          warnings: [],
          result: {
            affected_stations: ["DEMO-STN-01", "DEMO-STN-02", "DEMO-STN-03"],
            leg_estimates: [
              {
                service_id: "DEMO-SVC-101",
                leg_index: 1,
                from_station_id: "DEMO-STN-02",
                to_station_id: "DEMO-STN-03",
                scheduled_departure_utc: "2026-12-17T06:00:00Z",
                scheduled_arrival_utc: "2026-12-17T07:05:00Z",
                predicted_departure_utc: "2026-12-17T06:31:15Z",
                predicted_arrival_utc: "2026-12-17T07:36:15Z",
                departure_delay_minutes: 31.25,
                estimated_delay_minutes: 31.25,
                scheduled_dwell_minutes: 8,
                minimum_turnaround_minutes: 10,
                status: "PROPAGATED",
              },
            ],
          },
        },
        fogbridge: {
          ...provenance,
          engine_name: "FOGBRIDGE",
          engine_version: "2.0.0",
          status: "OK",
          source_id: "demo-corridor-v1-transfer",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          rule_id: "FOGBRIDGE_TRANSFER_RISK_V2",
          explanation: "Buffer -11.25m AT_RISK.",
          warnings: [],
          result: {
            from_service_id: "DEMO-SVC-101",
            to_service_id: "DEMO-SVC-201",
            transfer_station_id: "DEMO-STN-03",
            predicted_arrival_utc: "2026-12-17T07:36:15Z",
            connecting_departure_utc: "2026-12-17T07:40:00Z",
            remaining_transfer_minutes: 3.75,
            minimum_transfer_minutes: 15,
            buffer_after_minimum: -11.25,
            risk_band: "AT_RISK",
            arithmetic_trace: "3.75m - 15.0m = -11.25m -> AT_RISK",
            threshold_disclaimer: "Prototype thresholds only.",
          },
        },
        platformflow: {
          ...provenance,
          engine_name: "PLATFORMFLOW",
          engine_version: "2.0.0",
          status: "OK",
          source_id: "demo-corridor-v1-baselines",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          rule_id: "PLATFORMFLOW_ZONE_PRESSURE_V2",
          explanation: "Annex preserved as UNKNOWN.",
          warnings: ["UNKNOWN_ZONE_INPUTS"],
          result: {
            window_minutes: 15,
            zone_estimates: [
              {
                station_id: "DEMO-STN-03",
                zone_id: "ZONE-WAITING-ANNEX",
                window_start_utc: "2026-12-17T07:30:00Z",
                window_end_utc: "2026-12-17T07:45:00Z",
                occupancy_baseline: 20,
                average_group_size: 1.5,
                estimated_exits_per_window: 5,
                arrivals_t: 1,
                departures_t: 0,
                raw_occupancy: "UNKNOWN",
                estimated_occupancy: "UNKNOWN",
                configured_capacity: "UNKNOWN",
                pressure_ratio: null,
                pressure_band: "UNKNOWN",
                reason_code: "MISSING_OR_UNKNOWN_CAPACITY",
              },
            ],
          },
        },
        journeyguard: {
          ...provenance,
          engine_name: "JOURNEYGUARD",
          engine_version: "2.0.0",
          status: "UNKNOWN",
          source_id: "demo-corridor-v1-station-graphs",
          source_timestamp: "2026-12-17T03:00:00Z",
          schema_version: "2.0.0",
          rule_id: "JOURNEYGUARD_ACCESSIBLE_ROUTING_V2",
          explanation: "No verified step-free route to NODE-PF-2; lift UNKNOWN.",
          warnings: ["NO_KNOWN_STEP_FREE_ROUTE"],
          result: {
            station_id: "DEMO-STN-03",
            origin_node_id: "NODE-PF-1",
            destination_node_id: "NODE-PF-2",
            step_free_required: true,
            avoid_crowded_zones: true,
            route_status: "NO_KNOWN_STEP_FREE_ROUTE",
            reason_code: "DISCONNECTED_OR_FILTERED_GRAPH",
            total_walk_minutes: null,
            total_preference_cost: null,
            steps: [],
            excluded_unknown_edges: ["EDGE-LIFT-PF2"],
            excluded_inaccessible_edges: ["EDGE-STAIRS-PF2"],
            excluded_unavailable_edges: [],
            penalty_note: "Uncalibrated prototype crowd weights.",
          },
        },
        alert_gate: {
          ...provenance,
          engine_name: "ALERT_GATE",
          engine_version: "2.0.0",
          status: "REVIEW_REQUIRED",
          source_id: "railfrost-alert-gate",
          source_timestamp: "2026-12-17T03:05:05Z",
          schema_version: "2.0.0",
          rule_id: "ALERT_GATE_ELIGIBILITY_POLICY_V2",
          explanation: "Withheld unverified accessible route guidance; review required.",
          warnings: [],
          result: {
            decision: "REVIEW_REQUIRED",
            notification_eligible: false,
            dispatch_status: "NOT_DISPATCHED_POLICY_ONLY",
            delivered: false,
            sns_transport_enabled: false,
            decision_table_version: "V2_6_PRIORITY_LOCKED",
            priority_evaluated: 3,
            reason_codes: ["UNKNOWN_ACCESSIBILITY_ROUTE"],
            input_freshness_summary: { context_overall: "UNKNOWN" },
            overall_freshness_status: "UNKNOWN",
            priority_4_flags: { material_risk: true, incomplete_context: true, triggered: true },
            connection_notice: {
              included: false,
              risk_band: "AT_RISK",
              remaining_transfer_minutes: 3.75,
              buffer_after_minimum: -11.25,
              summary: "Withheld by Alert Gate policy.",
            },
            route_guidance: {
              included: false,
              route_status: "NO_KNOWN_STEP_FREE_ROUTE",
              step_free_required: true,
              steps: [],
              excluded_unknown_edges: ["EDGE-LIFT-PF2"],
              note: "No route instruction issued because step-free lift availability is UNKNOWN.",
            },
            crowd_advisory: {
              included: false,
              pressure_status: "UNKNOWN",
              summary: "Crowd advisory withheld when zone pressure is UNKNOWN.",
            },
          },
        },
      },
    },
    ...provenance,
    provenance,
    ...overrides,
  };
}

describe("Cognito JWT group parsing", () => {
  it("extracts operator role cleanly and rejects missing subject claim", () => {
    expect(parseCognitoGroups("[operator viewer]")).toEqual(["operator", "viewer"]);
    const opToken = makeFakeJwt({ sub: "op-1", "cognito:groups": ["operator"] });
    expect(sessionFromIdToken(opToken).hasOperatorRole).toBe(true);
    const viewerToken = makeFakeJwt({ sub: "v-1", "cognito:groups": "viewer" });
    expect(sessionFromIdToken(viewerToken).hasOperatorRole).toBe(false);
    expect(() => sessionFromIdToken("bad.jwt")).toThrow();
  });
});

describe("RAILFROST full UI workflows", () => {
  it("submits scenario, polls ACCEPTED -> COMPLETE, renders engines, UNKNOWNs, AT_RISK & provenance", async () => {
    let getCount = 0;
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/v1/scenarios") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            scenario_id: "scn_ui_001",
            state: "ACCEPTED",
            event_id: "evt_ui_001",
            eventbridge_event_id: "eb-1",
            pipeline_telemetry: [
              { stage: "COMMAND_ACCEPTED", timestamp: "2026-12-17T03:05:00Z", status: "SUCCEEDED" },
              { stage: "EVENTBRIDGE_PUBLISH_ACCEPTED", timestamp: "2026-12-17T03:05:01Z", status: "SUCCEEDED", eventbridge_event_id: "eb-1" },
            ],
            data_mode: "SIMULATED",
            dataset_version: "demo-corridor-v1",
            engine_bundle_version: "2.0.0",
            generated_at: "2026-12-17T03:05:00Z",
            input_hash: "b".repeat(64),
            freshness_status: "UNKNOWN",
            limitations: ["Synthetic demo data only."],
            provenance: {
              data_mode: "SIMULATED",
              dataset_version: "demo-corridor-v1",
              engine_bundle_version: "2.0.0",
              generated_at: "2026-12-17T03:05:00Z",
              input_hash: "b".repeat(64),
              freshness_status: "UNKNOWN",
              limitations: ["Synthetic demo data only."],
            },
          }),
          { status: 202 }
        );
      }
      if (url.includes("/v1/scenarios/scn_ui_001")) {
        getCount += 1;
        return new Response(JSON.stringify(buildScenarioResponse()), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    const auth = new CognitoOperatorAuthClient({ userPoolId: "", clientId: "", region: "ap-south-1" });

    render(<App apiClient={api} authClient={auth} pollIntervalMs={50} />);

    fireEvent.click(screen.getByRole("button", { name: /Run Scenario via AWS Pipeline/i }));

    await waitFor(() => {
      expect(screen.getAllByText(/NOT_DISPATCHED_POLICY_ONLY/i).length).toBeGreaterThanOrEqual(1);
    });
    expect(getCount).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/NO_KNOWN_STEP_FREE_ROUTE/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/AT_RISK/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/ZONE-WAITING-ANNEX/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/bbb{10,}/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("button", { name: "Passenger Mobile" })).toBeInTheDocument();
  });

  it("renders STALE suppression warning clearly in Passenger Mobile mode", async () => {
    const staleScenario = buildScenarioResponse({
      freshness_status: "STALE",
      provenance: {
        data_mode: "ESTIMATED_SIMULATION",
        dataset_version: "demo-corridor-v1",
        engine_bundle_version: "2.0.0",
        generated_at: "2026-12-17T03:05:05Z",
        input_hash: "c".repeat(64),
        freshness_status: "STALE",
        limitations: ["Stale timetable source."],
      },
    });
    staleScenario.bundle!.engines.alert_gate.result.decision = "SUPPRESS";
    staleScenario.bundle!.engines.alert_gate.result.overall_freshness_status = "STALE";

    const api = new RailfrostApiClient({
      baseUrl: "https://api.railfrost.invalid",
      fetchImpl: async (_input, init) => {
        if (init?.method === "POST") {
          return new Response(JSON.stringify({ ...staleScenario, state: "ACCEPTED" }), { status: 202 });
        }
        return new Response(JSON.stringify(staleScenario), { status: 200 });
      },
    });
    const auth = new CognitoOperatorAuthClient({ userPoolId: "", clientId: "", region: "ap-south-1" });

    render(<App apiClient={api} authClient={auth} pollIntervalMs={50} />);
    fireEvent.click(screen.getByRole("button", { name: /Run Scenario via AWS Pipeline/i }));
    await waitFor(() => expect(screen.getAllByText(/SUPPRESS/i).length).toBeGreaterThanOrEqual(1));

    fireEvent.click(screen.getByRole("button", { name: "Passenger Mobile" }));
    expect(screen.getByText(/Advisory Withheld \(SUPPRESS\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Stale Telemetry Warning/i)).toBeInTheDocument();
  });

  it("enforces fail-closed Cognito operator auth and supports DLQ view, duplicate replay, and failed recovery", async () => {
    const viewerJwt = makeFakeJwt({ sub: "v-1", "cognito:groups": ["viewer"] });
    const operatorJwt = makeFakeJwt({ sub: "op-1", "cognito:groups": ["operator"] });

    let currentRole = "viewer";
    const mockAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true }),
      isConfigured: () => true,
      signIn: vi.fn(async () => ({
        kind: "AUTHENTICATED" as const,
        session: sessionFromIdToken(currentRole === "operator" ? operatorJwt : viewerJwt),
      })),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    const ackRequests: Array<Record<string, unknown>> = [];
    const failedScenario = buildScenarioResponse({
      scenario_id: "scn_dlq_fail_01",
      state: "FAILED",
      dlq_archived: true,
      failure_reason_code: "SQS_DLQ_EXHAUSTED",
      bundle: null,
    });

    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.includes("/v1/operator/overview")) {
        return new Response(
          JSON.stringify({
            scenarios: [
              {
                scenario_id: "scn_dlq_fail_01",
                corridor_id: "DEMO-FOG-CORRIDOR-1",
                occurred_at: "2026-12-17T03:05:00Z",
                state: "FAILED",
                freshness_status: "FRESH",
                failure_reason_code: "SQS_DLQ_EXHAUSTED",
                retry_count: 3,
                dlq_archived: true,
                updated_at: "2026-12-17T03:08:00Z",
              },
            ],
            count: 1,
            failed_count: 1,
            retry_pending_count: 0,
            dlq_status: {
              configured: true,
              status: "AVAILABLE",
              approximate_messages: 0,
              archived_dlq_count: 1,
              exhausted_detected: true,
              dlq_exhausted_scenarios: [
                {
                  scenario_id: "scn_dlq_fail_01",
                  event_id: "evt_ui_001",
                  message_id: "dlq-msg-99",
                  receive_count: 3,
                  reason_code: "SQS_DLQ_EXHAUSTED",
                  archived_at: "2026-12-17T03:08:00Z",
                },
              ],
            },
            ...failedScenario.provenance,
            provenance: failedScenario.provenance,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/v1/corridors/")) {
        return new Response(
          JSON.stringify({
            corridor_id: "DEMO-FOG-CORRIDOR-1",
            corridor_name: "Northern Winter Fog Corridor",
            stations: [],
            services: [],
            default_transfer_policy: {},
            ...failedScenario.provenance,
            provenance: failedScenario.provenance,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/v1/stations/")) {
        return new Response(
          JSON.stringify({
            corridor_id: "DEMO-FOG-CORRIDOR-1",
            station_id: "DEMO-STN-03",
            station_name: "Junction 3",
            zones: [],
            ...failedScenario.provenance,
            provenance: failedScenario.provenance,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/acknowledge") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        ackRequests.push(body);
        return new Response(
          JSON.stringify({
            scenario_id: "scn_dlq_fail_01",
            acknowledged: true,
            acknowledged_at: "2026-12-17T03:09:00Z",
            acknowledged_by_role: "operator",
            note: body.note,
            action: body.action,
            state: "ACCEPTED",
            replayed_event_id: body.action === "REPLAY_DUPLICATE_EVENT" ? "evt_ui_001" : undefined,
            recovery_event_id: body.action === "REPROCESS_FAILED_SCENARIO" ? "evt_rec_02" : undefined,
            eventbridge_event_id: "eb-op-99",
            ...failedScenario.provenance,
            provenance: failedScenario.provenance,
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify(failedScenario), { status: 200 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} authClient={mockAuth} />);

    fireEvent.click(screen.getByRole("button", { name: "Operations Command" }));

    // Attempt viewer sign-in -> fail closed 403 UI
    fireEvent.change(screen.getByLabelText(/Operator Username/i), { target: { value: "guest-viewer" } });
    fireEvent.change(screen.getByLabelText(/Password \(SRP Auth\)/i), { target: { value: "Pass123!" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In to Operator Command/i }));

    await waitFor(() => {
      expect(screen.getByText(/403 Forbidden \(Fail-Closed\)/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /Refresh Operator Overview/i })).not.toBeInTheDocument();

    // Sign out and sign in as 'operator'
    fireEvent.click(screen.getByRole("button", { name: "Sign Out" }));
    currentRole = "operator";
    fireEvent.change(screen.getByLabelText(/Operator Username/i), { target: { value: "ops-lead" } });
    fireEvent.change(screen.getByLabelText(/Password \(SRP Auth\)/i), { target: { value: "Pass123!" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In to Operator Command/i }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Refresh Operator Overview/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Refresh Operator Overview/i }));

    await waitFor(() => {
      expect(screen.getByText(/DLQ EXHAUSTED \(1\)/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Inspect scn_dlq_fail_01/i }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Replay Duplicate Event/i })).not.toBeDisabled();
    });

    fireEvent.click(screen.getByRole("button", { name: /Replay Duplicate Event/i }));
    await waitFor(() => {
      expect(screen.getByText(/Replayed exact original event_id evt_ui_001/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Reprocess Terminal FAILED Scenario/i }));
    await waitFor(() => {
      expect(screen.getByText(/recovery event_id evt_rec_02/i)).toBeInTheDocument();
    });

    expect(ackRequests.map((r) => r.action)).toEqual([
      "REPLAY_DUPLICATE_EVENT",
      "REPROCESS_FAILED_SCENARIO",
    ]);
  });

  it("renders RETRY_PENDING telemetry state, validates seed delay bounds, and updates aria-current navigation", async () => {
    let postCalls = 0;
    const retryScenario = buildScenarioResponse({
      scenario_id: "scn_retry_01",
      state: "RETRY_PENDING",
      retry_count: 2,
      max_receive_count: 3,
      failure_reason_code: "DYNAMODB_THROTTLED",
      bundle: null,
      pipeline_telemetry: [
        { stage: "COMMAND_ACCEPTED", timestamp: "2026-12-17T03:05:00Z", status: "SUCCEEDED" },
        {
          stage: "EVENTBRIDGE_PUBLISH_ACCEPTED",
          timestamp: "2026-12-17T03:05:01Z",
          status: "SUCCEEDED",
          eventbridge_event_id: "eb_retry_01",
        },
        {
          stage: "SQS_MESSAGE_RECEIVED",
          timestamp: "2026-12-17T03:05:02Z",
          status: "SUCCEEDED",
          receive_count: 2,
        },
        { stage: "WORKER_STARTED", timestamp: "2026-12-17T03:05:02Z", status: "SUCCEEDED" },
        {
          stage: "RETRY_PENDING",
          timestamp: "2026-12-17T03:05:04Z",
          status: "RETRYING",
          failure_reason_code: "DYNAMODB_THROTTLED",
        },
      ],
    });

    const mockFetch: typeof fetch = async (_input, init) => {
      if (init?.method === "POST") {
        postCalls += 1;
        return new Response(
          JSON.stringify({
            scenario_id: "scn_retry_01",
            event_id: "evt_retry_01",
            eventbridge_event_id: "eb_retry_01",
            state: "ACCEPTED",
            poll_url: "/v1/scenarios/scn_retry_01",
            ...retryScenario.provenance,
            provenance: retryScenario.provenance,
          }),
          { status: 202 }
        );
      }
      return new Response(JSON.stringify(retryScenario), { status: 200 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    const auth = new CognitoOperatorAuthClient({ userPoolId: "", clientId: "", region: "ap-south-1" });

    render(<App apiClient={api} authClient={auth} pollIntervalMs={50} />);

    const delayInput = screen.getByLabelText(/Seed Delay at DEMO-STN-01/i);
    fireEvent.change(delayInput, { target: { value: "-5" } });
    const submitBtn = screen.getByRole("button", { name: /Run Scenario via AWS Pipeline/i });
    fireEvent.submit(submitBtn.closest("form")!);

    expect(screen.getByText(/Seed delay must be a number between 0 and 360 minutes/i)).toBeInTheDocument();
    expect(postCalls).toBe(0);

    fireEvent.change(delayInput, { target: { value: "20" } });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByText(/Retrying \(SQS backoff\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/SQS Attempt 2\/3/i)).toBeInTheDocument();

    const mobileTab = screen.getByRole("button", { name: "Passenger Mobile" });
    expect(mobileTab).not.toHaveAttribute("aria-current", "page");
    fireEvent.click(mobileTab);
    expect(mobileTab).toHaveAttribute("aria-current", "page");
  });
});
