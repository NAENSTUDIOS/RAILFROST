import {
  formatUtcToIstLabel,
  type DisruptionSpec,
  type ScenarioStatusResponse,
} from "../api/contracts";
import { FogbridgePanel } from "../features/fogbridge/FogbridgePanel";
import { FogcastPanel } from "../features/fogcast/FogcastPanel";
import { JourneyguardPanel } from "../features/journeyguard/JourneyguardPanel";
import { PlatformflowPanel } from "../features/platformflow/PlatformflowPanel";
import type { AwsPipelineTelemetry } from "../state/scenarioState";
import { formatMinutesText } from "../utils/formatting";
import { AlertGatePanel } from "./AlertGatePanel";
import { PipelineTelemetryStrip } from "./PipelineTelemetryStrip";
import { ProvenanceBanner } from "./ProvenanceBanner";
import { StatusBadge, toneForStatus } from "./StatusBadge";

export interface OperatorIntelligencePanelProps {
  scenario: ScenarioStatusResponse | null;
  disruptionContext?: DisruptionSpec | null;
  telemetry: AwsPipelineTelemetry;
  awsConfigured: boolean;
  isPolling?: boolean;
  defaultOpenEngines?: boolean;
}

export function OperatorIntelligencePanel({
  scenario,
  disruptionContext = null,
  telemetry,
  awsConfigured,
  isPolling = false,
  defaultOpenEngines = true,
}: OperatorIntelligencePanelProps) {
  const bundle = scenario?.bundle ?? null;
  const engines = bundle?.engines;
  const unknownZoneCount =
    engines?.platformflow.result.zone_estimates.filter((z) => z.pressure_band === "UNKNOWN")
      .length ?? 0;

  const isRetryOrFailure =
    Boolean(scenario) &&
    (scenario?.state === "RETRY_PENDING" ||
      scenario?.state === "FAILED" ||
      Boolean(scenario?.dlq_archived));

  if (!scenario) {
    return (
      <section className="rf-card rf-state-card rf-state-card--neutral" aria-label="Operator Intelligence Empty State">
        <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.4rem" }}>
          <h3 className="rf-card-title" style={{ margin: 0 }}>
            Operator Intelligence Summary
          </h3>
          <StatusBadge
            tone={awsConfigured ? "cyan" : "unknown"}
            label={telemetry.visualStatusLabel}
          />
        </div>
        <p className="rf-muted" style={{ margin: 0, fontSize: "0.9rem" }}>
          No active scenario loaded. Submit a corridor scenario in Scenario Lab or select one from
          the Operator Ledger to inspect five-engine evaluations, freshness checks, and AWS
          execution evidence.
        </p>
      </section>
    );
  }

  return (
    <div className="rf-stack" aria-label="Operator Scenario Intelligence">
      {/* Executive Condition & Operational Assessment */}
      <section
        className={`rf-card rf-state-card ${
          scenario.state === "FAILED"
            ? "rf-state-card--critical"
            : scenario.state === "RETRY_PENDING"
              ? "rf-state-card--warning"
              : scenario.state === "COMPLETE"
                ? "rf-state-card--safe"
                : "rf-state-card--pending"
        }`}
        aria-label="Scenario Condition and Disruption Overview"
      >
        <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.65rem" }}>
          <div>
            <h3 style={{ margin: 0, fontSize: "1.02rem" }}>
              Scenario Condition:{" "}
              <span className="rf-mono">{scenario.scenario_id}</span>
            </h3>
            <div className="rf-muted" style={{ fontSize: "0.84rem" }}>
              Corridor: <span className="rf-mono">{scenario.corridor_id ?? "UNKNOWN"}</span> |
              Occurred: {formatUtcToIstLabel(scenario.occurred_at)}
            </div>
          </div>
          <div className="rf-row">
            <StatusBadge tone={toneForStatus(scenario.state)} label={scenario.state} />
            {isPolling && <StatusBadge tone="cyan" label="POLLING AWS" />}
          </div>
        </div>

        <div className="rf-kpi-grid">
          <div className="rf-kpi-item">
            <div className="rf-kpi-label">Disruption Assessment</div>
            <div className="rf-kpi-value">
              {disruptionContext
                ? `${disruptionContext.severity} · ${formatMinutesText(disruptionContext.seed_delay_minutes)}`
                : engines?.fogcast.result.affected_stations.length
                  ? `${engines.fogcast.result.affected_stations.length} station(s) impacted`
                  : telemetry.visualStatusLabel}
            </div>
            <div className="rf-muted" style={{ fontSize: "0.78rem" }}>
              {disruptionContext
                ? `${disruptionContext.affected_service_id} @ ${disruptionContext.origin_station_id}`
                : engines?.fogcast.result.affected_stations.join(" -> ") ?? "Awaiting worker results"}
            </div>
          </div>

          <div className="rf-kpi-item">
            <div className="rf-kpi-label">Data Freshness</div>
            <div className="rf-kpi-value">
              <StatusBadge
                tone={toneForStatus(scenario.provenance.freshness_status)}
                label={scenario.provenance.freshness_status}
              />
            </div>
            <div className="rf-muted" style={{ fontSize: "0.78rem" }}>
              {unknownZoneCount > 0
                ? `${unknownZoneCount} zone(s) UNKNOWN`
                : "Corridor inputs classified"}
            </div>
          </div>

          <div className="rf-kpi-item">
            <div className="rf-kpi-label">Alert Gate Policy</div>
            <div className="rf-kpi-value">
              <StatusBadge
                tone={toneForStatus(engines?.alert_gate.result.decision ?? scenario.state)}
                label={engines?.alert_gate.result.decision ?? "PENDING"}
              />
            </div>
            <div className="rf-muted" style={{ fontSize: "0.78rem" }}>
              {engines?.alert_gate.result.dispatch_status ?? "Evaluation in progress"}
            </div>
          </div>

          <div className="rf-kpi-item">
            <div className="rf-kpi-label">Pipeline Posture</div>
            <div className="rf-kpi-value" style={{ fontSize: "0.86rem" }}>
              {telemetry.visualStatusLabel}
            </div>
            <div className="rf-muted" style={{ fontSize: "0.78rem" }}>
              {scenario.retry_count !== undefined && scenario.max_receive_count !== undefined
                ? `SQS Attempt ${scenario.retry_count}/${scenario.max_receive_count}`
                : `${scenario.pipeline_telemetry?.length ?? 0} server stage(s) recorded`}
            </div>
          </div>
        </div>
      </section>

      {/* Five Intelligence Engine Status Strip */}
      {engines && (
        <section className="rf-card" aria-label="Five Intelligence Engine Statuses">
          <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.6rem" }}>
            <h3 style={{ margin: 0, fontSize: "1rem" }}>Five Intelligence Engine Statuses</h3>
            <span className="rf-muted" style={{ fontSize: "0.82rem" }}>
              Fixed execution order: FOGCAST &rarr; FOGBRIDGE &rarr; PLATFORMFLOW &rarr;
              JOURNEYGUARD &rarr; ALERT GATE
            </span>
          </div>

          <div className="rf-engine-strip">
            <div className="rf-engine-tile">
              <div className="rf-engine-title">1. FOGCAST</div>
              <StatusBadge tone={toneForStatus(engines.fogcast.status)} label={engines.fogcast.status} />
              <div className="rf-muted rf-engine-sub">
                {engines.fogcast.result.leg_estimates.length} leg(s) evaluated
              </div>
            </div>

            <div className="rf-engine-tile">
              <div className="rf-engine-title">2. FOGBRIDGE</div>
              <StatusBadge
                tone={toneForStatus(engines.fogbridge.result.risk_band)}
                label={engines.fogbridge.result.risk_band}
              />
              <div className="rf-muted rf-engine-sub">
                Buffer:{" "}
                {formatMinutesText(engines.fogbridge.result.buffer_after_minimum, {
                  fallback: "UNKNOWN",
                })}
              </div>
            </div>

            <div className="rf-engine-tile">
              <div className="rf-engine-title">3. PLATFORMFLOW</div>
              <StatusBadge
                tone={toneForStatus(engines.platformflow.status)}
                label={engines.platformflow.status}
              />
              <div className="rf-muted rf-engine-sub">
                {engines.platformflow.result.zone_estimates.length} zone(s), {unknownZoneCount} UNKNOWN
              </div>
            </div>

            <div className="rf-engine-tile">
              <div className="rf-engine-title">4. JOURNEYGUARD</div>
              <StatusBadge
                tone={toneForStatus(engines.journeyguard.result.route_status)}
                label={engines.journeyguard.result.route_status}
              />
              <div className="rf-muted rf-engine-sub">
                {engines.journeyguard.result.steps.length > 0
                  ? `${engines.journeyguard.result.steps.length} route step(s)`
                  : "No verified path"}
              </div>
            </div>

            <div className="rf-engine-tile">
              <div className="rf-engine-title">5. ALERT GATE</div>
              <StatusBadge
                tone={toneForStatus(engines.alert_gate.result.decision)}
                label={engines.alert_gate.result.decision}
              />
              <div className="rf-muted rf-engine-sub">
                Rule P{engines.alert_gate.result.priority_evaluated} ·{" "}
                {engines.alert_gate.result.notification_eligible ? "Eligible" : "Withheld"}
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Primary Alert Gate Policy Output */}
      {engines && <AlertGatePanel engine={engines.alert_gate} />}

      {/* Expandable 5-Engine Calculations & Detailed Tables */}
      {engines && (
        <details className="rf-details" open={defaultOpenEngines}>
          <summary>Detailed Engine Calculations &amp; Tables (FOGCAST · FOGBRIDGE · PLATFORMFLOW · JOURNEYGUARD)</summary>
          <div className="rf-details-body rf-stack">
            <FogcastPanel engine={engines.fogcast} />
            <FogbridgePanel engine={engines.fogbridge} />
            <PlatformflowPanel engine={engines.platformflow} />
            <JourneyguardPanel engine={engines.journeyguard} />
          </div>
        </details>
      )}

      {/* Expandable AWS Serverless Pipeline Telemetry */}
      <details className="rf-details" open={isRetryOrFailure || !engines}>
        <summary>
          AWS Processing Pipeline &amp; Event Evidence ({scenario.pipeline_telemetry?.length ?? 0}{" "}
          events recorded)
        </summary>
        <div className="rf-details-body">
          <PipelineTelemetryStrip
            scenarioId={scenario.scenario_id}
            telemetry={telemetry}
            retryCount={scenario.retry_count}
            maxReceiveCount={scenario.max_receive_count}
            dlqArchived={scenario.dlq_archived}
            failureReasonCode={scenario.failure_reason_code}
          />
        </div>
      </details>

      {/* Expandable Provenance & Verification Details */}
      <details className="rf-details">
        <summary>
          Provenance, Data Freshness &amp; SHA-256 Verification ({scenario.provenance.freshness_status})
        </summary>
        <div className="rf-details-body">
          <ProvenanceBanner
            provenance={scenario.provenance}
            awsConnected={awsConfigured}
            title="Authoritative Run Provenance & Input Hash"
          />
        </div>
      </details>
    </div>
  );
}
