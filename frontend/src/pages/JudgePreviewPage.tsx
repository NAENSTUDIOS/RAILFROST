import { useMemo, useState } from "react";
import preview from "../data/judge-preview.json";
import { StatusBadge, toneForStatus } from "../components/StatusBadge";
import "./judgePreview.css";

type JsonRecord = Record<string, unknown>;

interface PreviewEngine {
  engine_name: string;
  status: string;
  result: JsonRecord;
  explanation?: string;
  warnings?: string[];
  source_id?: string;
  source_timestamp?: string | null;
  rule_id?: string;
}

interface PreviewScenario {
  id: string;
  label: string;
  description: string;
  scenario_id: string;
  inputs: JsonRecord;
  results: {
    state: string;
    generated_at: string;
    freshness_status: string;
    input_hash: string;
    limitations: string[];
    engines: Record<string, PreviewEngine>;
  };
  evidence_refs: string[];
}

interface PreviewBundle {
  snapshot_kind: string;
  snapshot_generated_at: string;
  data_disclosure: string;
  dataset_version: string;
  engine_bundle_version: string;
  corridor_id: string;
  scenarios: PreviewScenario[];
}

const data = preview as PreviewBundle;
const engines = [
  ["fogcast", "FOGCAST"],
  ["fogbridge", "FOGBRIDGE"],
  ["platformflow", "PLATFORMFLOW"],
  ["journeyguard", "JOURNEYGUARD"],
  ["alert_gate", "ALERT_GATE"],
] as const;

const architecture = [
  "API Gateway",
  "Command Lambda",
  "EventBridge",
  "SQS + DLQ",
  "Worker Lambda",
  "Five deterministic engines",
  "DynamoDB",
  "Cognito",
  "S3",
  "SageMaker advisory",
  "Bedrock advisory",
];

function objectValue(value: unknown): JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as JsonRecord)
    : {};
}

function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

function DisplayJson({ value }: { value: unknown }) {
  return (
    <details className="rf-preview-details">
      <summary>Inspect available synthetic evidence</summary>
      <pre className="rf-preview-json">{pretty(value)}</pre>
    </details>
  );
}

function EngineCard({ engine }: { engine: PreviewEngine }) {
  const highLevel = Object.entries(engine.result).filter(
    ([key, value]) =>
      typeof value === "string" &&
      /(status|decision|risk|freshness|band)$/i.test(key)
  );
  return (
    <article className="rf-card rf-preview-engine">
      <div className="rf-row" style={{ justifyContent: "space-between" }}>
        <h3>{engine.engine_name}</h3>
        <StatusBadge tone={toneForStatus(engine.status)} label={engine.status} />
      </div>
      {highLevel.length > 0 && (
        <dl className="rf-preview-kv">
          {highLevel.slice(0, 5).map(([key, value]) => (
            <div key={key}>
              <dt>{key.replaceAll("_", " ")}</dt>
              <dd>
                <StatusBadge tone={toneForStatus(String(value))} label={String(value)} />
              </dd>
            </div>
          ))}
        </dl>
      )}
      {engine.explanation && <p className="rf-muted">{engine.explanation}</p>}
      <DisplayJson value={engine.result} />
    </article>
  );
}

export function JudgePreviewPage() {
  const [selectedId, setSelectedId] = useState(data.scenarios[0]?.id ?? "");
  const selected = useMemo(
    () => data.scenarios.find((scenario) => scenario.id === selectedId) ?? data.scenarios[0],
    [selectedId]
  );

  if (!selected) {
    return <main className="rf-judge-preview"><p>Curated synthetic preview data is unavailable.</p></main>;
  }

  const inputs = objectValue(selected.inputs);
  const disruption = objectValue(inputs.disruption);
  const timeline = Array.isArray(inputs.service_timeline) ? inputs.service_timeline : [];
  const alertGate = selected.results.engines.alert_gate;
  const impact = objectValue(alertGate?.result);
  const routeGuidance = objectValue(impact.route_guidance);
  const crowdAdvisory = objectValue(impact.crowd_advisory);
  const connectionNotice = objectValue(impact.connection_notice);

  return (
    <main className="rf-app-shell rf-judge-preview">
      <div className="rf-judge-banner" role="note">
        JUDGE PREVIEW — READ ONLY — SYNTHETIC DEMONSTRATION DATA
      </div>
      <header className="rf-preview-header">
        <div>
          <p className="rf-eyebrow">RAILFROST · RAILWAY TEAM COMMAND CENTER</p>
          <h1>Judge Preview</h1>
          <p className="rf-muted">
            Explore curated network operations and deterministic engine evidence. This view
            does not create an operator session or connect to live AWS services.
          </p>
        </div>
        <a className="rf-btn" href="/">Command Center Login</a>
      </header>

      <section className="rf-card rf-preview-disclosure" aria-label="Synthetic data disclosure">
        <div className="rf-row" style={{ justifyContent: "space-between" }}>
          <strong>{data.snapshot_kind}</strong>
          <StatusBadge tone="warning" label="PRECOMPUTED DEMO SNAPSHOT" />
        </div>
        <p>{data.data_disclosure}</p>
        <div className="rf-preview-meta">
          <span>Generated: {data.snapshot_generated_at}</span>
          <span>Dataset: {data.dataset_version}</span>
          <span>Engine bundle: {data.engine_bundle_version}</span>
        </div>
      </section>

      <section className="rf-card">
        <div className="rf-row" style={{ justifyContent: "space-between" }}>
          <div>
            <p className="rf-eyebrow">SCENARIO LAB</p>
            <h2>Curated synthetic scenarios</h2>
          </div>
          <label className="rf-form-group rf-preview-select">
            <span className="visually-hidden">Select a demonstration scenario</span>
            <select
              className="rf-input"
              value={selected.id}
              onChange={(event) => setSelectedId(event.target.value)}
              aria-label="Select a demonstration scenario"
            >
              {data.scenarios.map((scenario) => (
                <option key={scenario.id} value={scenario.id}>{scenario.label}</option>
              ))}
            </select>
          </label>
        </div>
        <p className="rf-muted">{selected.description}</p>
        <div className="rf-preview-grid">
          <div>
            <span className="rf-eyebrow">CORRIDOR</span>
            <strong>{String(inputs.corridor_id ?? data.corridor_id)}</strong>
          </div>
          <div>
            <span className="rf-eyebrow">DISRUPTION</span>
            <strong>{String(disruption.disruption_type ?? "UNKNOWN")}</strong>
          </div>
          <div>
            <span className="rf-eyebrow">SEVERITY</span>
            <StatusBadge
              tone={toneForStatus(String(disruption.severity ?? "UNKNOWN"))}
              label={String(disruption.severity ?? "UNKNOWN")}
            />
          </div>
          <div>
            <span className="rf-eyebrow">AFFECTED SERVICE</span>
            <strong>{String(disruption.affected_service_id ?? "UNKNOWN")}</strong>
          </div>
          <div>
            <span className="rf-eyebrow">SERVICE CONTEXT</span>
            <strong>{timeline.length > 0 ? String(objectValue(timeline[0]).service_id ?? "Synthetic service") : "UNKNOWN"}</strong>
          </div>
          <div>
            <span className="rf-eyebrow">EVIDENCE FRESHNESS</span>
            <StatusBadge
              tone={toneForStatus(selected.results.freshness_status)}
              label={selected.results.freshness_status}
            />
          </div>
        </div>
        <DisplayJson value={selected.inputs} />
      </section>

      <section aria-labelledby="preview-engine-heading">
        <p className="rf-eyebrow">DETERMINISTIC ASSESSMENT</p>
        <h2 id="preview-engine-heading">Five-engine results</h2>
        <p className="rf-muted">
          Results below are recorded outputs from the local synthetic fixture bundle, not
          live AWS-verified executions.
        </p>
        <div className="rf-preview-engine-grid">
          {engines.map(([key, label]) => {
            const engine = selected.results.engines[key];
            return engine ? (
              <EngineCard key={key} engine={engine} />
            ) : (
              <article className="rf-card" key={key}>
                <h3>{label}</h3>
                <StatusBadge tone="unknown" label="UNKNOWN" />
                <p>No validated result is available in this snapshot.</p>
              </article>
            );
          })}
        </div>
      </section>

      <section className="rf-card">
        <p className="rf-eyebrow">PASSENGER IMPACT</p>
        <h2>Synthetic impact evidence</h2>
        <p>
          Accessibility route:{" "}
          <StatusBadge
            tone={toneForStatus(String(routeGuidance.route_status ?? "UNKNOWN"))}
            label={String(routeGuidance.route_status ?? "UNKNOWN")}
          />
          {" · "}Crowd pressure:{" "}
          <StatusBadge
            tone={toneForStatus(String(crowdAdvisory.pressure_status ?? "UNKNOWN"))}
            label={String(crowdAdvisory.pressure_status ?? "UNKNOWN")}
          />
          {" · "}Connection risk:{" "}
          <StatusBadge
            tone={toneForStatus(String(connectionNotice.risk_band ?? "UNKNOWN"))}
            label={String(connectionNotice.risk_band ?? "UNKNOWN")}
          />
        </p>
        <p className="rf-muted">
          Unknown, stale, and unverified evidence remains explicit; no accessibility or
          passenger condition is inferred from missing data.
        </p>
        <DisplayJson value={{
          input_freshness_summary: impact.input_freshness_summary,
          route_guidance: impact.route_guidance,
          crowd_advisory: impact.crowd_advisory,
          connection_notice: impact.connection_notice,
        }} />
      </section>

      <section className="rf-card">
        <p className="rf-eyebrow">EVIDENCE & AUDIT</p>
        <h2>Provenance and decision record</h2>
        <div className="rf-preview-meta">
          <span>Outcome: {selected.results.state}</span>
          <span>Generated: {selected.results.generated_at}</span>
          <span>Input SHA-256: <code>{selected.results.input_hash}</code></span>
        </div>
        <h3>Sanitized synthetic evidence references</h3>
        <ul>
          {selected.evidence_refs.map((reference) => <li key={reference}><code>{reference}</code></li>)}
        </ul>
        <h3>Output limitations</h3>
        <ul>{selected.results.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}</ul>
        <DisplayJson value={alertGate} />
      </section>

      <section className="rf-card">
        <p className="rf-eyebrow">REFERENCE ARCHITECTURE</p>
        <h2>AWS processing components</h2>
        <p className="rf-muted">
          Architecture reference only. This static preview does not call AWS or assert a
          live deployment or execution.
        </p>
        <ol className="rf-preview-architecture">
          {architecture.map((component) => <li key={component}>{component}</li>)}
        </ol>
      </section>

      <footer className="rf-preview-footer">
        <span>PRECOMPUTED DEMO SNAPSHOT · READ ONLY</span>
        <a href="/">Return to Command Center login</a>
      </footer>
    </main>
  );
}
