import {
  DATASET_VERSION,
  ENGINE_BUNDLE_VERSION,
  type CreateScenarioRequest,
  type DataMode,
  type PipelineStageName,
  type PipelineTelemetryEntry,
  type ScenarioLifecycleState,
  type ScenarioStatusResponse,
} from "../api/contracts";

export type ViewMode = "split" | "passenger" | "operations" | "ai" | "studio";

export type TelemetryVisualStatus =
  | "REQUESTED"
  | "IN_PROGRESS"
  | "COMPLETED"
  | "RETRYING"
  | "FAILED"
  | "AWAITING_OPERATOR_ACTION";

export type TelemetryStageStatus =
  | "NOT_DEPLOYED"
  | "NOT_STARTED"
  | "SUCCEEDED"
  | "IN_PROGRESS"
  | "RETRYING"
  | "FAILED"
  | "DISABLED";

export interface TelemetryStepDisplay {
  key: string;
  label: string;
  status: TelemetryStageStatus;
  timestamp: string | null;
  detail: string;
}

export interface AwsPipelineTelemetry {
  modeLabel: "AWS_LIVE" | "LOCAL_UNCONNECTED";
  apiAccepted: TelemetryStageStatus;
  eventBridgePublish: TelemetryStageStatus;
  sqsEnqueue: TelemetryStageStatus;
  workerLambdaProcessing: TelemetryStageStatus;
  dynamoPersistence: TelemetryStageStatus;
  snsDispatch: TelemetryStageStatus;
  visualStatus: TelemetryVisualStatus;
  visualStatusLabel: string;
  steps: TelemetryStepDisplay[];
}

export interface ScenarioLabPreset {
  id: string;
  label: string;
  description: string;
  payload: CreateScenarioRequest;
}

export const SCENARIO_LAB_PRESETS: ScenarioLabPreset[] = [
  {
    id: "at_risk_unknown_lift_and_capacity",
    label: "At-Risk Transfer + Unknown Lift & Annex Capacity",
    description:
      "Dense fog 45 min seed delay at DEMO-STN-01, step-free route requested to Platform 2 (Lift UNKNOWN) and DEMO-STN-03 Waiting Annex UNKNOWN capacity.",
    payload: {
      corridor_id: "DEMO-FOG-CORRIDOR-1",
      disruption: {
        disruption_type: "DENSE_WINTER_FOG",
        severity: "HIGH",
        seed_delay_minutes: 45,
        origin_station_id: "DEMO-STN-01",
        affected_service_id: "DEMO-SVC-101",
      },
      passenger_routing_preferences: {
        step_free_required: true,
        avoid_crowded_zones: true,
      },
      origin_node_id: "NODE-PF-1",
      destination_node_id: "NODE-PF-2",
      station_graph_id: "DEMO-STN-03",
      data_mode: "SIMULATED",
      dataset_version: DATASET_VERSION,
      engine_bundle_version: ENGINE_BUNDLE_VERSION,
      include_unknown_fixtures: true,
    },
  },
  {
    id: "fresh_step_free_known_route",
    label: "Verified Step-Free Ramp + Known Capacities",
    description:
      "Moderate fog 10 min seed delay routing Entrance to Platform 1 via verified ramp with UNKNOWN zone fixtures filtered out.",
    payload: {
      corridor_id: "DEMO-FOG-CORRIDOR-1",
      disruption: {
        disruption_type: "DENSE_WINTER_FOG",
        severity: "MODERATE",
        seed_delay_minutes: 10,
        origin_station_id: "DEMO-STN-01",
        affected_service_id: "DEMO-SVC-101",
      },
      passenger_routing_preferences: {
        step_free_required: true,
        avoid_crowded_zones: true,
      },
      origin_node_id: "NODE-ENTRANCE-MAIN",
      destination_node_id: "NODE-PF-1",
      station_graph_id: "DEMO-STN-03",
      data_mode: "SIMULATED",
      dataset_version: DATASET_VERSION,
      engine_bundle_version: ENGINE_BUNDLE_VERSION,
      include_unknown_fixtures: false,
    },
  },
  {
    id: "stale_telemetry_suppression",
    label: "Stale Telemetry Guardrail (SUPPRESS)",
    description:
      "Simulates stale upstream timetable telemetry (> 900s prior to occurred_at) so Alert Gate enforces SUPPRESS.",
    payload: {
      corridor_id: "DEMO-FOG-CORRIDOR-1",
      occurred_at: "2026-12-17T03:05:00Z",
      service_source_timestamp: "2026-12-17T01:00:00Z",
      disruption: {
        disruption_type: "DENSE_WINTER_FOG",
        severity: "HIGH",
        seed_delay_minutes: 30,
        origin_station_id: "DEMO-STN-01",
        affected_service_id: "DEMO-SVC-101",
      },
      passenger_routing_preferences: {
        step_free_required: true,
        avoid_crowded_zones: true,
      },
      origin_node_id: "NODE-ENTRANCE-MAIN",
      destination_node_id: "NODE-PF-1",
      station_graph_id: "DEMO-STN-03",
      data_mode: "SIMULATED",
      dataset_version: DATASET_VERSION,
      engine_bundle_version: ENGINE_BUNDLE_VERSION,
      include_unknown_fixtures: false,
    },
  },
];

export interface ScenarioUiState {
  viewMode: ViewMode;
  activeDataMode: DataMode;
  scenario: ScenarioStatusResponse | null;
  telemetry: AwsPipelineTelemetry;
}

export function createInitialTelemetryState(apiConfigured = false): AwsPipelineTelemetry {
  return {
    modeLabel: apiConfigured ? "AWS_LIVE" : "LOCAL_UNCONNECTED",
    apiAccepted: apiConfigured ? "NOT_STARTED" : "NOT_DEPLOYED",
    eventBridgePublish: apiConfigured ? "NOT_STARTED" : "NOT_DEPLOYED",
    sqsEnqueue: apiConfigured ? "NOT_STARTED" : "NOT_DEPLOYED",
    workerLambdaProcessing: apiConfigured ? "NOT_STARTED" : "NOT_DEPLOYED",
    dynamoPersistence: apiConfigured ? "NOT_STARTED" : "NOT_DEPLOYED",
    snsDispatch: "DISABLED",
    visualStatus: apiConfigured ? "REQUESTED" : "AWAITING_OPERATOR_ACTION",
    visualStatusLabel: apiConfigured ? "Ready to submit to AWS API" : "API URL not configured",
    steps: [],
  };
}

function findStage(
  entries: PipelineTelemetryEntry[],
  stageName: PipelineStageName
): PipelineTelemetryEntry | undefined {
  for (let i = entries.length - 1; i >= 0; i -= 1) {
    if (entries[i]?.stage === stageName) {
      return entries[i];
    }
  }
  return undefined;
}

export function mapLifecycleToVisualStatus(
  state: ScenarioLifecycleState,
  dlqArchived?: boolean
): { visualStatus: TelemetryVisualStatus; visualStatusLabel: string } {
  if (dlqArchived || state === "FAILED") {
    return {
      visualStatus: dlqArchived ? "AWAITING_OPERATOR_ACTION" : "FAILED",
      visualStatusLabel: dlqArchived
        ? "Awaiting operator action (DLQ archived)"
        : "Failed (operator recovery required)",
    };
  }
  switch (state) {
    case "ACCEPTED":
      return { visualStatus: "REQUESTED", visualStatusLabel: "Requested (queued)" };
    case "PROCESSING":
      return { visualStatus: "IN_PROGRESS", visualStatusLabel: "In progress (Worker active)" };
    case "RETRY_PENDING":
      return { visualStatus: "RETRYING", visualStatusLabel: "Retrying (SQS backoff)" };
    case "COMPLETE":
      return { visualStatus: "COMPLETED", visualStatusLabel: "Completed (AWS verified)" };
  }
}

export function derivePipelineTelemetryFromServer(
  scenario: {
    state: ScenarioLifecycleState;
    pipeline_telemetry?: PipelineTelemetryEntry[];
    retry_count?: number;
    max_receive_count?: number;
    dlq_archived?: boolean;
    failure_reason_code?: string;
    last_error_code?: string;
    bundle?: ScenarioStatusResponse["bundle"];
  },
  apiConfigured = true
): AwsPipelineTelemetry {
  const entries = scenario.pipeline_telemetry ?? [];
  const cmd = findStage(entries, "COMMAND_ACCEPTED");
  const ebOk = findStage(entries, "EVENTBRIDGE_PUBLISH_ACCEPTED");
  const ebFail = findStage(entries, "EVENTBRIDGE_PUBLISH_FAILED");
  const sqsRx = findStage(entries, "SQS_MESSAGE_RECEIVED");
  const wStart = findStage(entries, "WORKER_STARTED");
  const retry = findStage(entries, "RETRY_PENDING");
  const engDone = findStage(entries, "ENGINE_EXECUTION_COMPLETED");
  const resSaved = findStage(entries, "RESULTS_PERSISTED");
  const completed = findStage(entries, "SCENARIO_COMPLETED");
  const failed = findStage(entries, "SCENARIO_FAILED");
  const dlqArchivedEntry = findStage(entries, "SQS_DLQ_ARCHIVED");
  const recoveryEntry = findStage(entries, "OPERATOR_RECOVERY_REQUESTED");

  const { visualStatus, visualStatusLabel } = mapLifecycleToVisualStatus(
    scenario.state,
    scenario.dlq_archived
  );

  const steps: TelemetryStepDisplay[] = [
    {
      key: "COMMAND_ACCEPTED",
      label: "COMMAND_ACCEPTED",
      status: cmd ? "SUCCEEDED" : "NOT_STARTED",
      timestamp: cmd?.timestamp ?? null,
      detail: cmd ? "DynamoDB META created as ACCEPTED" : "Awaiting API acceptance",
    },
    {
      key: "EVENTBRIDGE_PUBLISH_ACCEPTED",
      label: ebFail ? "EVENTBRIDGE_PUBLISH_FAILED" : "EVENTBRIDGE_PUBLISH_ACCEPTED",
      status: ebFail ? "FAILED" : ebOk ? "SUCCEEDED" : "NOT_STARTED",
      timestamp: (ebFail ?? ebOk)?.timestamp ?? null,
      detail: ebFail
        ? `PutEvents failed (${ebFail.failure_reason_code ?? "ERROR"})`
        : ebOk
          ? `Bus accepted (${ebOk.eventbridge_event_id ?? "eb"})`
          : "Pending EventBridge PutEvents confirmation",
    },
    {
      key: "SQS_MESSAGE_RECEIVED",
      label: "SQS_MESSAGE_RECEIVED",
      status: sqsRx ? "SUCCEEDED" : ebOk && scenario.state === "ACCEPTED" ? "IN_PROGRESS" : "NOT_STARTED",
      timestamp: sqsRx?.timestamp ?? null,
      detail: sqsRx
        ? `SQS delivery received (attempt ${sqsRx.receive_count ?? 1})`
        : "Waiting in SQS processing queue",
    },
    {
      key: "WORKER_STARTED",
      label: "WORKER_STARTED",
      status: wStart
        ? scenario.state === "PROCESSING"
          ? "IN_PROGRESS"
          : "SUCCEEDED"
        : "NOT_STARTED",
      timestamp: wStart?.timestamp ?? null,
      detail: wStart ? "Powertools idempotency lock active; S3 fixtures loaded" : "Not started",
    },
    {
      key: "ENGINE_EXECUTION_COMPLETED",
      label: "ENGINE_EXECUTION_COMPLETED",
      status: engDone ? "SUCCEEDED" : scenario.state === "PROCESSING" ? "IN_PROGRESS" : "NOT_STARTED",
      timestamp: engDone?.timestamp ?? null,
      detail: engDone
        ? `5 modules completed (${engDone.duration_ms ?? 0} ms)`
        : "FOGCAST -> FOGBRIDGE -> PLATFORMFLOW -> JOURNEYGUARD -> ALERT GATE",
    },
    {
      key: "RESULTS_PERSISTED",
      label: "RESULTS_PERSISTED",
      status: resSaved ? "SUCCEEDED" : "NOT_STARTED",
      timestamp: resSaved?.timestamp ?? null,
      detail: resSaved ? "5 ENGINE#* items + RESULT#SUMMARY written" : "Pending DynamoDB write",
    },
    {
      key: "TERMINAL_OR_RETRY",
      label:
        scenario.state === "COMPLETE"
          ? "SCENARIO_COMPLETED"
          : dlqArchivedEntry || scenario.dlq_archived
            ? "DLQ_ARCHIVED"
            : scenario.state === "RETRY_PENDING"
              ? "RETRY_PENDING"
              : failed
                ? "SCENARIO_FAILED"
                : "SCENARIO_COMPLETED",
      status:
        scenario.state === "COMPLETE"
          ? "SUCCEEDED"
          : dlqArchivedEntry || scenario.dlq_archived || scenario.state === "FAILED"
            ? "FAILED"
            : scenario.state === "RETRY_PENDING"
              ? "RETRYING"
              : "NOT_STARTED",
      timestamp:
        completed?.timestamp ??
        dlqArchivedEntry?.timestamp ??
        failed?.timestamp ??
        retry?.timestamp ??
        null,
      detail:
        scenario.state === "COMPLETE"
          ? `Decision: ${completed?.alert_gate_decision ?? scenario.bundle?.summary.alert_gate_decision ?? "COMPLETE"}`
          : scenario.state === "RETRY_PENDING"
            ? `Attempt ${scenario.retry_count ?? retry?.attempt ?? 1}/${scenario.max_receive_count ?? 3} (${scenario.last_error_code ?? retry?.reason_code ?? "RETRY"})`
            : scenario.dlq_archived
              ? `DLQ exhausted (${scenario.failure_reason_code ?? "SQS_DLQ_EXHAUSTED"})`
              : failed
                ? `Terminal failure (${scenario.failure_reason_code ?? failed.failure_reason_code ?? "FAILED"})`
                : "Awaiting final status",
    },
  ];

  if (recoveryEntry) {
    steps.push({
      key: "OPERATOR_RECOVERY_REQUESTED",
      label: "OPERATOR_RECOVERY_REQUESTED",
      status: "SUCCEEDED",
      timestamp: recoveryEntry.timestamp,
      detail: `Reopened with recovery event ${recoveryEntry.event_id ?? ""}`,
    });
  }

  return {
    modeLabel: apiConfigured ? "AWS_LIVE" : "LOCAL_UNCONNECTED",
    apiAccepted: cmd ? "SUCCEEDED" : "NOT_STARTED",
    eventBridgePublish: ebFail ? "FAILED" : ebOk ? "SUCCEEDED" : "NOT_STARTED",
    sqsEnqueue: sqsRx ? "SUCCEEDED" : ebOk ? "IN_PROGRESS" : "NOT_STARTED",
    workerLambdaProcessing:
      scenario.state === "RETRY_PENDING"
        ? "RETRYING"
        : scenario.state === "FAILED"
          ? "FAILED"
          : engDone
            ? "SUCCEEDED"
            : wStart
              ? "IN_PROGRESS"
              : "NOT_STARTED",
    dynamoPersistence:
      scenario.state === "COMPLETE"
        ? "SUCCEEDED"
        : scenario.state === "FAILED"
          ? "FAILED"
          : resSaved
            ? "SUCCEEDED"
            : "NOT_STARTED",
    snsDispatch: scenario.bundle?.engines.alert_gate.result.sns_transport_enabled
      ? "SUCCEEDED"
      : "DISABLED",
    visualStatus,
    visualStatusLabel,
    steps,
  };
}
