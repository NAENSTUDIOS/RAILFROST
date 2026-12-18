import type { ReactNode } from "react";

export type BadgeTone = "safe" | "warning" | "critical" | "cyan" | "unknown" | "neutral";

export interface StatusBadgeProps {
  tone: BadgeTone;
  label: string;
  prefix?: string;
  children?: ReactNode;
}

const TONE_CLASS: Record<BadgeTone, string> = {
  safe: "rf-badge rf-badge--safe",
  warning: "rf-badge rf-badge--warning",
  critical: "rf-badge rf-badge--critical",
  cyan: "rf-badge rf-badge--cyan",
  unknown: "rf-badge rf-badge--unknown",
  neutral: "rf-badge",
};

const TONE_SYMBOL: Record<BadgeTone, string> = {
  safe: "[OK]",
  warning: "[WARN]",
  critical: "[ALERT]",
  cyan: "[LIVE]",
  unknown: "[UNKNOWN]",
  neutral: "[INFO]",
};

export function StatusBadge({ tone, label, prefix, children }: StatusBadgeProps) {
  return (
    <span className={TONE_CLASS[tone]}>
      <span aria-hidden="true">{prefix ?? TONE_SYMBOL[tone]}</span>
      <span>{label}</span>
      {children}
    </span>
  );
}

export function toneForStatus(value: string | null | undefined): BadgeTone {
  const clean = (value ?? "UNKNOWN").toUpperCase();
  if (clean === "UNKNOWN") return "unknown";
  if (
    clean === "COMPLETE" ||
    clean === "COMPLETED" ||
    clean === "SUCCEEDED" ||
    clean === "SAFE" ||
    clean === "FRESH" ||
    clean === "NORMAL" ||
    clean === "PASSENGER_INFO" ||
    clean === "ROUTE_FOUND"
  ) {
    return "safe";
  }
  if (
    clean === "AT_RISK" ||
    clean === "CRITICAL" ||
    clean === "FAILED" ||
    clean === "RECOVERY_REQUIRED" ||
    clean === "AWAITING_OPERATOR_ACTION" ||
    clean === "SUPPRESS" ||
    clean === "STALE" ||
    clean === "ERROR"
  ) {
    return "critical";
  }
  if (
    clean === "TIGHT" ||
    clean === "HIGH" ||
    clean === "BUSY" ||
    clean === "RETRY_PENDING" ||
    clean === "RETRYING" ||
    clean === "REVIEW_REQUIRED" ||
    clean === "SIMULATED" ||
    clean === "DEMO_DATA" ||
    clean === "NO_KNOWN_STEP_FREE_ROUTE"
  ) {
    return "warning";
  }
  if (
    clean === "PROCESSING" ||
    clean === "ACCEPTED" ||
    clean === "IN_PROGRESS" ||
    clean === "REQUESTED"
  ) {
    return "cyan";
  }
  return "neutral";
}
