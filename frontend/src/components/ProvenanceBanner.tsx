import { formatUtcToIstLabel, type ProvenanceEnvelope } from "../api/contracts";
import { StatusBadge, toneForStatus } from "./StatusBadge";

export interface ProvenanceBannerProps {
  provenance: ProvenanceEnvelope;
  awsConnected: boolean;
  title?: string;
}

export function ProvenanceBanner({
  provenance,
  awsConnected,
  title = "Provenance & Data Freshness Evidence",
}: ProvenanceBannerProps) {
  return (
    <section className="rf-card" aria-label={title}>
      <div className="rf-row" style={{ justifyContent: "space-between", marginBlockEnd: "0.75rem" }}>
        <h2 style={{ fontSize: "1rem", margin: 0 }}>{title}</h2>
        <StatusBadge
          tone={awsConnected ? "cyan" : "critical"}
          label={
            awsConnected
              ? "AWS API CONNECTED (SYNTHETIC DEMO DATA)"
              : "AWS API URL NOT CONFIGURED"
          }
        />
      </div>

      <div className="rf-row" style={{ marginBlockEnd: "0.75rem" }}>
        <StatusBadge
          tone={toneForStatus(provenance.data_mode)}
          label={`DATA_MODE: ${provenance.data_mode}`}
        />
        <StatusBadge
          tone={toneForStatus(provenance.freshness_status)}
          label={`FRESHNESS: ${provenance.freshness_status}`}
        />
        <StatusBadge tone="neutral" label={`DATASET: ${provenance.dataset_version}`} />
        <StatusBadge tone="neutral" label={`BUNDLE: ${provenance.engine_bundle_version}`} />
      </div>

      <dl
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
          gap: "0.65rem",
          margin: "0 0 0.75rem 0",
        }}
      >
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Generated Timestamp (IST / UTC)
          </dt>
          <dd style={{ margin: 0, fontWeight: 600 }}>
            {formatUtcToIstLabel(provenance.generated_at)}
            <div className="rf-mono rf-muted">{provenance.generated_at}</div>
          </dd>
        </div>
        <div>
          <dt className="rf-muted" style={{ fontSize: "0.78rem" }}>
            Canonical Input Hash (SHA-256)
          </dt>
          <dd className="rf-mono" style={{ margin: 0 }}>
            {provenance.input_hash}
          </dd>
        </div>
      </dl>

      {provenance.freshness_status === "STALE" && (
        <div className="rf-alert rf-alert--critical" role="alert" style={{ marginBlockEnd: "0.65rem" }}>
          <strong>Stale Telemetry Warning:</strong> Source freshness exceeded policy age threshold.
          Passenger guidance is suppressed or restricted by Alert Gate.
        </div>
      )}

      {provenance.freshness_status === "UNKNOWN" && (
        <div className="rf-alert rf-alert--warning" style={{ marginBlockEnd: "0.65rem" }}>
          <strong>Incomplete Freshness Warning:</strong> One or more upstream data sources reported{" "}
          <code>UNKNOWN</code> freshness; passenger guidance requires operator verification.
        </div>
      )}

      <div>
        <strong style={{ fontSize: "0.85rem" }}>Documented Limitations:</strong>
        <ul style={{ marginBlock: "0.35rem 0", paddingInlineStart: "1.2rem" }}>
          {provenance.limitations.map((item, idx) => (
            <li key={idx} className="rf-muted" style={{ fontSize: "0.86rem" }}>
              {item}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
