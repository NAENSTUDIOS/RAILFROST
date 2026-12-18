import { useEffect, useId, useMemo, useRef, useState, type FormEvent } from "react";
import {
  DATASET_VERSION,
  ENGINE_BUNDLE_VERSION,
  type CreateScenarioRequest,
  type DisruptionSeverity,
} from "../api/contracts";
import {
  createInitialIdempotencyState,
  markIdempotencyConflict,
  markIdempotencySubmitted,
  rotateIdempotencyKeyManually,
  syncIdempotencyForPayload,
  type IdempotencyTrackerState,
} from "../state/idempotencyLifecycle";
import { SCENARIO_LAB_PRESETS } from "../state/scenarioState";

export interface ScenarioLabFormProps {
  awsConfigured: boolean;
  isAuthenticated: boolean;
  isUnauthorizedSession?: boolean;
  isSubmitting: boolean;
  idempotencyConflictTrigger?: number;
  onSubmit: (payload: CreateScenarioRequest, idempotencyKey: string) => Promise<"accepted" | "conflict" | "error">;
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

const OPAQUE_KEY_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$/;

export function ScenarioLabForm({
  awsConfigured,
  isAuthenticated,
  isUnauthorizedSession = false,
  isSubmitting,
  idempotencyConflictTrigger = 0,
  onSubmit,
}: ScenarioLabFormProps) {
  const formTitleId = useId();
  const delayInputId = useId();
  const delayErrorId = useId();
  const keyInputId = useId();
  const keyErrorId = useId();

  const delayInputRef = useRef<HTMLInputElement | null>(null);
  const keyInputRef = useRef<HTMLInputElement | null>(null);

  const [presetId, setPresetId] = useState<string>(SCENARIO_LAB_PRESETS[0]?.id ?? "");
  const [severity, setSeverity] = useState<DisruptionSeverity>("HIGH");
  const [seedDelayMinutes, setSeedDelayMinutes] = useState<string>("45");
  const [routeKey, setRouteKey] = useState<string>("PF1_TO_PF2");
  const [stepFreeRequired, setStepFreeRequired] = useState<boolean>(true);
  const [avoidCrowdedZones, setAvoidCrowdedZones] = useState<boolean>(true);
  const [includeUnknownFixtures, setIncludeUnknownFixtures] = useState<boolean>(true);
  const [simulateStaleTelemetry, setSimulateStaleTelemetry] = useState<boolean>(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [keyError, setKeyError] = useState<string | null>(null);

  const currentPayload = useMemo<CreateScenarioRequest>(() => {
    const numericDelay = Number(seedDelayMinutes);
    const route =
      ORIGIN_DEST_OPTIONS.find((opt) => opt.id === routeKey) ?? ORIGIN_DEST_OPTIONS[0];
    return {
      corridor_id: "DEMO-FOG-CORRIDOR-1",
      disruption: {
        disruption_type: "DENSE_WINTER_FOG",
        severity,
        seed_delay_minutes: Number.isFinite(numericDelay) ? numericDelay : -1,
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
  }, [
    avoidCrowdedZones,
    includeUnknownFixtures,
    routeKey,
    seedDelayMinutes,
    severity,
    simulateStaleTelemetry,
    stepFreeRequired,
  ]);

  const [idemState, setIdemState] = useState<IdempotencyTrackerState>(() =>
    createInitialIdempotencyState(currentPayload)
  );
  const [customKeyDraft, setCustomKeyDraft] = useState<string>("");

  // Rotate request key whenever scenario inputs diverge from prior fingerprint
  useEffect(() => {
    setIdemState((prev) => {
      const next = syncIdempotencyForPayload(prev, currentPayload);
      if (next !== prev) {
        setCustomKeyDraft("");
        setKeyError(null);
      }
      return next;
    });
  }, [currentPayload]);

  // Reflect external 409 conflict notification without auto-resubmitting
  useEffect(() => {
    if (idempotencyConflictTrigger > 0) {
      setIdemState((prev) => markIdempotencyConflict(prev));
    }
  }, [idempotencyConflictTrigger]);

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
    setKeyError(null);
  }

  function handleGenerateFreshKey() {
    setIdemState((prev) => rotateIdempotencyKeyManually(prev));
    setCustomKeyDraft("");
    setKeyError(null);
  }

  const effectiveIdempotencyKey = (customKeyDraft.trim() || idemState.activeKey).trim();

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const numericDelay = Number(seedDelayMinutes);
    if (!Number.isFinite(numericDelay) || numericDelay < 0 || numericDelay > 360) {
      setValidationError("Seed delay must be a number between 0 and 360 minutes.");
      delayInputRef.current?.focus();
      return;
    }
    if (!OPAQUE_KEY_RE.test(effectiveIdempotencyKey)) {
      setKeyError("Request key must be 2-64 alphanumeric, hyphen, or underscore characters.");
      keyInputRef.current?.focus();
      return;
    }
    setValidationError(null);
    setKeyError(null);

    const outcome = await onSubmit(currentPayload, effectiveIdempotencyKey);
    if (outcome === "accepted") {
      setIdemState((prev) =>
        markIdempotencySubmitted(prev, currentPayload, effectiveIdempotencyKey)
      );
    } else if (outcome === "conflict") {
      setIdemState((prev) => markIdempotencyConflict(prev));
    }
  }

  const isDelayInvalid = Boolean(validationError);
  const isKeyInvalid = Boolean(keyError);

  return (
    <section className="rf-card" aria-labelledby={formTitleId}>
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
        <h2 id={formTitleId} style={{ fontSize: "1.05rem", margin: 0 }}>
          Scenario Lab — Controlled Synthetic Inputs
        </h2>
        <span className="rf-badge rf-badge--warning">SYNTHETIC DATA</span>
      </div>

      <p className="rf-muted" style={{ marginBlockStart: 0, fontSize: "0.85rem" }}>
        Corridor <code>DEMO-FOG-CORRIDOR-1</code> ({DATASET_VERSION}, v{ENGINE_BUNDLE_VERSION}).
        Submits designated-operator <code>POST /v1/scenarios</code> requests; read-only corridor and
        station-zone lookups remain public.
      </p>

      {!isAuthenticated && (
        <div
          className={isUnauthorizedSession ? "rf-alert rf-alert--critical" : "rf-alert rf-alert--warning"}
          role="status"
          style={{ marginBlockEnd: "0.75rem" }}
        >
          {isUnauthorizedSession ? (
            <>
              <strong>Designated Operator Required:</strong> Non-operator or legacy SRP sessions are
              rejected on scenario submission. Sign out above and unlock with the designated Command
              Center Access Code.
            </>
          ) : (
            <>
              <strong>Sign-In Required:</strong> Unlock the Command Center with a designated
              operator access code above before running scenarios.
            </>
          )}
        </div>
      )}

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
            <label htmlFor={delayInputId}>Seed Delay at DEMO-STN-01 (minutes)</label>
            <input
              ref={delayInputRef}
              id={delayInputId}
              type="number"
              min={0}
              max={360}
              step={1}
              className="rf-input"
              aria-invalid={isDelayInvalid ? "true" : "false"}
              aria-describedby={isDelayInvalid ? delayErrorId : undefined}
              value={seedDelayMinutes}
              onChange={(e) => {
                setSeedDelayMinutes(e.target.value);
                setValidationError(null);
              }}
              required
            />
            {validationError && (
              <div id={delayErrorId} className="rf-field-error" role="alert">
                {validationError}
              </div>
            )}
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
          <legend>Routing, Unknown-Data &amp; Freshness Controls</legend>
          <div className="rf-check-row">
            <input
              id="rf-step-free"
              type="checkbox"
              checked={stepFreeRequired}
              onChange={(e) => setStepFreeRequired(e.target.checked)}
            />
            <label htmlFor="rf-step-free">
              Step-free route required (excludes stairs &amp; UNKNOWN lift availability)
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
              Include S3 UNKNOWN zone capacity &amp; UNKNOWN baseline fixtures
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
              Simulate outdated service telemetry (&gt; 15 min old)
            </label>
          </div>
        </fieldset>

        <details
          className="rf-details"
          style={{ marginBlockEnd: "0.85rem" }}
          open={idemState.conflictBlocked || isKeyInvalid}
        >
          <summary>Advanced Request &amp; Idempotency Key Options</summary>
          <div className="rf-details-body rf-stack" style={{ gap: "0.55rem" }}>
            <div className="rf-muted" style={{ fontSize: "0.82rem" }}>
              Active auto-key: <code>{effectiveIdempotencyKey}</code>. New or changed inputs
              automatically receive a new unique key; identical retries preserve their key.
            </div>
            <div className="rf-form-group" style={{ marginBlockEnd: 0 }}>
              <label htmlFor={keyInputId}>
                Optional Manual HTTP <code>Idempotency-Key</code> Override (auto-cleared on input
                changes)
              </label>
              <div className="rf-row">
                <input
                  ref={keyInputRef}
                  id={keyInputId}
                  type="text"
                  className="rf-input rf-mono"
                  style={{ flex: "1 1 220px" }}
                  placeholder={idemState.activeKey}
                  aria-invalid={isKeyInvalid ? "true" : "false"}
                  aria-describedby={isKeyInvalid ? keyErrorId : undefined}
                  value={customKeyDraft}
                  onChange={(e) => {
                    setCustomKeyDraft(e.target.value);
                    setKeyError(null);
                  }}
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
                <button
                  type="button"
                  className="rf-btn"
                  onClick={handleGenerateFreshKey}
                >
                  Generate Fresh Request Key
                </button>
              </div>
              {keyError && (
                <div id={keyErrorId} className="rf-field-error" role="alert">
                  {keyError}
                </div>
              )}
            </div>
          </div>
        </details>

        {idemState.conflictBlocked && (
          <div className="rf-alert rf-alert--warning" role="status" style={{ marginBlockEnd: "0.75rem" }}>
            <strong>Submission Paused:</strong> Generate a fresh request key before submitting
            changed scenario inputs.{" "}
            <button
              type="button"
              className="rf-btn"
              style={{ marginInlineStart: "0.5rem" }}
              onClick={handleGenerateFreshKey}
            >
              Generate Fresh Request Key
            </button>
          </div>
        )}

        <div className="rf-row">
          <button
            type="submit"
            className="rf-btn rf-btn--primary"
            disabled={isSubmitting || !awsConfigured}
          >
            {isSubmitting ? "Submitting Scenario..." : "Run Scenario via AWS Pipeline"}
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
