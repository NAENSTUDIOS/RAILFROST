import { describe, expect, it } from "vitest";
import {
  DATASET_VERSION,
  ENGINE_BUNDLE_VERSION,
  formatUtcToIstLabel,
} from "../src/api/contracts";
import {
  createInitialTelemetryState,
  derivePipelineTelemetryFromServer,
} from "../src/state/scenarioState";

describe("RAILFROST Phase 3B frontend contracts & telemetry mapping", () => {
  it("preserves locked versions and truthful initial telemetry states", () => {
    expect(ENGINE_BUNDLE_VERSION).toBe("2.0.0");
    expect(DATASET_VERSION).toBe("demo-corridor-v1");

    const disconnected = createInitialTelemetryState(false);
    expect(disconnected.modeLabel).toBe("LOCAL_UNCONNECTED");
    expect(disconnected.apiAccepted).toBe("NOT_DEPLOYED");
    expect(disconnected.snsDispatch).toBe("DISABLED");

    const ready = createInitialTelemetryState(true);
    expect(ready.modeLabel).toBe("AWS_LIVE");
    expect(ready.apiAccepted).toBe("NOT_STARTED");
  });

  it("maps server-returned RETRY_PENDING and DLQ exhaustion truthfully", () => {
    const retrying = derivePipelineTelemetryFromServer({
      state: "RETRY_PENDING",
      retry_count: 1,
      max_receive_count: 3,
      last_error_code: "DATASET_S3_ERROR",
      pipeline_telemetry: [
        { stage: "COMMAND_ACCEPTED", timestamp: "2026-12-17T03:05:00Z", status: "SUCCEEDED" },
        { stage: "EVENTBRIDGE_PUBLISH_ACCEPTED", timestamp: "2026-12-17T03:05:01Z", status: "SUCCEEDED" },
        { stage: "SQS_MESSAGE_RECEIVED", timestamp: "2026-12-17T03:05:02Z", status: "SUCCEEDED", receive_count: 1 },
        { stage: "WORKER_STARTED", timestamp: "2026-12-17T03:05:02Z", status: "SUCCEEDED" },
        { stage: "RETRY_PENDING", timestamp: "2026-12-17T03:05:03Z", status: "RETRY_SCHEDULED", attempt: 1, max_receive_count: 3 },
      ],
    });
    expect(retrying.visualStatus).toBe("RETRYING");
    expect(retrying.workerLambdaProcessing).toBe("RETRYING");

    const dlqExhausted = derivePipelineTelemetryFromServer({
      state: "FAILED",
      dlq_archived: true,
      failure_reason_code: "SQS_DLQ_EXHAUSTED",
      pipeline_telemetry: [
        { stage: "SQS_DLQ_ARCHIVED", timestamp: "2026-12-17T03:09:00Z", status: "FAILED" },
      ],
    });
    expect(dlqExhausted.visualStatus).toBe("AWAITING_OPERATOR_ACTION");
    expect(dlqExhausted.steps.some((s) => s.label === "DLQ_ARCHIVED")).toBe(true);
  });

  it("formats UTC ISO-8601 timestamps into IST display labels and returns UNKNOWN on invalid input", () => {
    const formatted = formatUtcToIstLabel("2026-12-17T05:00:00Z");
    expect(formatted).toContain("IST");
    expect(formatUtcToIstLabel("not-a-timestamp")).toBe("UNKNOWN");
    expect(formatUtcToIstLabel(null)).toBe("UNKNOWN");
  });
});
