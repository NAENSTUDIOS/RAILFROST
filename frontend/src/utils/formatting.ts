/**
 * Shared safe display formatters ensuring missing, null, undefined, NaN,
 * or non-finite values never render raw JS artifacts in any UI surface.
 */

export function isMissingOrUnknown(value: unknown): boolean {
  if (value === null || value === undefined) {
    return true;
  }
  if (typeof value === "number") {
    return !Number.isFinite(value);
  }
  if (typeof value === "string") {
    const clean = value.trim().toUpperCase();
    return clean === "" || clean === "UNKNOWN" || clean === "NAN" || clean === "UNDEFINED" || clean === "NULL";
  }
  return false;
}

export function formatUnknownSafe(
  value: unknown,
  fallback: "UNKNOWN" | "NOT AVAILABLE" = "UNKNOWN"
): string {
  if (isMissingOrUnknown(value)) {
    return fallback;
  }
  return String(value);
}

export function formatMinutesText(
  value: unknown,
  options: { signed?: boolean; fallback?: string } = {}
): string {
  const fallback = options.fallback ?? "NOT AVAILABLE";
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return fallback;
  }
  const rounded = Number.isInteger(value) ? String(value) : value.toFixed(1).replace(/\.0$/, "");
  if (options.signed && value > 0) {
    return `+${rounded} min`;
  }
  return `${rounded} min`;
}

export function formatDelaySummaryForPassenger(value: unknown): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "Delay estimate unavailable";
  }
  if (value <= 0) {
    return "Running near schedule";
  }
  const rounded = Number.isInteger(value) ? String(value) : Math.round(value).toString();
  return `Delayed by approx. ${rounded} min`;
}

export function formatRatioPercent(ratio: unknown, fallback = "NOT AVAILABLE"): string {
  if (typeof ratio !== "number" || !Number.isFinite(ratio)) {
    return fallback;
  }
  return `${(ratio * 100).toFixed(1)}%`;
}

export function formatSignedCount(value: unknown, prefix = "+"): string {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "UNKNOWN";
  }
  return `${prefix}${value}`;
}

export function formatPassengerTimeIst(utcIsoTimestamp: string | null | undefined): string {
  if (!utcIsoTimestamp) {
    return "Time unavailable";
  }
  const parsed = new Date(utcIsoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return "Time unavailable";
  }
  const formatted = new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    day: "numeric",
    month: "short",
    hour12: false,
  }).format(parsed);
  return `${formatted} IST`;
}

export function humanizePassengerPressure(band: string | null | undefined): string {
  switch ((band ?? "UNKNOWN").toUpperCase()) {
    case "NORMAL":
      return "Normal crowding";
    case "BUSY":
      return "Moderately busy";
    case "HIGH":
      return "High crowding";
    case "CRITICAL":
      return "Very crowded";
    default:
      return "Crowding unavailable";
  }
}

export function humanizeStationLabel(stationId: string | null | undefined): string {
  if (!stationId) {
    return "Station";
  }
  const match = /^DEMO-STN-0?(\d+)$/i.exec(stationId.trim());
  if (match?.[1]) {
    return `Corridor Station ${match[1]}`;
  }
  return stationId.replace(/_/g, " ");
}

export function humanizeServiceLabel(serviceId: string | null | undefined): string {
  if (!serviceId) {
    return "Train Service";
  }
  const match = /^DEMO-SVC-(\d+)$/i.exec(serviceId.trim());
  if (match?.[1]) {
    return `Service ${match[1]}`;
  }
  return serviceId;
}

export function humanizeNodeLabel(nodeId: string | null | undefined): string {
  if (!nodeId) {
    return "Station Area";
  }
  const clean = nodeId.trim().toUpperCase();
  const known: Record<string, string> = {
    "NODE-ENTRANCE-MAIN": "Main Station Entrance",
    "NODE-CONCOURSE": "Main Concourse",
    "NODE-CONCOURSE-MAIN": "Main Concourse",
    "NODE-RAMP-PF1": "Step-Free Ramp to Platform 1",
    "NODE-STAIRS-PF1": "Stairs to Platform 1",
    "NODE-LIFT-PF2": "Platform 2 Lift",
    "NODE-STAIRS-PF2": "Stairs to Platform 2",
    "NODE-PF-1": "Platform 1",
    "NODE-PF-2": "Platform 2",
    "NODE-DETACHED-GATE": "Detached West Gate",
    "NODE-WAITING-ANNEX": "Waiting Hall Annex",
  };
  if (known[clean]) {
    return known[clean];
  }
  return clean
    .replace(/^NODE-/, "")
    .split("-")
    .map((part) => (part.length > 0 ? part[0] + part.slice(1).toLowerCase() : ""))
    .join(" ");
}
