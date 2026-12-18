import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RailfrostApiClient } from "../src/api/client";
import {
  CognitoOperatorAuthClient,
  CognitoPassengerAuthClient,
  sessionFromIdToken,
  sessionFromPassengerIdToken,
} from "../src/api/cognitoAuth";
import type {
  IncidentTemplateSpec,
  SimulationCatalogResponse,
  SimulationRunBundleResponse,
} from "../src/api/contracts";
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

function build20Templates(): IncidentTemplateSpec[] {
  return Array.from({ length: 20 }, (_, i) => {
    const idx = String(i + 1).padStart(2, "0");
    return {
      template_id: `TPL-${idx}`,
      title: `Template ${idx} Synthetic Corridor Condition`,
      severity: i % 2 === 0 ? "HIGH" : "MODERATE",
      disruptions: [
        {
          disruption_type: "DENSE_WINTER_FOG",
          affected_service_id: "DEMO-SVC-101",
          origin_station_id: "DEMO-STN-01",
          seed_delay_minutes: 15 + i,
        },
      ],
      platform_surge: { "ZONE-PF-1": 10, "ZONE-PF-2": 5 },
      lift_pf2_status: i === 1 ? "UNKNOWN" : "AVAILABLE",
      include_unknown_annex: i === 1,
      stale_telemetry: i === 9,
    };
  });
}

function buildRunBundle(state: "RUNNING" | "COMPLETED" = "COMPLETED"): SimulationRunBundleResponse {
  const prov = {
    data_mode: "SIMULATED" as const,
    dataset_version: "demo-corridor-v2",
    engine_bundle_version: "3.0.0",
    generated_at: "2026-12-17T07:10:00Z",
    input_hash: "c".repeat(64),
    freshness_status: "FRESH" as const,
    limitations: ["Synthetic corridor simulation only."],
  };

  return {
    ...prov,
    meta: {
      run_id: "sim_v3_ui_001",
      corridor_id: "DEMO-CORRIDOR-V2",
      state,
      stop_requested: false,
      current_cycle: 1,
      max_cycles: 6,
      interval_seconds: 60,
      started_at: "2026-12-17T07:09:00Z",
      updated_at: "2026-12-17T07:10:00Z",
      journey_access_code: "RF3-1234-ABCD-5678",
      latest_passenger_view: {
        occurred_at: "2026-12-17T07:10:00Z",
        incident_title: "Dense Winter Fog Advisory",
        severity: "HIGH",
        freshness_status: "FRESH",
        stale_warning: null,
        service_updates: [
          { service_label: "North Trunk Express", predicted_hub_delay_minutes: 28 },
        ],
        transfer_status: "AT_RISK",
        transfer_explanation: "Connection margin at Central Junction is shorter than normal due to fog.",
        crowding_summary: "Station concourse is moderately busy; allow extra time between platforms.",
        accessible_route_status: "NO_KNOWN_STEP_FREE_ROUTE",
        accessible_route_explanation: "Platform lift status could not be confirmed; ask staff at help desk.",
        passenger_information_allowed: false,
        passenger_guidance_headline: "Station Check Advised for Step-Free Transfers",
        passenger_guidance_detail: "Lift availability is currently unverified. Please confirm step-free routes with station staff.",
        data_disclaimer: "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
      },
    },
    cycles: [
      {
        cycle_index: 1,
        artifacts: {
          STATE: {
            plan: {
              ...build20Templates()[1]!,
              incident_fingerprint: "fp_abc123",
              director_source: "TEMPLATE_SEED",
            },
            trains: [1, 2, 3, 4, 5].map((n) => ({
              service_id: `DEMO-SVC-${n}01`,
              disrupted: n === 1,
              seed_delay_minutes: n === 1 ? 45 : 0,
              predicted_hub_delay_minutes: n === 1 ? 31.5 : 0,
              leg_count: 4,
              mean_dwell_minutes: 4,
            })),
            platforms: [
              {
                station_id: "DEMO-STN-03",
                zone_id: "ZONE-PF-1",
                pressure_band: "BUSY",
                pressure_ratio: 0.72,
                estimated_occupancy: 144,
                configured_capacity: 200,
              },
              {
                station_id: "DEMO-STN-03",
                zone_id: "ZONE-PF-2",
                pressure_band: "UNKNOWN",
                pressure_ratio: null,
                estimated_occupancy: "UNKNOWN",
                configured_capacity: "UNKNOWN",
              },
            ],
            passenger_summary: {
              total_passengers: 500,
              at_risk_passengers: 120,
              tight_passengers: 180,
              safe_passengers: 200,
              eligible_notice_passengers: 380,
              review_required_passengers: 120,
            },
            cohort_outcomes: [],
          },
          "ENGINE#FOGBRIDGE": { result: { risk_band: "AT_RISK" } },
          "ENGINE#JOURNEYGUARD": { result: { route_status: "NO_KNOWN_STEP_FREE_ROUTE" } },
          "ENGINE#ALERT_GATE": { result: { decision: "REVIEW_REQUIRED" } },
          "ML#SAGEMAKER": {
            status: "OK",
            endpoint_name: "railfrost-demo-delay-forecast",
            model_version: "rf-delay-gbdt-v3.0.1",
            predicted_at: "2026-12-17T07:10:00Z",
            batch_size: 5,
            invocation_count: 1,
            predictions: [1, 2, 3, 4, 5].map((n) => ({
              service_id: `DEMO-SVC-${n}01`,
              predicted_delay_minutes: n === 1 ? 29.2 : 1.1,
              simulated_delay_minutes: n === 1 ? 31.5 : 0,
              signed_error_minutes: n === 1 ? -2.3 : 1.1,
              abs_error_minutes: n === 1 ? 2.3 : 1.1,
              interval_low_minutes: n === 1 ? 24.0 : 0.0,
              interval_high_minutes: n === 1 ? 34.0 : 3.5,
              within_prediction_band: true,
              confidence_score: 0.84,
            })),
            error_metrics: {
              mae_minutes: 1.34,
              rmse_minutes: 1.48,
              interval_coverage: 1.0,
              mean_confidence: 0.84,
            },
            limitation_notice: "Synthetic evaluation model only; never claim real railway timetable accuracy.",
          },
          "AI#BEDROCK": {
            director_source: "BEDROCK_CONVERSE_JSON",
            model_id: "apac.amazon.nova-lite-v1:0",
            executive_summary: "Fog wave delayed Express 101 by 31.5m while Platform 2 capacity/lift stayed UNKNOWN.",
            evidence_findings: ["All 5 trains and 2 platforms evaluated across 500 synthetic cohorts."],
            discrepancies_identified: ["SageMaker P50 trails FOGCAST peak slightly during multi-station swell."],
            limitations_disclosed: ["Synthetic demo data only; Alert Gate retains deterministic authority."],
            recommended_simulation_adjustments: ["Test +2m dwell absorption in next candidate pass."],
            recalled_playbook_ids: ["pb_v3_001"],
            next_cycle_plan: {
              template_id: "TPL-03",
              title: "Dual-Trunk Fog Wave",
              severity: "HIGH",
              rationale: "Broaden template coverage across services.",
              director_source: "BEDROCK_CONVERSE_JSON",
            },
          },
          "IMPROVEMENT#COMPARISON": {
            adjustment_tested: { dwell_absorption_bonus_minutes: 2 },
            baseline_metrics: {
              mean_train_delay_minutes: 12.4,
              at_risk_passengers: 120,
              eligible_notice_passengers: 380,
              max_platform_pressure_ratio: "UNKNOWN",
            },
            candidate_metrics: {
              mean_train_delay_minutes: 9.8,
              at_risk_passengers: 90,
              eligible_notice_passengers: 410,
              max_platform_pressure_ratio: "UNKNOWN",
            },
            deltas: {
              mean_train_delay_minutes_delta: -2.6,
              at_risk_passengers_delta: -30,
              eligible_notice_passengers_delta: 30,
              step_free_verified_passengers_delta: 0,
              max_platform_pressure_ratio_delta: "UNKNOWN",
            },
            improvement_validated: true,
            safety_note: "Simulation-only candidate delta; Alert Gate thresholds untouched.",
          },
        },
      },
    ],
  };
}

describe("RAILFROST 3.0 Dual Auth, 4 Workspaces & Passenger Isolation", () => {
  it("enforces strictly code-only Command Center unlock across Operations, AI & Studio and renders full v3 intelligence", async () => {
    const opJwt = makeFakeJwt({
      sub: "op-cmd-01",
      "cognito:username": "railfrost-command-operator",
      aud: "operator-command-client",
      "cognito:groups": ["operator"],
    });
    const catalogPayload: SimulationCatalogResponse = {
      data_mode: "SIMULATED",
      dataset_version: "demo-corridor-v2",
      engine_bundle_version: "3.0.0",
      generated_at: "2026-12-17T07:10:00Z",
      input_hash: "d".repeat(64),
      freshness_status: "FRESH",
      limitations: ["Synthetic demo only."],
      runs: [buildRunBundle("COMPLETED").meta],
      validated_playbooks: [
        {
          playbook_id: "pb_v3_001",
          template_id: "TPL-02",
          incident_fingerprint: "fp_abc123",
          adjustment: { dwell_absorption_bonus_minutes: 2 },
          deltas: { mean_train_delay_minutes_delta: -2.6, at_risk_passengers_delta: -30 },
          validated_at: "2026-12-17T07:10:00Z",
          source_run_id: "sim_v3_ui_001",
          source_cycle_index: 1,
        },
      ],
      incident_templates: build20Templates(),
      passenger_cohorts: { total_passengers: 500, cohorts: [] },
      services: [],
      stations: [],
    };

    const runBundle = buildRunBundle("COMPLETED");
    const mockAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true, codeAuthConfigured: true }),
      isConfigured: () => true,
      isCodeAuthConfigured: () => true,
      redeemAccessCode: vi.fn(async () => sessionFromIdToken(opJwt, "ALLOW_CUSTOM_AUTH")),
      signIn: vi.fn(),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/v1/operator/simulations")) {
        return new Response(JSON.stringify(catalogPayload), { status: 200 });
      }
      if (url.includes("/v1/operator/simulations/sim_v3_ui_001")) {
        return new Response(JSON.stringify(runBundle), { status: 200 });
      }
      return new Response(JSON.stringify({}), { status: 200 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} authClient={mockAuth} />);

    // Open Simulation Studio -> strictly ZERO email/password inputs!
    fireEvent.click(screen.getByRole("button", { name: "Simulation Studio" }));
    expect(screen.queryByLabelText(/email|password/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText(/Command Center Access Code/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Command Center Access Code/i), {
      target: { value: "ABCD-EFGH-IJKL-MNOP-1234-5678-90AB-CDEF" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Unlock Command Center/i }));

    await waitFor(() => {
      expect(screen.getByText(/Approved Disruption Template Catalog \(20\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/500 Synthetic Aggregate Passengers/i)).toBeInTheDocument();
    expect(screen.getByText("DEMO-SVC-501")).toBeInTheDocument();
    // Journey Access Codes must NOT be permanently exposed in Simulation Studio catalog/detail views
    expect(screen.queryByText("RF3-1234-ABCD-5678")).not.toBeInTheDocument();
    // Explicit UNKNOWN preserved without undefined/null/NaN
    expect(document.body.textContent).not.toMatch(/\b(undefined|NaN)\b/);

    // Switch to AI Intelligence -> already unlocked with shared operator session!
    fireEvent.click(screen.getByRole("button", { name: "AI Intelligence" }));
    await waitFor(() => {
      expect(screen.getByText(/rf-delay-gbdt-v3\.0\.1/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/MAE vs FOGCAST/i)).toBeInTheDocument();
    expect(screen.getByText("IMPROVEMENT VALIDATED")).toBeInTheDocument();
    expect(screen.getByText("pb_v3_001")).toBeInTheDocument();
  });

  it("supports passenger self-signup/verification/SRP login and strips all AWS/ML/AI/hash traces", async () => {
    const paxJwt = makeFakeJwt({
      sub: "pax-isolated-user-77",
      email: "traveler@example.com",
      "cognito:groups": ["passenger"],
    });
    const mockPaxAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true }),
      isConfigured: () => true,
      signUp: vi.fn(async () => ({ isComplete: false, destination: "traveler@example.com" })),
      confirmSignUp: vi.fn(async () => undefined),
      resendCode: vi.fn(async () => undefined),
      forgotPassword: vi.fn(async () => ({ destination: "t***@example.com" })),
      confirmForgotPassword: vi.fn(async () => undefined),
      signIn: vi.fn(async () => sessionFromPassengerIdToken(paxJwt, "traveler@example.com")),
      signOut: vi.fn(),
    } as unknown as CognitoPassengerAuthClient;

    const paxViewPayload = buildRunBundle("COMPLETED").meta.latest_passenger_view!;
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/v1/passenger/journeys") && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            journeys: [],
            synthetic_disclosure:
              "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/v1/passenger/journeys/join") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            journey: {
              run_id: "sim_v3_ui_001",
              corridor_label: "Winter Fog Rail Corridor",
              state: "COMPLETED",
              updated_at: "2026-12-17T07:10:00Z",
              joined: true,
              passenger_advisory: paxViewPayload,
              synthetic_disclosure:
                "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
            },
            synthetic_disclosure:
              "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} passengerAuthClient={mockPaxAuth} />);

    fireEvent.click(screen.getByRole("button", { name: "Passenger Mobile" }));

    // 1. Register Passenger account & verify code
    fireEvent.click(screen.getByRole("button", { name: "Create Passenger Account" }));
    fireEvent.change(screen.getByLabelText(/Registration Email/i), {
      target: { value: "traveler@example.com" },
    });
    fireEvent.change(screen.getByLabelText(/Password \(min 10 chars/i), {
      target: { value: "PaxSafe#2026!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create Account & Send Verification/i }));

    await waitFor(() => {
      expect(screen.getByLabelText(/Email Verification Code/i)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Email Verification Code/i), {
      target: { value: "654321" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm Email Code/i }));

    // 2. Sign in as Passenger & join isolated Journey Access Code
    await waitFor(() => {
      expect(screen.getByLabelText(/Passenger Email/i)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Passenger Email/i), {
      target: { value: "traveler@example.com" },
    });
    fireEvent.change(screen.getByLabelText(/Passenger Password/i), {
      target: { value: "PaxSafe#2026!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Sign In to Passenger Portal/i }));

    await waitFor(() => {
      expect(screen.getByLabelText(/Optional Journey Access Code/i)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Optional Journey Access Code/i), {
      target: { value: "RF3-1234-ABCD-5678" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Attach Journey/i }));

    await waitFor(() => {
      expect(screen.getByText(/Station Check Advised for Step-Free Transfers/i)).toBeInTheDocument();
    });

    const forbiddenPublicAndPassenger = [
      "SageMaker",
      "Bedrock",
      "rf-delay-gbdt",
      "EventBridge",
      "DynamoDB",
      "NOT_DISPATCHED_POLICY_ONLY",
      "ZONE-PF-",
      "DEMO-CORRIDOR-V2",
      "TPL-",
      "500",
      "5 trains",
      "5-train",
      "2 platforms",
      "2-platform",
      "20 templates",
      "20 disruption",
      "Cycle 1",
      "1/6",
      "max_cycles",
      "published_runs",
      "0000",
      "undefined",
      "NaN",
    ];

    const pageText = document.body.textContent ?? "";
    for (const forbidden of forbiddenPublicAndPassenger) {
      expect(pageText).not.toContain(forbidden);
    }

    // Locked AI Intelligence & Simulation Studio views must ALSO withhold internal simulation config before unlock
    for (const tabName of ["AI Intelligence", "Simulation Studio"] as const) {
      fireEvent.click(screen.getByRole("button", { name: tabName }));
      const lockedText = document.body.textContent ?? "";
      for (const forbidden of forbiddenPublicAndPassenger) {
        expect(lockedText).not.toContain(forbidden);
      }
    }
  });

  it("supports Simulation Pause/Resume controls, DYNAMIC_COMPOSED/REJECTED_NO_GAIN memory UI, and Passenger Forgot Password flow", async () => {
    const opJwt = makeFakeJwt({
      sub: "op-cmd-02",
      "cognito:username": "railfrost-command-operator",
      aud: "operator-command-client",
      "cognito:groups": ["operator"],
    });
    const paxJwt = makeFakeJwt({ sub: "pax-reset-99", email: "reset@example.com", "cognito:groups": ["passenger"] });

    let runState: "RUNNING" | "PAUSED" = "RUNNING";
    const dynamicRunBundle = buildRunBundle("RUNNING");
    dynamicRunBundle.meta.state = "RUNNING";
    dynamicRunBundle.cycles[0]!.artifacts.STATE!.plan = {
      ...dynamicRunBundle.cycles[0]!.artifacts.STATE!.plan,
      template_id: "DYN-CROSS-01",
      composition_mode: "DYNAMIC_COMPOSED",
      scenario_category: "RARE_CONFLICT",
      conflicting_source: true,
    };
    dynamicRunBundle.cycles[0]!.artifacts["AI#BEDROCK"] = {
      ...dynamicRunBundle.cycles[0]!.artifacts["AI#BEDROCK"]!,
      composition_mode: "DYNAMIC_COMPOSED",
      next_cycle_plan: {
        ...dynamicRunBundle.cycles[0]!.artifacts["AI#BEDROCK"]!.next_cycle_plan!,
        template_id: "DYN-CROSS-02",
        composition_mode: "DYNAMIC_COMPOSED",
      },
    };

    const catalogPayload: SimulationCatalogResponse = {
      data_mode: "SIMULATED",
      dataset_version: "demo-corridor-v2",
      engine_bundle_version: "3.0.0",
      generated_at: "2026-12-17T07:10:00Z",
      input_hash: "e".repeat(64),
      freshness_status: "FRESH",
      limitations: ["Synthetic demo only."],
      runs: [dynamicRunBundle.meta],
      validated_playbooks: [
        {
          playbook_id: "pb_v3_valid_01",
          template_id: "DYN-CROSS-01",
          incident_fingerprint: "fp_dyn01",
          validation_status: "VALIDATED",
          adjustment: { dwell_absorption_bonus_minutes: 2 },
          deltas: { mean_train_delay_minutes_delta: -2.1, at_risk_passengers_delta: -24 },
          validated_at: "2026-12-17T07:10:00Z",
          source_run_id: "sim_v3_ui_001",
          source_cycle_index: 1,
        },
        {
          playbook_id: "pb_v3_rejected_02",
          template_id: "TPL-04",
          incident_fingerprint: "fp_rej02",
          validation_status: "REJECTED_NO_GAIN",
          adjustment: { dwell_absorption_bonus_minutes: 1 },
          deltas: { mean_train_delay_minutes_delta: 0.4, at_risk_passengers_delta: 5 },
          validated_at: "2026-12-17T07:08:00Z",
          source_run_id: "sim_v3_ui_001",
          source_cycle_index: 1,
        },
      ],
      incident_templates: build20Templates(),
      passenger_cohorts: { total_passengers: 500, cohorts: [] },
      services: [],
      stations: [],
    };

    const mockOpAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true, codeAuthConfigured: true }),
      isConfigured: () => true,
      isCodeAuthConfigured: () => true,
      redeemAccessCode: vi.fn(async () => sessionFromIdToken(opJwt, "ALLOW_CUSTOM_AUTH")),
      signIn: vi.fn(),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    const mockPaxAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true }),
      isConfigured: () => true,
      signUp: vi.fn(async () => ({ isComplete: false, destination: "reset@example.com" })),
      confirmSignUp: vi.fn(async () => undefined),
      resendCode: vi.fn(async () => undefined),
      forgotPassword: vi.fn(async () => ({ destination: "r***@example.com" })),
      confirmForgotPassword: vi.fn(async () => undefined),
      signIn: vi.fn(async () => sessionFromPassengerIdToken(paxJwt, "reset@example.com")),
      signOut: vi.fn(),
    } as unknown as CognitoPassengerAuthClient;

    const apiCalls: string[] = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      apiCalls.push(`${init?.method ?? "GET"} ${url}`);
      if (url.endsWith("/v1/operator/simulations")) {
        return new Response(
          JSON.stringify({
            ...catalogPayload,
            runs: [{ ...dynamicRunBundle.meta, state: runState }],
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/v1/operator/simulations/sim_v3_ui_001/pause") && init?.method === "POST") {
        runState = "PAUSED";
        return new Response(
          JSON.stringify({
            run_id: "sim_v3_ui_001",
            state: "PAUSED",
            current_cycle: 1,
            max_cycles: 6,
            updated_at: "2026-12-17T07:11:00Z",
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/v1/operator/simulations/sim_v3_ui_001/resume") && init?.method === "POST") {
        runState = "RUNNING";
        return new Response(
          JSON.stringify({
            run_id: "sim_v3_ui_001",
            state: "RUNNING",
            next_cycle_index: 2,
            max_cycles: 6,
            updated_at: "2026-12-17T07:12:00Z",
          }),
          { status: 200 }
        );
      }
      if (url.includes("/v1/operator/simulations/sim_v3_ui_001")) {
        return new Response(
          JSON.stringify({
            ...dynamicRunBundle,
            meta: { ...dynamicRunBundle.meta, state: runState },
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({
          journeys: [],
          synthetic_disclosure:
            "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
        }),
        {
          status: 200,
        }
      );
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} authClient={mockOpAuth} passengerAuthClient={mockPaxAuth} />);

    // 1. Unlock Simulation Studio & verify Pause -> Resume controls
    fireEvent.click(screen.getByRole("button", { name: "Simulation Studio" }));
    fireEvent.change(screen.getByLabelText(/Command Center Access Code/i), {
      target: { value: "ABCD-EFGH-IJKL-MNOP-1234-5678-90AB-CDEF" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Unlock Command Center/i }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: /Pause/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Pause/i }));

    await waitFor(() => {
      expect(apiCalls.some((c) => c.endsWith("/pause"))).toBe(true);
      expect(screen.getByRole("button", { name: /Resume/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Resume/i }));
    await waitFor(() => {
      expect(apiCalls.some((c) => c.endsWith("/resume"))).toBe(true);
    });

    // 2. AI Intelligence displays DYNAMIC_COMPOSED & REJECTED_NO_GAIN cleanly without undefined/NaN
    fireEvent.click(screen.getByRole("button", { name: "AI Intelligence" }));
    await waitFor(() => {
      expect(screen.getAllByText(/DYNAMIC_COMPOSED/i).length).toBeGreaterThanOrEqual(1);
      expect(screen.getByText(/REJECTED_NO_GAIN/i)).toBeInTheDocument();
    });
    expect(document.body.textContent).not.toMatch(/\b(undefined|NaN)\b/);

    // 3. Passenger Mobile -> Forgot Password recovery flow
    fireEvent.click(screen.getByRole("button", { name: "Passenger Mobile" }));
    fireEvent.click(screen.getByRole("button", { name: /Forgot Password/i }));
    fireEvent.change(screen.getByLabelText(/Recovery Email/i), {
      target: { value: "reset@example.com" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Send Password Recovery Code/i }));
    await waitFor(() => {
      expect((mockPaxAuth as unknown as { forgotPassword: ReturnType<typeof vi.fn> }).forgotPassword).toHaveBeenCalledWith(
        "reset@example.com"
      );
      expect(screen.getByLabelText(/Recovery Verification Code/i)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Recovery Verification Code/i), {
      target: { value: "998877" },
    });
    fireEvent.change(screen.getByLabelText(/New Password \(min 10 chars\)/i), {
      target: { value: "PaxReset#2026!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm New Password/i }));
    await waitFor(() => {
      expect(
        (mockPaxAuth as unknown as { confirmForgotPassword: ReturnType<typeof vi.fn> }).confirmForgotPassword
      ).toHaveBeenCalledWith("reset@example.com", "998877", "PaxReset#2026!");
    });
  });

  it("polls a RUNNING simulation until COMPLETED and halts subsequent polling", async () => {
    const opJwt = makeFakeJwt({
      sub: "op-poll",
      "cognito:username": "railfrost-command-operator",
      aud: "operator-command-client",
      token_use: "id",
      "cognito:groups": ["operator"],
      exp: 1_900_000_000,
    });
    const runningBundle = {
      ...buildRunBundle("RUNNING"),
      meta: { ...buildRunBundle("RUNNING").meta, current_cycle: 0, max_cycles: 1 },
      cycles: [],
    };
    const completedBundle = {
      ...buildRunBundle("COMPLETED"),
      meta: { ...buildRunBundle("COMPLETED").meta, current_cycle: 1, max_cycles: 1 },
    };
    const catalogPayload: SimulationCatalogResponse = {
      data_mode: "SIMULATED",
      dataset_version: "demo-corridor-v2",
      engine_bundle_version: "3.0.0",
      generated_at: "2026-12-17T07:10:00Z",
      input_hash: "e".repeat(64),
      freshness_status: "FRESH",
      limitations: ["Synthetic demo only."],
      runs: [runningBundle.meta],
      validated_playbooks: [],
      incident_templates: build20Templates(),
      passenger_cohorts: { total_passengers: 500, cohorts: [] },
      services: [],
      stations: [],
    };
    const mockOpAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true, codeAuthConfigured: true }),
      isConfigured: () => true,
      isCodeAuthConfigured: () => true,
      redeemAccessCode: vi.fn(async () => sessionFromIdToken(opJwt, "ALLOW_CUSTOM_AUTH")),
      signIn: vi.fn(),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    let runFetchCount = 0;
    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      if (url.endsWith("/v1/operator/simulations")) {
        return new Response(JSON.stringify(catalogPayload), { status: 200 });
      }
      if (url.includes("/v1/operator/simulations/sim_v3_ui_001")) {
        runFetchCount += 1;
        // 1st fetch on catalog bootstrap returns RUNNING; poll fetch returns COMPLETED
        const payload = runFetchCount === 1 ? runningBundle : completedBundle;
        return new Response(JSON.stringify(payload), { status: 200 });
      }
      return new Response(
        JSON.stringify({
          journeys: [],
          synthetic_disclosure: "Synthetic demonstration corridor updates only.",
        }),
        { status: 200 }
      );
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} authClient={mockOpAuth} pollIntervalMs={10} />);

    fireEvent.click(screen.getByRole("button", { name: "Simulation Studio" }));
    fireEvent.change(screen.getByLabelText(/Command Center Access Code/i), {
      target: { value: "ABCD-EFGH-IJKL-MNOP-1234-5678-90AB-CDEF" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Unlock Command Center/i }));

    await waitFor(() => {
      expect(screen.getByText(/RUNNING · CYCLE 0\/1/i)).toBeInTheDocument();
    });

    await waitFor(
      () => {
        expect(screen.getByText(/COMPLETED · CYCLE 1\/1/i)).toBeInTheDocument();
      },
      { timeout: 4500 }
    );
    const fetchesAtCompletion = runFetchCount;
    expect(fetchesAtCompletion).toBeGreaterThanOrEqual(2);

    // Wait past another 2.5s interval tick and confirm polling stopped on COMPLETED
    await new Promise((resolve) => setTimeout(resolve, 2700));
    expect(runFetchCount).toBe(fetchesAtCompletion);
  }, 10000);

  it("keeps Public Split Demo sanitized without operator credentials/controls and toggles light/dark theme", async () => {
    window.localStorage.removeItem("railfrost-theme");
    render(<App />);

    // Default theme is light
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(screen.getByText(/Sanitized Operational Overview/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Command Center Access Code/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Scenario via AWS Pipeline/i })).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/DEMO-SVC-|scn_|sim_|ap-south-1/i);

    // Switch demo condition updates passenger preview to Verified Step-Free Ramp
    fireEvent.click(screen.getByRole("button", { name: /Moderate Fog \+ Verified Step-Free Ramp/i }));
    expect(screen.getAllByText(/Step-Free Path Verified/i).length).toBeGreaterThanOrEqual(1);

    // Theme toggle switches cleanly to dark and back to light
    fireEvent.click(screen.getByRole("button", { name: /Switch to dark theme/i }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    fireEvent.click(screen.getByRole("button", { name: /Switch to light theme/i }));
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("never auto-promotes generic ROUTE_FOUND to Step-Free Path Verified in Passenger Portal", async () => {
    const paxJwt = makeFakeJwt({ sub: "pax-acc-1", email: "acc@example.com", "cognito:groups": ["passenger"] });
    const mockPaxAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true }),
      isConfigured: () => true,
      signIn: vi.fn(async () => sessionFromPassengerIdToken(paxJwt, "acc@example.com")),
      signOut: vi.fn(),
    } as unknown as CognitoPassengerAuthClient;
    const mockFetch: typeof fetch = async () =>
      new Response(
        JSON.stringify({
          journeys: [
            {
              run_id: "sim_generic_route",
              corridor_label: "Winter Fog Rail Corridor",
              state: "COMPLETED",
              state_version: 2,
              updated_at: "2026-12-18T06:30:00Z",
              joined: true,
              step_free_required: true,
              avoid_crowded_zones: true,
              synthetic_disclosure: "Synthetic demonstration corridor updates only.",
              passenger_advisory: {
                occurred_at: "2026-12-18T06:30:00Z",
                incident_title: "Fog Advisory",
                severity: "MODERATE",
                freshness_status: "FRESH",
                service_updates: [],
                transfer_status: "SAFE",
                transfer_explanation: "Margin safe.",
                accessible_route_status: "ROUTE_FOUND",
                accessible_route_explanation: "Generic route without lift verification.",
                passenger_information_allowed: true,
                passenger_guidance_headline: "Corridor Advisory Active",
                passenger_guidance_detail: "Check station boards.",
                data_disclaimer: "Synthetic demonstration corridor updates only.",
              },
            },
          ],
          synthetic_disclosure: "Synthetic demonstration corridor updates only.",
        }),
        { status: 200 }
      );
    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} passengerAuthClient={mockPaxAuth} />);

    fireEvent.click(screen.getByRole("button", { name: "Passenger Mobile" }));
    fireEvent.change(screen.getByLabelText(/Passenger Email/i), { target: { value: "acc@example.com" } });
    fireEvent.change(screen.getByLabelText(/Password/i), { target: { value: "PaxValid#2026!" } });
    fireEvent.click(screen.getByRole("button", { name: /Sign In to Passenger Portal/i }));

    await waitFor(() => {
      expect(screen.getByText(/Accessibility Unconfirmed/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Step-Free Path Verified/i)).not.toBeInTheDocument();
  });

  it("renders actionable Simulation Cycle DLQ recovery controls for authorized operators", async () => {
    const opJwt = makeFakeJwt({
      sub: "op-dlq",
      "cognito:username": "railfrost-command-operator",
      aud: "operator-command-client",
      token_use: "id",
      "cognito:groups": ["operator"],
      exp: 1_900_000_000,
    });
    const pausedBundle = buildRunBundle("COMPLETED");
    pausedBundle.meta.state = "PAUSED";
    let dlqRecovered = false;
    const mockOpAuth = {
      getConfigSummary: () => ({ region: "ap-south-1", configured: true, codeAuthConfigured: true }),
      isConfigured: () => true,
      isCodeAuthConfigured: () => true,
      redeemAccessCode: vi.fn(async () => sessionFromIdToken(opJwt, "ALLOW_CUSTOM_AUTH")),
      signIn: vi.fn(),
      completeNewPassword: vi.fn(),
      signOut: vi.fn(),
    } as unknown as CognitoOperatorAuthClient;

    let lastResumeBody: Record<string, unknown> | null = null;
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/v1/operator/simulations")) {
        return new Response(
          JSON.stringify({
            data_mode: "SIMULATED",
            dataset_version: "demo-corridor-v2",
            engine_bundle_version: "3.0.0",
            generated_at: "2026-12-18T06:30:00Z",
            input_hash: "e".repeat(64),
            freshness_status: "FRESH",
            limitations: ["Synthetic demo only."],
            runs: [pausedBundle.meta],
            validated_playbooks: [],
            dlq_simulation_cycles: dlqRecovered
              ? []
              : [
                  {
                    dlq_sk: "2026-12-18T06:30:00Z#SIM#sim_v3_ui_001#C02#m1",
                    run_id: "sim_v3_ui_001",
                    cycle_event_id: "cyc_dlq_02",
                    cycle_index: 2,
                    receive_count: 3,
                    reason_code: "SIMULATION_CYCLE_DLQ_EXHAUSTED",
                    archived_at: "2026-12-18T06:30:00Z",
                    manual_recovery_required: true,
                    recovery_status: "PENDING_OPERATOR_ACTION",
                  },
                ],
            incident_templates: build20Templates(),
            passenger_cohorts: { total_passengers: 500, cohorts: [] },
            services: [],
            stations: [],
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/v1/operator/simulations/sim_v3_ui_001/resume") && init?.method === "POST") {
        lastResumeBody = JSON.parse(String(init.body ?? "{}"));
        dlqRecovered = true;
        return new Response(
          JSON.stringify({
            run_id: "sim_v3_ui_001",
            state: "RUNNING",
            state_version: 3,
            current_cycle: 1,
            max_cycles: 6,
            next_cycle_index: 2,
            next_cycle_event_id: "cyc_rec_02",
            dispatch_status: "DISPATCHED",
            updated_at: "2026-12-18T06:31:00Z",
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify(pausedBundle), { status: 200 });
    };

    const api = new RailfrostApiClient({ baseUrl: "https://api.railfrost.invalid", fetchImpl: mockFetch });
    render(<App apiClient={api} authClient={mockOpAuth} />);

    fireEvent.click(screen.getByRole("button", { name: "Simulation Studio" }));
    fireEvent.change(screen.getByLabelText(/Command Center Access Code/i), {
      target: { value: "ABCD-EFGH-IJKL-MNOP-1234-5678-90AB-CDEF" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Unlock Command Center/i }));

    await waitFor(() => {
      expect(screen.getByText(/Exhausted Simulation Cycles \(DLQ\)/i)).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Recover & Re-queue Cycle/i }));
    await waitFor(() => {
      expect(lastResumeBody).toMatchObject({ action: "RECOVER_DLQ_CYCLE" });
      expect(screen.queryByText(/Exhausted Simulation Cycles \(DLQ\)/i)).not.toBeInTheDocument();
    });
  });
});
