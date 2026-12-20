import { useCallback, useEffect, useState } from "react";
import type { RailfrostApiClient } from "../api/client";
import type { CognitoPassengerAuthClient, PassengerSession } from "../api/cognitoAuth";
import type {
  FogbridgeResultPayload,
  PassengerJourneySummary,
  PassengerSafeAdvisory,
  ScenarioStatusResponse,
} from "../api/contracts";
import { translateApiError, type TranslatedApiError } from "../api/errorMessages";
import { PassengerAuthCard } from "../components/PassengerAuthCard";
import { PassengerSchedulePanel } from "../components/PassengerSchedulePanel";
import {
  formatDelaySummaryForPassenger,
  formatMinutesText,
  formatPassengerTimeIst,
  humanizeNodeLabel,
  humanizePassengerPressure,
  humanizeServiceLabel,
  humanizeStationLabel,
  isMissingOrUnknown,
} from "../utils/formatting";

export interface PassengerMobilePageProps {
  scenario: ScenarioStatusResponse | null;
  isPolling: boolean;
  passengerError?: TranslatedApiError | null;
  isPreview?: boolean;
  apiClient?: RailfrostApiClient;
  passengerAuthClient?: CognitoPassengerAuthClient;
  passengerSession?: PassengerSession | null;
  onPassengerSessionChange?: (next: PassengerSession | null) => void;
  passengerAdvisoryOverride?: PassengerSafeAdvisory | null;
}

function getPassengerConnectionCopy(fogbridge: FogbridgeResultPayload): {
  tone: "safe" | "warning" | "critical" | "unknown";
  headline: string;
  guidance: string;
} {
  switch (fogbridge.risk_band) {
    case "SAFE":
      return {
        tone: "safe",
        headline: "Comfortable Connection Window",
        guidance: "Expected transfer margin meets standard minimum transfer allowance.",
      };
    case "TIGHT":
      return {
        tone: "warning",
        headline: "Tight Connection — Allow Minimal Stops",
        guidance:
          "Transfer time is tighter than usual. Head toward your connecting platform once confirmed.",
      };
    case "AT_RISK":
      return {
        tone: "critical",
        headline: "Connection At Risk of Being Missed",
        guidance:
          "Expected arrival leaves insufficient transfer margin for the scheduled connection. Check rebooking or onward alternatives with station staff.",
      };
    default:
      return {
        tone: "unknown",
        headline: "Connection Status Unavailable",
        guidance:
          "Onward connection timing could not be confirmed from available corridor schedules.",
      };
  }
}

function getAdvisoryTransferTone(transferStatus: string): "safe" | "warning" | "critical" | "unknown" {
  switch (transferStatus.toUpperCase()) {
    case "SAFE":
      return "safe";
    case "TIGHT":
      return "warning";
    case "AT_RISK":
      return "critical";
    default:
      return "unknown";
  }
}

function formatPassengerCorridorLabel(labelOrId: string | undefined): string {
  const clean = (labelOrId ?? "").trim();
  if (!clean || clean.toUpperCase().startsWith("DEMO-")) {
    return "Winter Fog Rail Corridor";
  }
  return clean;
}

function resolveCanonicalAccessibility(advisory: PassengerSafeAdvisory): {
  state: "STEP_FREE_VERIFIED" | "UNAVAILABLE" | "STALE" | "CONFLICTED" | "NO_KNOWN_STEP_FREE_ROUTE" | "UNKNOWN";
  tone: "safe" | "warning" | "critical" | "unknown";
  badgeLabel: string;
} {
  const raw = String(advisory.accessibility_state ?? advisory.accessible_route_status ?? "UNKNOWN").toUpperCase();
  if (advisory.freshness_status === "STALE" || raw === "STALE") {
    return { state: "STALE", tone: "warning", badgeLabel: "Outdated Feed" };
  }
  if (raw === "CONFLICTED") {
    return { state: "CONFLICTED", tone: "critical", badgeLabel: "Conflicting Reports" };
  }
  // Never promote a generic ROUTE_FOUND to STEP_FREE_VERIFIED without explicit FRESH verification
  if (advisory.freshness_status === "FRESH" && raw === "STEP_FREE_VERIFIED") {
    return { state: "STEP_FREE_VERIFIED", tone: "safe", badgeLabel: "Step-Free Path Verified" };
  }
  if (raw === "UNAVAILABLE") {
    return { state: "UNAVAILABLE", tone: "critical", badgeLabel: "Facility Unavailable" };
  }
  if (raw === "NO_KNOWN_STEP_FREE_ROUTE") {
    return { state: "NO_KNOWN_STEP_FREE_ROUTE", tone: "warning", badgeLabel: "No Verified Step-Free Route" };
  }
  return { state: "UNKNOWN", tone: "unknown", badgeLabel: "Accessibility Unconfirmed" };
}

function SafeCorridorAdvisoryCard({
  advisory,
  corridorLabel,
  stepFreeRequired,
  avoidCrowdedZones,
}: {
  advisory: PassengerSafeAdvisory;
  corridorLabel?: string;
  stepFreeRequired?: boolean;
  avoidCrowdedZones?: boolean;
}) {
  const isStale = advisory.freshness_status === "STALE" || Boolean(advisory.stale_warning);
  const transferTone = getAdvisoryTransferTone(advisory.transfer_status);
  const acc = resolveCanonicalAccessibility(advisory);
  const stepFreeOk = acc.state === "STEP_FREE_VERIFIED";
  const areaCrowdList = advisory.platform_crowding ?? [];
  const verifiedSteps = stepFreeOk ? advisory.verified_path_steps ?? [] : [];

  return (
    <div className="rf-stack" aria-label="Passenger Corridor Advisory">
      <section className={`rf-card rf-state-card rf-state-card--${isStale ? "warning" : transferTone}`}>
        <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.4rem" }}>
          <h2 className="rf-card-title" style={{ margin: 0 }}>
            {isMissingOrUnknown(advisory.passenger_guidance_headline)
              ? "Corridor Update"
              : advisory.passenger_guidance_headline}
          </h2>
          <span className={`rf-pill rf-pill--${isStale ? "warning" : transferTone}`}>
            {advisory.passenger_information_allowed ? "Active Guidance" : "Station Check Advised"}
          </span>
        </div>
        <p style={{ margin: "0 0 0.45rem", fontSize: "0.92rem" }}>
          {advisory.passenger_guidance_detail}
        </p>
        <p className="rf-muted" style={{ margin: 0, fontSize: "0.8rem" }}>
          General Corridor Advisory · {formatPassengerCorridorLabel(corridorLabel)} · Updated{" "}
          {formatPassengerTimeIst(advisory.occurred_at)}
        </p>
      </section>

      {typeof stepFreeRequired === "boolean" && (
        <section className="rf-card rf-card--compact" aria-label="Personalized Journey Preferences">
          <strong style={{ fontSize: "0.85rem" }}>Personalized Guidance Preferences:</strong>{" "}
          <span className="rf-muted" style={{ fontSize: "0.84rem" }}>
            {stepFreeRequired ? "Step-free access required" : "Standard station routing"} ·{" "}
            {avoidCrowdedZones ? "Less-crowded paths preferred" : "Any open concourse"}
          </span>
        </section>
      )}

      {advisory.stale_warning && (
        <div className="rf-alert rf-alert--warning" role="status">
          <strong>Live Timing Caution:</strong> {advisory.stale_warning}
        </div>
      )}

      {!isStale && advisory.service_updates.length > 0 && (
        <section className="rf-card" aria-label="Corridor Train Updates">
          <h3 className="rf-card-subtitle">Corridor Service Estimates</h3>
          <ul className="rf-leg-list">
            {advisory.service_updates.map((svc, idx) => (
              <li key={svc.service_label ?? svc.service_id ?? idx} className="rf-leg-row">
                <span>
                  <strong>{svc.service_label ?? humanizeServiceLabel(svc.service_id)}</strong>
                  {svc.service_name && !svc.service_label ? ` (${svc.service_name})` : ""}
                </span>
                <span className="rf-pill rf-pill--warning">
                  {formatDelaySummaryForPassenger(svc.predicted_hub_delay_minutes)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="rf-card" aria-label="Transfer and Station Conditions">
        <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.45rem" }}>
          <h3 className="rf-card-subtitle" style={{ margin: 0 }}>
            Interchange Connection &amp; Accessibility
          </h3>
          <span className={`rf-pill rf-pill--${acc.tone}`}>
            {acc.badgeLabel}
          </span>
        </div>
        <p style={{ margin: "0 0 0.5rem", fontSize: "0.9rem" }}>{advisory.transfer_explanation}</p>
        <p style={{ margin: "0 0 0.5rem", fontSize: "0.88rem" }}>
          <strong>Accessibility:</strong> {advisory.accessible_route_explanation}
        </p>
        {verifiedSteps.length > 0 && (
          <ol className="rf-timeline" aria-label="Verified step-free route timeline" style={{ marginBlockEnd: "0.55rem" }}>
            {verifiedSteps.map((step, idx) => (
              <li key={`${step.from_label}-${idx}`} className="rf-timeline-step">
                <span className="rf-timeline-dot rf-timeline-dot--safe" aria-hidden="true" />
                <div style={{ fontSize: "0.86rem" }}>
                  <strong>{step.from_label}</strong> &rarr; <strong>{step.to_label}</strong>
                  {typeof step.walk_minutes === "number" ? ` (${step.walk_minutes} min)` : ""}
                </div>
              </li>
            ))}
          </ol>
        )}
        {advisory.crowding_summary ? (
          <p className="rf-muted" style={{ margin: 0, fontSize: "0.84rem" }}>
            {advisory.crowding_summary}
          </p>
        ) : areaCrowdList.length > 0 ? (
          <div className="rf-row" style={{ gap: "0.45rem", flexWrap: "wrap" }}>
            {areaCrowdList.map((pf, idx) => (
              <span key={`${pf.area_label ?? "area"}-${idx}`} className="rf-pill rf-pill--neutral">
                {pf.area_label ? `${pf.area_label}: ` : ""}
                {pf.crowding_label || humanizePassengerPressure(pf.pressure_band)}
              </span>
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}

export function PassengerMobilePage({
  scenario,
  isPolling,
  passengerError = null,
  isPreview = false,
  apiClient,
  passengerAuthClient,
  passengerSession = null,
  onPassengerSessionChange,
  passengerAdvisoryOverride = null,
}: PassengerMobilePageProps) {
  const [notifications, setNotifications] = useState<Array<Record<string, unknown>>>([]);
  const [notifLoading, setNotifLoading] = useState(false);
  const [notifStatus, setNotifStatus] = useState<string | null>(null);
  const [facStationId, setFacStationId] = useState("DEMO-STN-03");
  const [stationFacilities, setStationFacilities] = useState<Record<string, unknown> | null>(null);
  const [facLoading, setFacLoading] = useState(false);
  const [facError, setFacError] = useState<string | null>(null);

  const apiBaseUrl = (
    import.meta.env.VITE_API_BASE_URL || "https://zz4srbb37j.execute-api.ap-south-1.amazonaws.com"
  ).replace(/\/$/, "");

  const loadPassengerNotifications = useCallback(async () => {
    const token = passengerSession?.idToken;
    if (!token) {
      setNotifStatus("Sign in to your passenger account to load personalized journey alerts.");
      return;
    }
    setNotifLoading(true);
    setNotifStatus(null);
    try {
      const res = await fetch(`${apiBaseUrl}/v1/passenger/notifications`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error(`Status ${res.status}`);
      const data = (await res.json()) as { notifications?: Array<Record<string, unknown>> };
      const items = Array.isArray(data.notifications) ? data.notifications : [];
      setNotifications(items);
      if (items.length === 0) {
        setNotifStatus("No active disruption alerts for your saved journeys right now.");
      }
    } catch {
      setNotifStatus("Unable to refresh alerts right now. Please try again shortly.");
    } finally {
      setNotifLoading(false);
    }
  }, [apiBaseUrl, passengerSession]);

  const loadStationFacilities = useCallback(async (stationId: string) => {
    setFacStationId(stationId);
    setFacLoading(true);
    setFacError(null);
    try {
      const res = await fetch(`${apiBaseUrl}/v1/stations/${encodeURIComponent(stationId)}/facilities`);
      if (!res.ok) throw new Error(`Status ${res.status}`);
      const data = (await res.json()) as Record<string, unknown>;
      setStationFacilities(data);
    } catch {
      setFacError("Station facility status is temporarily unavailable.");
    } finally {
      setFacLoading(false);
    }
  }, [apiBaseUrl]);

  const [joinedJourneys, setJoinedJourneys] = useState<PassengerJourneySummary[]>([]);
  const [journeyError, setJourneyError] = useState<TranslatedApiError | null>(null);
  const [passengerSection, setPassengerSection] = useState<"journeys" | "history" | "help" | "search">("journeys");

  const loadPassengerJourneys = useCallback(async () => {
    if (!apiClient || !passengerSession?.idToken) return;
    const res = await apiClient.listPassengerJourneys(passengerSession.idToken);
    setJoinedJourneys((prev) => {
      const prevById = new Map(prev.map((p) => [p.run_id, p]));
      return (res.journeys ?? []).map((incoming) => {
        const existing = prevById.get(incoming.run_id);
        if (
          existing &&
          typeof existing.state_version === "number" &&
          typeof incoming.state_version === "number" &&
          incoming.state_version < existing.state_version
        ) {
          return existing;
        }
        return incoming;
      });
    });
  }, [apiClient, passengerSession?.idToken]);

  useEffect(() => {
    if (!isPreview && passengerSession?.hasPassengerRole && apiClient?.isConfigured()) {
      void loadPassengerJourneys().catch((err) => setJourneyError(translateApiError(err)));
    } else if (!passengerSession) {
      setJoinedJourneys([]);
    }
  }, [isPreview, passengerSession, apiClient, loadPassengerJourneys]);

  const hasRunningJoinedRun = joinedJourneys.some((j) => j.state === "RUNNING");
  useEffect(() => {
    if (!hasRunningJoinedRun || !apiClient?.isConfigured() || !passengerSession?.idToken) {
      return;
    }
    const timer = setInterval(() => {
      void loadPassengerJourneys().catch(() => undefined);
    }, 5000);
    return () => clearInterval(timer);
  }, [hasRunningJoinedRun, apiClient, passengerSession?.idToken, loadPassengerJourneys]);

  const bundle = scenario?.bundle ?? null;
  const fogcastEngine = bundle?.engines.fogcast;
  const fogbridgeEngine = bundle?.engines.fogbridge;
  const journeyguardEngine = bundle?.engines.journeyguard;
  const alertGateEngine = bundle?.engines.alert_gate;

  const fogcast = fogcastEngine?.result;
  const fogbridge = fogbridgeEngine?.result;
  const journeyguard = journeyguardEngine?.result;
  const alertGate = alertGateEngine?.result;

  const overallFreshness =
    alertGate?.overall_freshness_status ?? scenario?.provenance.freshness_status ?? "UNKNOWN";
  const isStaleOrSuppressed =
    overallFreshness === "STALE" ||
    alertGate?.decision === "SUPPRESS" ||
    fogcastEngine?.freshness_status === "STALE";
  const isScheduleSufficientlyFresh =
    !isStaleOrSuppressed &&
    fogcastEngine?.freshness_status === "FRESH" &&
    fogcastEngine?.status === "OK";
  const canShowConnectionEstimate =
    !isStaleOrSuppressed &&
    Boolean(alertGate?.connection_notice.included) &&
    fogbridgeEngine?.freshness_status === "FRESH" &&
    Boolean(fogbridge);

  const hasVerifiedRoute =
    !isStaleOrSuppressed &&
    Boolean(alertGate?.route_guidance.included) &&
    (alertGate?.route_guidance.steps.length ?? 0) > 0;

  const isInProgress =
    scenario !== null &&
    (scenario.state === "ACCEPTED" ||
      scenario.state === "PROCESSING" ||
      scenario.state === "RETRY_PENDING");

  const nextSteps: string[] = [];
  if (isStaleOrSuppressed) {
    nextSteps.push(
      "Check physical station departure boards for confirmed train timings before heading to a platform."
    );
    nextSteps.push("Speak with station customer staff if you need onward travel options.");
  } else if (scenario?.state === "COMPLETE" && alertGate) {
    if (!canShowConnectionEstimate || fogbridge?.risk_band === "AT_RISK") {
      nextSteps.push(
        "Confirm your connecting train departure and onward options with station staff before boarding."
      );
    } else if (fogbridge?.risk_band === "TIGHT") {
      nextSteps.push("Proceed directly toward your connecting platform after checking display screens.");
    }
    if (!hasVerifiedRoute && journeyguard?.step_free_required) {
      nextSteps.push(
        "Do not assume lift access is active. Ask staff at the Main Concourse Help Point for step-free assistance."
      );
    } else if (hasVerifiedRoute) {
      nextSteps.push("Follow the verified step-free path shown below and allow extra time during fog.");
    }
    if (alertGate.crowd_advisory.included === false || overallFreshness === "UNKNOWN") {
      nextSteps.push(
        "Some waiting-area capacity or timing data is unavailable; watch local platform guidance."
      );
    }
  }
  if (nextSteps.length === 0 && scenario?.state === "COMPLETE") {
    nextSteps.push("Check platform indicators at the station prior to departure.");
  }

  return (
    <div className="rf-mobile-frame rf-stack" aria-label="Passenger Mobile Advisory Experience">
      <div className="rf-passenger-disclosure">
        Synthetic demonstration corridor · Simulated schedules and station statuses (not live
        railway feeds).
      </div>

      {!isPreview && passengerError && (
        <div className="rf-alert rf-alert--critical" role="alert">
          <strong>{passengerError.title}:</strong> {passengerError.passengerMessage}
        </div>
      )}

      {!isPreview && passengerAuthClient && onPassengerSessionChange && (
        <PassengerAuthCard
          authClient={passengerAuthClient}
          session={passengerSession}
          onSessionChange={onPassengerSessionChange}
        />
      )}

      {!isPreview && passengerSession?.hasPassengerRole && apiClient && (
        <section className="rf-card" aria-label="My Isolated Passenger Journeys">
          <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.55rem" }}>
            <h2 className="rf-card-title" style={{ margin: 0 }}>
              My Corridor Journeys
            </h2>
            <button
              type="button"
              className="rf-btn"
              disabled={!apiClient.isConfigured()}
              onClick={() => void loadPassengerJourneys().catch((err) => setJourneyError(translateApiError(err)))}
            >
              Refresh Journeys
            </button>
          </div>

          <div className="rf-subnav" role="tablist" aria-label="Passenger portal sections" style={{ marginBlockEnd: "0.75rem" }}>
            <button
              type="button"
              role="tab"
              aria-selected={passengerSection === "journeys"}
              className={`rf-btn ${passengerSection === "journeys" ? "rf-btn--active" : ""}`}
              onClick={() => setPassengerSection("journeys")}
            >
              My Journeys
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={passengerSection === "search"}
              className={`rf-btn ${passengerSection === "search" ? "rf-btn--active" : ""}`}
              onClick={() => setPassengerSection("search")}
            >
              Service Search
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={passengerSection === "history"}
              className={`rf-btn ${passengerSection === "history" ? "rf-btn--active" : ""}`}
              onClick={() => setPassengerSection("history")}
            >
              Journey History
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={passengerSection === "help"}
              className={`rf-btn ${passengerSection === "help" ? "rf-btn--active" : ""}`}
              onClick={() => setPassengerSection("help")}
            >
              Help &amp; Preferences
            </button>
          </div>

          {journeyError && (
            <div className="rf-alert rf-alert--warning" role="alert" style={{ marginBlockEnd: "0.65rem" }}>
              <strong>{journeyError.title}:</strong> {journeyError.passengerMessage}
            </div>
          )}

          <div
            className="rf-card rf-state-card rf-state-card--neutral"
            role="status"
            aria-label="Journey selection availability"
            style={{ marginBlockEnd: "0.85rem" }}
          >
            <strong>Journey selection is currently unavailable</strong>
            <p className="rf-muted" style={{ margin: "0.35rem 0 0", fontSize: "0.88rem" }}>
              An authorised railway timetable source is not connected yet. Existing journeys
              linked to your passenger account remain viewable. No live train status or
              selectable services are being claimed.
            </p>
          </div>

          {passengerSection === "journeys" && (
            <>
              {joinedJourneys.length === 0 ? (
                <div className="rf-empty-state">
                  <p className="rf-muted" style={{ margin: 0, fontSize: "0.88rem" }}>
                    No passenger journeys are currently linked to your account. Journey selection
                    remains unavailable until an authorised railway timetable source is connected.
                  </p>
                </div>
              ) : (
                <div className="rf-stack" style={{ gap: "0.85rem" }}>
                  {joinedJourneys.map((j) =>
                    j.passenger_advisory ? (
                      <SafeCorridorAdvisoryCard
                        key={j.run_id}
                        advisory={j.passenger_advisory}
                        corridorLabel={j.corridor_label ?? j.corridor_id}
                        stepFreeRequired={j.step_free_required}
                        avoidCrowdedZones={j.avoid_crowded_zones}
                      />
                    ) : (
                      <div key={j.run_id} className="rf-card rf-state-card rf-state-card--pending">
                        <strong>{formatPassengerCorridorLabel(j.corridor_label ?? j.corridor_id)} Update Pending</strong>
                        <p className="rf-muted" style={{ margin: "0.25rem 0 0", fontSize: "0.86rem" }}>
                          Preparing verified corridor timing and accessibility details. Updates will
                          appear here shortly.
                        </p>
                      </div>
                    )
                  )}
                </div>
              )}
            </>
          )}

          {passengerSection === "search" && passengerSession && (
            <PassengerSchedulePanel
              apiClient={apiClient}
              passengerSession={passengerSession}
            />
          )}

          {passengerSection === "history" && (
            <div className="rf-stack" style={{ gap: "0.55rem" }}>
              {joinedJourneys.filter((j) => j.state === "COMPLETED" || j.state === "ABORTED").length === 0 ? (
                <div className="rf-empty-state">
                  <p className="rf-muted" style={{ margin: 0, fontSize: "0.88rem" }}>
                    No completed past journeys recorded yet.
                  </p>
                </div>
              ) : (
                <ul className="rf-clean-list">
                  {joinedJourneys
                    .filter((j) => j.state === "COMPLETED" || j.state === "ABORTED")
                    .map((j) => (
                      <li key={j.run_id} className="rf-list-row">
                        <div>
                          <strong>{formatPassengerCorridorLabel(j.corridor_label ?? j.corridor_id)}</strong>
                          <div className="rf-muted" style={{ fontSize: "0.8rem" }}>
                            Updated {formatPassengerTimeIst(j.updated_at)}
                          </div>
                        </div>
                        <span className="rf-pill rf-pill--neutral">{j.state}</span>
                      </li>
                    ))}
                </ul>
              )}
            </div>
          )}

          {passengerSection === "help" && (
            <div className="rf-stack" style={{ gap: "0.65rem" }}>
              <div className="rf-card rf-card--compact">
                <strong>Station Accessibility Support:</strong> If step-free lift availability is
                marked unconfirmed or unavailable, please speak with staff at the Main Concourse Help
                Point before proceeding to platforms.
              </div>
              <div className="rf-card rf-card--compact">
                <strong>Travel Preferences:</strong>{" "}
                Accessibility and crowding preferences will be available when an authorised
                railway timetable source supports passenger journey selection.
              </div>
            </div>
          )}
        </section>
      )}

      {passengerAdvisoryOverride && !scenario && (
        <SafeCorridorAdvisoryCard advisory={passengerAdvisoryOverride} />
      )}

      {!scenario && !passengerAdvisoryOverride && joinedJourneys.length === 0 && (
        <section className="rf-card rf-state-card rf-state-card--neutral">
          <h2 className="rf-card-title">Your Journey Status</h2>
          <p className="rf-muted" style={{ margin: 0, fontSize: "0.92rem" }}>
            {isPreview
              ? "No active journey advisory is open in this preview. Submit a scenario in the adjacent operator workspace to preview passenger guidance."
              : "No journey advisory is currently linked to your account. Journey selection is unavailable until an authorised railway timetable source is connected."}
          </p>
        </section>
      )}

      {scenario && isInProgress && (
        <section
          className="rf-card rf-state-card rf-state-card--pending"
          role="status"
          aria-live="polite"
        >
          <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.4rem" }}>
            <h2 className="rf-card-title" style={{ margin: 0 }}>
              Checking Journey Updates
            </h2>
            <span className="rf-pill rf-pill--cyan">Updating</span>
          </div>
          <p style={{ margin: 0, fontSize: "0.92rem" }}>
            {isPolling
              ? "Reviewing corridor delays, transfer times, and accessible station paths. Your summary will appear here as soon as checks finish."
              : "Corridor updates are still being prepared. Refresh shortly or check station screens."}
          </p>
        </section>
      )}

      {scenario && scenario.state === "FAILED" && (
        <section className="rf-card rf-state-card rf-state-card--critical" role="alert">
          <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.4rem" }}>
            <h2 className="rf-card-title" style={{ margin: 0 }}>
              Live Updates Temporarily Unavailable
            </h2>
            <span className="rf-pill rf-pill--critical">Unavailable</span>
          </div>
          <p style={{ margin: 0, fontSize: "0.92rem" }}>
            Automated journey guidance could not be completed for this corridor right now. Follow
            station announcements and speak with station staff for assistance.
          </p>
        </section>
      )}

      {scenario && scenario.state === "COMPLETE" && alertGate && (
        <>
          {/* 1. Primary Journey Status */}
          <section
            className={`rf-card rf-state-card ${
              isStaleOrSuppressed
                ? "rf-state-card--critical"
                : alertGate.decision === "PASSENGER_INFO" && overallFreshness === "FRESH"
                  ? "rf-state-card--safe"
                  : "rf-state-card--warning"
            }`}
            aria-label="Journey Status"
          >
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.45rem" }}>
              <h2 className="rf-card-title" style={{ margin: 0 }}>
                Journey Status
              </h2>
              <span
                className={`rf-pill ${
                  isStaleOrSuppressed
                    ? "rf-pill--critical"
                    : alertGate.decision === "PASSENGER_INFO" && overallFreshness === "FRESH"
                      ? "rf-pill--safe"
                      : "rf-pill--warning"
                }`}
              >
                {isStaleOrSuppressed
                  ? "Guidance Withheld"
                  : alertGate.decision === "PASSENGER_INFO" && overallFreshness === "FRESH"
                    ? "Advisory Ready"
                    : "Confirm at Station"}
              </span>
            </div>

            {isStaleOrSuppressed ? (
              <p style={{ margin: 0, fontSize: "0.92rem" }}>
                <strong>Outdated timetable data:</strong> Corridor timing sources have expired or
                conflict. Predicted arrival windows, transfer margins, and automated route prompts are
                withheld so you are not shown unreliable information.
              </p>
            ) : overallFreshness === "UNKNOWN" || alertGate.decision === "REVIEW_REQUIRED" || alertGate.decision === "UNKNOWN" ? (
              <p style={{ margin: 0, fontSize: "0.92rem" }}>
                <strong>Partial information available:</strong> Some station facility or timing data
                could not be confirmed. Only verified details are shown below; confirm onward steps
                with station staff.
              </p>
            ) : (
              <p style={{ margin: 0, fontSize: "0.92rem" }}>
                <strong>Corridor weather advisory active:</strong> Review your connection window and
                verified station path below before proceeding.
              </p>
            )}
          </section>

          {/* 2. Transfer Connection Assessment */}
          <section className="rf-card" aria-label="Transfer Connection Assessment">
            <h3 className="rf-card-subtitle">Transfer Connection</h3>
            {canShowConnectionEstimate && fogbridge ? (
              (() => {
                const copy = getPassengerConnectionCopy(fogbridge);
                return (
                  <div className="rf-stack" style={{ gap: "0.5rem" }}>
                    <div className="rf-row" style={{ justifyContent: "space-between" }}>
                      <strong>{copy.headline}</strong>
                      <span className={`rf-pill rf-pill--${copy.tone}`}>
                        {fogbridge.risk_band === "SAFE"
                          ? "Safe Margin"
                          : fogbridge.risk_band === "TIGHT"
                            ? "Tight"
                            : fogbridge.risk_band === "AT_RISK"
                              ? "At Risk"
                              : "Unavailable"}
                      </span>
                    </div>
                    <p className="rf-muted" style={{ margin: 0, fontSize: "0.88rem" }}>
                      {copy.guidance}
                    </p>
                    <dl className="rf-kv-list">
                      <div>
                        <dt>Estimated Arrival</dt>
                        <dd>{formatPassengerTimeIst(fogbridge.predicted_arrival_utc)}</dd>
                      </div>
                      <div>
                        <dt>Onward Departure</dt>
                        <dd>{formatPassengerTimeIst(fogbridge.connecting_departure_utc)}</dd>
                      </div>
                      <div>
                        <dt>Transfer Window</dt>
                        <dd>{formatMinutesText(fogbridge.remaining_transfer_minutes)}</dd>
                      </div>
                      <div>
                        <dt>Minimum Recommended</dt>
                        <dd>{formatMinutesText(fogbridge.minimum_transfer_minutes)}</dd>
                      </div>
                    </dl>
                  </div>
                );
              })()
            ) : (
              <div className="rf-alert rf-alert--warning" role="status">
                <strong>Connection timing unconfirmed:</strong>{" "}
                {isStaleOrSuppressed
                  ? "Timing estimates are unavailable due to outdated timetable sources."
                  : "Onward transfer buffer cannot be confirmed with unverified corridor telemetry. Check station boards for live departure updates."}
              </div>
            )}
          </section>

          {/* 3. Train Delay Summary (Only when sufficiently fresh & not withheld) */}
          <section className="rf-card" aria-label="Delay Information">
            <h3 className="rf-card-subtitle">Expected Service Delays</h3>
            {isScheduleSufficientlyFresh && fogcast && fogcast.leg_estimates.length > 0 ? (
              <ul className="rf-clean-list">
                {fogcast.leg_estimates.slice(0, 3).map((leg) => (
                  <li key={`${leg.service_id}-${leg.leg_index}`} className="rf-list-row">
                    <div>
                      <strong>
                        {humanizeServiceLabel(leg.service_id)}:{" "}
                        {humanizeStationLabel(leg.from_station_id)} &rarr;{" "}
                        {humanizeStationLabel(leg.to_station_id)}
                      </strong>
                      <div className="rf-muted" style={{ fontSize: "0.84rem" }}>
                        Estimated arrival: <strong>{formatPassengerTimeIst(leg.predicted_arrival_utc)}</strong>{" "}
                        (Scheduled {formatPassengerTimeIst(leg.scheduled_arrival_utc)})
                      </div>
                    </div>
                    <span className="rf-pill rf-pill--warning">
                      {formatDelaySummaryForPassenger(leg.estimated_delay_minutes)}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="rf-muted" style={{ margin: 0, fontSize: "0.9rem" }}>
                Confirmed delay and arrival estimates are currently unavailable because schedule data
                is outdated or not yet verified. Follow official station announcements.
              </p>
            )}
          </section>

          {/* 4. Verified Accessibility & Station Wayfinding */}
          <section className="rf-card" aria-label="Verified Station Accessibility">
            <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.45rem" }}>
              <h3 className="rf-card-subtitle" style={{ margin: 0 }}>
                Station Accessibility &amp; Path
              </h3>
              <span className={`rf-pill ${hasVerifiedRoute ? "rf-pill--safe" : "rf-pill--warning"}`}>
                {hasVerifiedRoute ? "Verified Route" : "Unverified Access"}
              </span>
            </div>

            {hasVerifiedRoute ? (
              <div className="rf-stack" style={{ gap: "0.45rem" }}>
                <p style={{ margin: 0, fontSize: "0.9rem" }}>
                  Verified{" "}
                  {alertGate.route_guidance.step_free_required ? "step-free" : "station"} route from{" "}
                  <strong>{humanizeNodeLabel(journeyguard?.origin_node_id)}</strong> to{" "}
                  <strong>{humanizeNodeLabel(journeyguard?.destination_node_id)}</strong>
                  {typeof journeyguard?.total_walk_minutes === "number" &&
                  Number.isFinite(journeyguard.total_walk_minutes)
                    ? ` (approx. ${journeyguard.total_walk_minutes} min walk)`
                    : ""}
                  :
                </p>
                <ol className="rf-step-list">
                  {alertGate.route_guidance.steps.map((step, index) => (
                    <li key={`${step.edge_id}-${index}`}>
                      <span>
                        {humanizeNodeLabel(step.from_node)} &rarr; {humanizeNodeLabel(step.to_node)}
                      </span>
                      <span className="rf-muted" style={{ fontSize: "0.84rem" }}>
                        {" "}
                        ({formatMinutesText(step.walk_minutes, { fallback: "short walk" })} ·{" "}
                        {humanizePassengerPressure(step.target_pressure_band)})
                      </span>
                    </li>
                  ))}
                </ol>
              </div>
            ) : (
              <div className="rf-alert rf-alert--warning">
                <strong>No verified step-free route available:</strong> Lift or facility
                availability along this station path is currently unknown or unavailable. No
                alternative stairs route is suggested when step-free access is required — please check
                with station assistance staff at an attended help point.
              </div>
            )}

            {alertGate.crowd_advisory.included && !isStaleOrSuppressed && overallFreshness === "FRESH" ? (
              <p className="rf-muted" style={{ marginBlockEnd: 0, marginBlockStart: "0.6rem", fontSize: "0.85rem" }}>
                Station crowding note: {alertGate.crowd_advisory.summary}
              </p>
            ) : (
              <p className="rf-muted" style={{ marginBlockEnd: 0, marginBlockStart: "0.6rem", fontSize: "0.85rem" }}>
                Crowding estimates for one or more station areas are currently unavailable.
              </p>
            )}
          </section>

          {/* 5. Understandable Next Steps */}
          <section className="rf-card rf-state-card rf-state-card--neutral" aria-label="Recommended Next Steps">
            <h3 className="rf-card-subtitle">What To Do Next</h3>
            <ul className="rf-bullet-list">
              {nextSteps.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          </section>
        </>
      )}

      {/* Stage 9: Passenger Notifications & Station Facilities */}
      {!isPreview && (
        <>
          <section id="rf-pax-alerts" className="rf-card" aria-label="Live Passenger Notifications">
            <div className="rf-row" style={{ justifyContent: "space-between", alignItems: "center", marginBlockEnd: "0.5rem" }}>
              <h3 className="rf-card-subtitle" style={{ margin: 0 }}>
                Journey Alerts &amp; Notifications
              </h3>
              <button
                type="button"
                className="rf-btn"
                disabled={notifLoading}
                onClick={() => void loadPassengerNotifications()}
              >
                {notifLoading ? "Checking Alerts..." : "Refresh Alerts"}
              </button>
            </div>
            {notifStatus && <p className="rf-muted" style={{ margin: 0, fontSize: "0.88rem" }}>{notifStatus}</p>}
            {notifications.length > 0 && (
              <ul className="rf-bullet-list" style={{ marginBlockStart: "0.5rem" }}>
                {notifications.map((n, idx) => (
                  <li key={String(n.notification_id ?? idx)}>
                    <strong>{String(n.title ?? n.alert_type ?? "Journey Update")}:</strong>{" "}
                    {String(n.message ?? n.summary ?? "Check platform boards for updates.")}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section id="rf-pax-stations" className="rf-card" aria-label="Station Facilities and Step-Free Access">
            <h3 className="rf-card-subtitle" style={{ marginTop: 0 }}>
              Station Facilities &amp; Step-Free Access
            </h3>
            <p className="rf-muted" style={{ fontSize: "0.86rem", marginTop: 0 }}>
              Check lift, escalator, ramp, and waiting-area status before you arrive at the station.
            </p>
            <div className="rf-row" style={{ gap: "0.45rem", marginBlockEnd: "0.65rem" }}>
              {["DEMO-STN-03"].map((st) => (
                <button
                  key={st}
                  type="button"
                  className={`rf-btn ${facStationId === st && stationFacilities ? "rf-btn--active" : ""}`}
                  onClick={() => void loadStationFacilities(st)}
                >
                  Check {st}
                </button>
              ))}
            </div>
            {facLoading && <p className="rf-muted">Checking station facilities...</p>}
            {facError && <p role="alert">{facError}</p>}
            {stationFacilities && (
              <div className="rf-stack" style={{ gap: "0.5rem" }}>
                <div className="rf-alert rf-alert--safe" role="status">
                  <strong>{facStationId} Facilities Loaded:</strong>{" "}
                  {Array.isArray(stationFacilities.facilities)
                    ? `${stationFacilities.facilities.length} facility records available.`
                    : "Station accessibility details updated."}
                </div>
                {Array.isArray(stationFacilities.facilities) && (
                  <div className="rf-facility-grid">
                    {(stationFacilities.facilities as Array<Record<string, unknown>>).map((fac, idx) => {
                      const fStatus = String(fac.status ?? "UNKNOWN").toUpperCase();
                      const isStepFree = Boolean(fac.step_free);
                      return (
                        <div key={String(fac.facility_id ?? idx)} className="rf-facility-tile">
                          <strong style={{ fontSize: "0.86rem" }}>{String(fac.facility_id ?? idx)}</strong>
                          <span className="rf-muted" style={{ fontSize: "0.78rem", textTransform: "capitalize" }}>
                            {String(fac.type ?? "facility").replace("_", " ")} · Status: {fStatus}
                          </span>
                          <span style={{ fontSize: "0.78rem", fontWeight: 600, color: isStepFree ? "var(--rf-status-safe)" : "var(--rf-status-warning)" }}>
                            {isStepFree ? "Step-Free Verified" : "Not Step-Free / Unverified"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </section>

          <section id="rf-pax-help" className="rf-card" aria-label="Help and Status Guide">
            <h3 className="rf-card-subtitle" style={{ marginTop: 0 }}>
              Help, Synthetic Disclosure &amp; Status Guide
            </h3>
            <p className="rf-muted" style={{ fontSize: "0.86rem", marginTop: 0 }}>
              RAILFROST is a synthetic railway simulation and decision-support companion. Schedules, disruptions, and station facilities are synthetic and are not live railway operations.
            </p>
            <ul className="rf-bullet-list" style={{ fontSize: "0.84rem" }}>
              <li><strong>SAFE:</strong> Assessed transfer margin meets minimum transfer criteria.</li>
              <li><strong>TIGHT:</strong> Limited transfer margin; proceed directly when confirmed.</li>
              <li><strong>AT RISK:</strong> Calculated margin falls below minimum transfer requirements.</li>
              <li><strong>UNKNOWN / STALE / WITHHELD:</strong> Insufficient or outdated evidence — no unconfirmed travel advice is issued.</li>
            </ul>
          </section>

          <nav className="rf-passenger-bottom-nav" aria-label="Passenger mobile navigation">
            {([
              ["Home", "#rf-main"],
              ["Journeys", "#rf-main"],
              ["Alerts", "#rf-pax-alerts"],
              ["Stations", "#rf-pax-stations"],
              ["Help", "#rf-pax-help"],
            ] as const).map(([label, href]) => (
              <button
                key={label}
                type="button"
                onClick={() => {
                  const target = document.querySelector(href);
                  if (target) target.scrollIntoView({ behavior: "smooth" });
                }}
              >
                <span>{label}</span>
              </button>
            ))}
          </nav>
        </>
      )}

    </div>
  );
}
