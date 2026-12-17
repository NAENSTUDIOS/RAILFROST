import { useId, useState, type FormEvent } from "react";
import {
  DATASET_VERSION,
  ENGINE_BUNDLE_VERSION,
  type CreateScenarioRequest,
  type DisruptionSeverity,
} from "../api/contracts";
import { SCENARIO_LAB_PRESETS } from "../state/scenarioState";

export interface ScenarioLabFormProps {
  awsConfigured: boolean;
  isSubmitting: boolean;
  onSubmit: (payload: CreateScenarioRequest, idempotencyKey?: string) => Promise<void>;
}

const ORIGIN_DEST_OPTIONS = [
  {
    id: "PF1_TO_PF2",
    label: "Platform 1 -> Platform 2 (Tests UNKNOWN Lift Exclusion)",
    origin: "NODE-PF-1",
    dest: "NODE-PF-2",
  },
  {
    id: "ENT_TO_PF1",
    label: "Main Entrance -> Platform 1 (Tests Verified Step-Free Ramp)",
    origin: "NODE-ENTRANCE-MAIN",
    dest: "NODE-PF-1",
  },
  {
    id: "DETACHED_TO_PF1",
    label: "Detached Gate -> Platform 1 (Tests Disconnected Graph)",
    origin: "NODE-DETACHED-GATE",
    dest: "NODE-PF-1",
  },
] as const;

export function ScenarioLabForm({
  awsConfigured,
  isSubmitting,
  onSubmit,
}: ScenarioLabFormProps) {
  const formTitleId = useId();
  const [presetId, setPresetId] = useState<string>(SCENARIO_LAB_PRESETS[0]?.id ?? "");
  const [severity, setSeverity] = useState<DisruptionSeverity>("HIGH");
  const [seedDelayMinutes, setSeedDelayMinutes] = useState<string>("45");
  const [routeKey, setRouteKey] = useState<string>("PF1_TO_PF2");
  const [stepFreeRequired, setStepFreeRequired] = useState<boolean>(true);
  const [avoidCrowdedZones, setAvoidCrowdedZones] = useState<boolean>(true);
  const [includeUnknownFixtures, setIncludeUnknownFixtures] = useState<boolean>(true);
  const [simulateStaleTelemetry, setSimulateStaleTelemetry] = useState<boolean>(false);
  const [idempotencyKey, setIdempotencyKey] = useState<string>("");
  const [validationError, setValidationError] = useState<string | null>(null);

  function applyPreset(nextId: string) {
    setPresetId(nextId);
    const found = SCENARIO_LAB_PRESETS.find((p) => p.id === nextId);
    if (!found) return;
    setSeverity(found.payload.disruption.severity);
    setSeedDelayMinutes(String(found.payload.disruption.seed_delay_minutes));
    setStepFreeRequired(found.payload.passenger_routing_preferences.step_free_required);
    setAvoidCrowdedZones(found.payload.passenger_routing_preferences.avoid_crowded_zones);
    setIncludeUnknownFixtures(Boolean(found.payload.include_unknown_fixtures));
    setSimulateStaleTelemetry(Boolean(found.payload.service_source_timestamp));
    const matchedRoute = ORIGIN_DEST_OPTIONS.find(
      (opt) =>
        opt.origin === found.payload.origin_node_id &&
        opt.dest === found.payload.destination_node_id
    );
    if (matchedRoute) {
      setRouteKey(matchedRoute.id);
    }
    setValidationError(null);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const numericDelay = Number(seedDelayMinutes);
    if (!Number.isFinite(numericDelay) || numericDelay < 0 || numericDelay > 360) {
      setValidationError("Seed delay must be a number between 0 and 360 minutes.");
      return;
    }
    const route =
      ORIGIN_DEST_OPTIONS.find((opt) => opt.id === routeKey) ?? ORIGIN_DEST_OPTIONS[0];
    setValidationError(null);

    const payload: CreateScenarioRequest = {
      corridor_id: "DEMO-FOG-CORRIDOR-1",
      disruption: {
        disruption_type: "DENSE_WINTER_FOG",
        severity,
        seed_delay_minutes: numericDelay,
        origin_station_id: "DEMO-STN-01",
        affected_service_id: "DEMO-SVC-101",
      },
      passenger_routing_preferences: {
        step_free_required: stepFreeRequired,
        avoid_crowded_zones: avoidCrowdedZones,
      },
      origin_node_id: route.origin,
      destination_node_id: route.dest,
      station_graph_id: "DEMO-STN-03",
      data_mode: "SIMULATED",
      dataset_version: DATASET_VERSION,
      engine_bundle_version: ENGINE_BUNDLE_VERSION,
      include_unknown_fixtures: includeUnknownFixtures,
      ...(simulateStaleTelemetry
        ? {
            occurred_at: "2026-12-17T03:05:00Z",
            service_source_timestamp: "2026-12-17T01:00:00Z",
          }
        : {}),
    };

    const cleanIdem = idempotencyKey.trim() || undefined;
    await onSubmit(payload, cleanIdem);
  }

  return (
    <section className="rf-card" aria-labelledby={formTitleId}>
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
        <h2 id={formTitleId} style={{ fontSize: "1.05rem", margin: 0 }}>
          Scenario Lab — Controlled Synthetic Disruption Inputs
        </h2>
        <span className="rf-badge rf-badge--warning">SYNTHETIC INPUTS ONLY</span>
      </div>

      <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.86rem" }}>
        Corridor <code>DEMO-FOG-CORRIDOR-1</code> (dataset <code>{DATASET_VERSION}</code>, bundle{" "}
        <code>{ENGINE_BUNDLE_VERSION}</code>). Submitting sends an asynchronous{" "}
        <code>POST /v1/scenarios</code> request through API Gateway &rarr; Command Lambda &rarr;
        EventBridge &rarr; SQS &rarr; Worker Lambda.
      </p>

      <form onSubmit={(e) => void handleSubmit(e)} noValidate>
        <div className="rf-form-group">
          <label htmlFor="rf-preset-select">Reproducible Demo Scenario Preset</label>
          <select
            id="rf-preset-select"
            className="rf-select"
            value={presetId}
            onChange={(e) => applyPreset(e.target.value)}
          >
            {SCENARIO_LAB_PRESETS.map((preset) => (
              <option key={preset.id} value={preset.id}>
                {preset.label}
              </option>
            ))}
          </select>
        </div>

        <div className="rf-card-grid">
          <div className="rf-form-group">
            <label htmlFor="rf-severity">Fog Disruption Severity</label>
            <select
              id="rf-severity"
              className="rf-select"
              value={severity}
              onChange={(e) => setSeverity(e.target.value as DisruptionSeverity)}
            >
              <option value="LOW">LOW</option>
              <option value="MODERATE">MODERATE</option>
              <option value="HIGH">HIGH</option>
              <option value="SEVERE">SEVERE</option>
            </select>
          </div>

          <div className="rf-form-group">
            <label htmlFor="rf-seed-delay">Seed Delay at DEMO-STN-01 (minutes)</label>
            <input
              id="rf-seed-delay"
              type="number"
              min={0}
              max={360}
              step={1}
              className="rf-input"
              value={seedDelayMinutes}
              onChange={(e) => {
                setSeedDelayMinutes(e.target.value);
                setValidationError(null);
              }}
              required
            />
          </div>
        </div>

        <div className="rf-form-group">
          <label htmlFor="rf-route-select">Station Accessibility Segment (DEMO-STN-03)</label>
          <select
            id="rf-route-select"
            className="rf-select"
            value={routeKey}
            onChange={(e) => setRouteKey(e.target.value)}
          >
            {ORIGIN_DEST_OPTIONS.map((opt) => (
              <option key={opt.id} value={opt.id}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <fieldset className="rf-fieldset">
          <legend>Routing, Unknown-Data & Freshness Controls</legend>
          <div className="rf-check-row">
            <input
              id="rf-step-free"
              type="checkbox"
              checked={stepFreeRequired}
              onChange={(e) => setStepFreeRequired(e.target.checked)}
            />
            <label htmlFor="rf-step-free">
              Step-free route required (excludes stairs & UNKNOWN lift availability)
            </label>
          </div>
          <div className="rf-check-row">
            <input
              id="rf-avoid-crowded"
              type="checkbox"
              checked={avoidCrowdedZones}
              onChange={(e) => setAvoidCrowdedZones(e.target.checked)}
            />
            <label htmlFor="rf-avoid-crowded">Prefer lower station-zone crowd weights</label>
          </div>
          <div className="rf-check-row">
            <input
              id="rf-include-unknown"
              type="checkbox"
              checked={includeUnknownFixtures}
              onChange={(e) => setIncludeUnknownFixtures(e.target.checked)}
            />
            <label htmlFor="rf-include-unknown">
              Include S3 UNKNOWN zone capacity & UNKNOWN baseline fixtures
            </label>
          </div>
          <div className="rf-check-row">
            <input
              id="rf-stale-telemetry"
              type="checkbox"
              checked={simulateStaleTelemetry}
              onChange={(e) => setSimulateStaleTelemetry(e.target.checked)}
            />
            <label htmlFor="rf-stale-telemetry">
              Force stale service telemetry timestamp (&gt; 900s old &rarr; Alert Gate SUPPRESS)
            </label>
          </div>
        </fieldset>

        <div className="rf-form-group">
          <label htmlFor="rf-idem-key">
            Optional HTTP <code>Idempotency-Key</code> (alphanumeric/underscore, zero PII)
          </label>
          <input
            id="rf-idem-key"
            type="text"
            className="rf-input rf-mono"
            placeholder="e.g. demo_submission_01"
            value={idempotencyKey}
            onChange={(e) => setIdempotencyKey(e.target.value)}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
          />
        </div>

        {validationError && (
          <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockEnd: "0.75rem" }}>
            {validationError}
          </div>
        )}

        <div className="rf-row">
          <button
            type="submit"
            className="rf-btn rf-btn--primary"
            disabled={isSubmitting || !awsConfigured}
          >
            {isSubmitting ? "Submitting to AWS API..." : "Run Scenario via AWS Pipeline"}
          </button>
          {!awsConfigured && (
            <span className="rf-muted" style={{ fontSize: "0.84rem" }}>
              Set <code>VITE_RAILFROST_API_BASE_URL</code> to enable live AWS submissions.
            </span>
          )}
        </div>
      </form>
    </section>
  );
}
