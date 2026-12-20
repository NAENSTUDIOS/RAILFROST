import type { ReactNode } from "react";

export type BadgeTone =
  | "safe"
  | "warning"
  | "critical"
  | "cyan"
  | "unknown"
  | "neutral"
  | "review";

export interface StatusBadgeProps {
  tone: BadgeTone;
  label: string;
  prefix?: string;
  description?: string;
  children?: ReactNode;
}

const TONE_CLASS: Record<BadgeTone, string> = {
  safe: "rf-badge rf-badge--safe",
  warning: "rf-badge rf-badge--warning",
  critical: "rf-badge rf-badge--critical",
  cyan: "rf-badge rf-badge--cyan",
  unknown: "rf-badge rf-badge--unknown",
  review: "rf-badge rf-badge--review",
  neutral: "rf-badge",
};

const TONE_SYMBOL: Record<BadgeTone, string> = {
  safe: "[OK]",
  warning: "[WARN]",
  critical: "[ALERT]",
  cyan: "[LIVE]",
  unknown: "[UNKNOWN]",
  review: "[REVIEW]",
  neutral: "[INFO]",
};

export const STATUS_DESCRIPTIONS: Record<string, string> = {
  VERIFIED: "Evidence meets verification requirements.",
  UNVERIFIED: "Evidence exists but is not verified.",
  UNKNOWN: "Insufficient evidence to confirm state.",
  STALE: "Evidence has expired or is outdated.",
  UNAVAILABLE: "Required source or capability is unavailable.",
  REVIEW_REQUIRED: "Human operator review is required.",
  NOT_APPLICABLE: "Assessment does not apply to this condition.",
  SAFE: "Assessed transfer meets safe-margin criteria.",
  TIGHT: "Assessed transfer has limited margin.",
  AT_RISK: "Calculated transfer margin is below requirement.",
  SUPPRESSED: "Notification policy intentionally prevented delivery.",
  SUPPRESS: "Notification policy intentionally prevented delivery.",
  WITHHELD: "Actionable guidance is not authorized.",
};

export function StatusBadge({ tone, label, prefix, description, children }: StatusBadgeProps) {
  const cleanKey = label.trim().toUpperCase().replace(/\s+/g, "_");
  const titleText = description ?? STATUS_DESCRIPTIONS[cleanKey];
  return (
    <span className={TONE_CLASS[tone]} title={titleText}>
      <span aria-hidden="true">{prefix ?? TONE_SYMBOL[tone]}</span>
      <span>{label}</span>
      {children}
    </span>
  );
}

export function toneForStatus(value: string | null | undefined): BadgeTone {
  const clean = (value ?? "UNKNOWN").toUpperCase();
  if (clean === "UNKNOWN" || clean === "UNAVAILABLE" || clean === "NOT_APPLICABLE") {
    return "unknown";
  }
  if (clean === "REVIEW_REQUIRED" || clean === "WITHHELD") {
    return "review";
  }
  if (
    clean === "COMPLETE" ||
    clean === "COMPLETED" ||
    clean === "SUCCEEDED" ||
    clean === "SAFE" ||
    clean === "VERIFIED" ||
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
    clean === "SUPPRESSED" ||
    clean === "STALE" ||
    clean === "ERROR"
  ) {
    return "critical";
  }
  if (
    clean === "TIGHT" ||
    clean === "HIGH" ||
    clean === "BUSY" ||
    clean === "UNVERIFIED" ||
    clean === "RETRY_PENDING" ||
    clean === "RETRYING" ||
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
    clean === "PENDING" ||
    clean === "REQUESTED"
  ) {
    return "cyan";
  }
  return "neutral";
}
