import { DATASET_VERSION, ENGINE_BUNDLE_VERSION } from "../api/contracts";
import { ProvenanceBanner } from "../components/ProvenanceBanner";
import { createInitialTelemetryState } from "../state/scenarioState";

export function FoundationStatusPage() {
  const telemetry = createInitialTelemetryState(false);

  return (
    <main className="rf-shell">
      <header style={{ marginBottom: "1.25rem" }}>
        <h1 style={{ margin: "0 0 0.4rem 0", color: "var(--rf-accent-frost)" }}>
          RAILFROST v{ENGINE_BUNDLE_VERSION}
        </h1>
        <p className="rf-muted" style={{ margin: 0 }}>
          Winter fog disruption decision-support prototype — {telemetry.modeLabel}.
        </p>
      </header>

      <ProvenanceBanner
        awsConnected={false}
        provenance={{
          data_mode: "DEMO_DATA",
          dataset_version: DATASET_VERSION,
          engine_bundle_version: ENGINE_BUNDLE_VERSION,
          generated_at: "2026-12-17T03:00:00Z",
          input_hash: "UNCONNECTED_SHELL",
          freshness_status: "UNKNOWN",
          limitations: ["Foundation status view only; use main App workspace for live AWS execution."],
        }}
      />
    </main>
  );
}
