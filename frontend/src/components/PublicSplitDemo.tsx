import { useState } from "react";
import type { PassengerSafeAdvisory, ScenarioStatusResponse } from "../api/contracts";
import { PassengerMobilePage } from "../pages/PassengerMobilePage";
import { StatusBadge } from "./StatusBadge";

interface PublicDemoPreset {
  id: string;
  label: string;
  corridorHeadline: string;
  corridorStatusTone: "safe" | "warning" | "critical" | "unknown";
  corridorStatusLabel: string;
  delaySummary: string;
  transferSummary: string;
  crowdingSummary: string;
  accessibilitySummary: string;
  alertGateSummary: string;
  advisory: PassengerSafeAdvisory;
}

const PUBLIC_DEMO_PRESETS: PublicDemoPreset[] = [
  {
    id: "dense_fog_unverified_lift",
    label: "Dense Fog + Unverified Lift",
    corridorHeadline: "Winter Fog Advisory · Central Interchange",
    corridorStatusTone: "critical",
    corridorStatusLabel: "CONSERVATIVE HOLD",
    delaySummary: "Primary express running ~32 min behind schedule; connecting transfer margin is at risk.",
    transferSummary: "At Risk — Remaining transfer buffer falls below minimum safe station allowance.",
    crowdingSummary: "Main concourse and Platform 1 are busy; waiting annex capacity is unconfirmed.",
    accessibilitySummary: "Platform 2 lift status is unconfirmed — step-free verification withheld.",
    alertGateSummary: "Alert Gate requires operator review before publishing unverified step-free guidance.",
    advisory: {
      occurred_at: "2026-12-18T06:30:00Z",
      incident_title: "Dense Winter Fog Advisory",
      severity: "HIGH",
      freshness_status: "FRESH",
      stale_warning: null,
      service_updates: [
        { service_label: "North Trunk Express", predicted_hub_delay_minutes: 32 },
        { service_label: "East Link Connector", predicted_hub_delay_minutes: 8 },
      ],
      transfer_status: "AT_RISK",
      transfer_explanation:
        "Incoming fog delays leave less than the minimum safe transfer margin at Central Interchange.",
      crowding_summary: "Platform 1 and Concourse are busy; allow extra walking time.",
      accessible_route_status: "UNKNOWN",
      accessibility_state: "UNKNOWN",
      accessible_route_explanation:
        "Platform lift status could not be verified; speak with station staff at the Concourse Help Point.",
      verified_path_steps: [],
      passenger_information_allowed: false,
      passenger_guidance_headline: "Station Check Advised for Step-Free Transfers",
      passenger_guidance_detail:
        "Connection margin is tight and lift availability is unverified. Confirm onward options and step-free access with station staff.",
      data_disclaimer:
        "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
    },
  },
  {
    id: "moderate_fog_verified_ramp",
    label: "Moderate Fog + Verified Step-Free Ramp",
    corridorHeadline: "Moderate Fog · Verified Accessible Route",
    corridorStatusTone: "safe",
    corridorStatusLabel: "GUIDANCE ELIGIBLE",
    delaySummary: "Primary express running ~10 min behind schedule; connecting buffer remains comfortable.",
    transferSummary: "Safe — Over 15 minutes of verified buffer remains after minimum transfer time.",
    crowdingSummary: "Concourse and Platform 1 are within normal operating load.",
    accessibilitySummary: "Step-free route verified from Main Forecourt through Concourse Ramp to Platform 1.",
    alertGateSummary: "Alert Gate approved passenger guidance with verified step-free path.",
    advisory: {
      occurred_at: "2026-12-18T06:30:00Z",
      incident_title: "Moderate Corridor Fog Notice",
      severity: "MODERATE",
      freshness_status: "FRESH",
      stale_warning: null,
      service_updates: [{ service_label: "North Trunk Express", predicted_hub_delay_minutes: 10 }],
      transfer_status: "SAFE",
      transfer_explanation: "Transfer connection remains comfortably within the standard margin.",
      crowding_summary: "Normal concourse movement; step-free ramp is clear.",
      accessible_route_status: "STEP_FREE_VERIFIED",
      accessibility_state: "STEP_FREE_VERIFIED",
      accessible_route_explanation: "Verified step-free station route available via Concourse Ramp.",
      verified_path_steps: [
        { from_label: "Main Forecourt Entrance", to_label: "Central Concourse", walk_minutes: 2 },
        { from_label: "Central Concourse", to_label: "Step-Free Ramp to Platform 1", walk_minutes: 3 },
      ],
      passenger_information_allowed: true,
      passenger_guidance_headline: "Corridor Advisory Active",
      passenger_guidance_detail:
        "Corridor updates are fresh. Your connecting transfer remains safe and a verified step-free route is available.",
      data_disclaimer:
        "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
    },
  },
  {
    id: "stale_telemetry_hold",
    label: "Outdated Feed Safety Hold",
    corridorHeadline: "Outdated Upstream Feed · Guidance Withheld",
    corridorStatusTone: "warning",
    corridorStatusLabel: "STALE DATA HOLD",
    delaySummary: "Upstream timetable feed has exceeded freshness limits; delay predictions are withheld.",
    transferSummary: "Unknown — Transfer certainty cannot be confirmed from outdated feed.",
    crowdingSummary: "Station crowding estimate withheld while feed freshness is unverified.",
    accessibilitySummary: "Step-free status marked stale; station staff verification required.",
    alertGateSummary: "Alert Gate automatically withheld passenger notifications to prevent stale guidance.",
    advisory: {
      occurred_at: "2026-12-18T06:30:00Z",
      incident_title: "Timetable Freshness Caution",
      severity: "HIGH",
      freshness_status: "STALE",
      stale_warning: "Timing data is outdated. Confirm departures on official station displays.",
      service_updates: [],
      transfer_status: "UNKNOWN",
      transfer_explanation: "Onward transfer certainty cannot be confirmed until fresh schedule data arrives.",
      crowding_summary: "Station concourse crowding information is currently unavailable.",
      accessible_route_status: "STALE",
      accessibility_state: "STALE",
      accessible_route_explanation:
        "Station timing or facility evidence is stale; confirm lift status on station displays.",
      verified_path_steps: [],
      passenger_information_allowed: false,
      passenger_guidance_headline: "Schedule Guidance Temporarily Withheld",
      passenger_guidance_detail:
        "Published timing information is outdated. Please confirm departures and accessible routes on station displays.",
      data_disclaimer:
        "Synthetic demonstration corridor updates only; not live Indian Railways, NTES, or CRIS feeds.",
    },
  },
];

export interface PublicSplitDemoProps {
  scenario: ScenarioStatusResponse | null;
  isPolling: boolean;
}

export function PublicSplitDemo({ scenario, isPolling }: PublicSplitDemoProps) {
  const [selectedPresetId, setSelectedPresetId] = useState<string>(PUBLIC_DEMO_PRESETS[0]!.id);
  const preset = PUBLIC_DEMO_PRESETS.find((item) => item.id === selectedPresetId) ?? PUBLIC_DEMO_PRESETS[0]!;

  return (
    <div className="rf-split-grid" aria-label="Public Split Demonstration">
      <section
        className="rf-stack rf-lane rf-lane--operator"
        aria-label="Sanitized Operational Overview"
      >
        <div className="rf-lane-header">
          <div className="rf-row" style={{ justifyContent: "space-between" }}>
            <div>
              <h2 className="rf-lane-title">Sanitized Operational Overview</h2>
              <p className="rf-muted rf-lane-subtitle">
                Public demonstration view using approved synthetic corridor data only (no operator
                credentials or simulator controls)
              </p>
            </div>
            <StatusBadge tone={preset.corridorStatusTone} label={preset.corridorStatusLabel} />
          </div>
        </div>

        <div className="rf-card rf-card--compact" role="note">
          <strong>Synthetic Demonstration Notice:</strong> Displayed conditions illustrate how the
          five-engine safety pipeline coordinates operational decisions and passenger advisories.
          Not live Indian Railways, NTES, or CRIS feeds.
        </div>

        <div className="rf-card">
          <h3 className="rf-card-subtitle">Select Demonstration Condition</h3>
          <div className="rf-subnav" role="group" aria-label="Demonstration corridor conditions">
            {PUBLIC_DEMO_PRESETS.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`rf-btn ${selectedPresetId === item.id ? "rf-btn--active" : ""}`}
                aria-pressed={selectedPresetId === item.id}
                onClick={() => setSelectedPresetId(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        <div className={`rf-card rf-state-card rf-state-card--${preset.corridorStatusTone}`}>
          <h3 className="rf-card-title">{preset.corridorHeadline}</h3>
          <ul className="rf-clean-list" style={{ marginBlockStart: "0.7rem" }}>
            <li className="rf-list-row">
              <strong>1. Delay Propagation (FOGCAST)</strong>
              <span className="rf-muted">{preset.delaySummary}</span>
            </li>
            <li className="rf-list-row">
              <strong>2. Transfer Buffer (FOGBRIDGE)</strong>
              <span className="rf-muted">{preset.transferSummary}</span>
            </li>
            <li className="rf-list-row">
              <strong>3. Station Pressure (PLATFORMFLOW)</strong>
              <span className="rf-muted">{preset.crowdingSummary}</span>
            </li>
            <li className="rf-list-row">
              <strong>4. Accessible Path (JOURNEYGUARD)</strong>
              <span className="rf-muted">{preset.accessibilitySummary}</span>
            </li>
            <li className="rf-list-row">
              <strong>5. Publication Gate (ALERT GATE)</strong>
              <span className="rf-muted">{preset.alertGateSummary}</span>
            </li>
          </ul>
        </div>
      </section>

      <aside className="rf-stack rf-lane rf-lane--passenger" aria-label="Passenger Experience Preview">
        <div className="rf-lane-header">
          <div>
            <h2 className="rf-lane-title">Passenger Experience Preview</h2>
            <p className="rf-muted rf-lane-subtitle">
              Calm, passenger-safe guidance with internal system traces removed
            </p>
          </div>
        </div>

        <PassengerMobilePage
          scenario={scenario}
          isPolling={isPolling}
          isPreview={true}
          passengerAdvisoryOverride={preset.advisory}
        />
      </aside>
    </div>
  );
}
