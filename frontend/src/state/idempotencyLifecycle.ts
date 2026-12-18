import type { CreateScenarioRequest } from "../api/contracts";

function canonicalizeValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(canonicalizeValue);
  }
  if (value && typeof value === "object") {
    const sorted: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
      const child = (value as Record<string, unknown>)[key];
      if (child !== undefined) {
        sorted[key] = canonicalizeValue(child);
      }
    }
    return sorted;
  }
  return value;
}

export function buildSubmissionFingerprint(payload: CreateScenarioRequest): string {
  return JSON.stringify(canonicalizeValue(payload));
}

let fallbackCounter = 0;

/**
 * Generates an opaque, PII-free Idempotency-Key conforming to backend
 * validate_opaque_id rules (^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$).
 */
export function generateUniqueIdempotencyKey(): string {
  fallbackCounter += 1;
  const ts = Date.now().toString(36);
  const seq = fallbackCounter.toString(36);
  if (typeof globalThis.crypto?.getRandomValues === "function") {
    const bytes = new Uint8Array(6);
    globalThis.crypto.getRandomValues(bytes);
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `idem_${ts}_${hex}_${seq}`.slice(0, 64);
  }
  const rand = Math.floor(Math.random() * 0xffffffff)
    .toString(16)
    .padStart(8, "0");
  return `idem_${ts}_${rand}_${seq}`.slice(0, 64);
}

export interface IdempotencyTrackerState {
  fingerprint: string;
  activeKey: string;
  isManualOverride: boolean;
  lastSubmittedFingerprint: string | null;
  lastSubmittedKey: string | null;
  conflictBlocked: boolean;
}

export function createInitialIdempotencyState(
  initialPayload: CreateScenarioRequest
): IdempotencyTrackerState {
  return {
    fingerprint: buildSubmissionFingerprint(initialPayload),
    activeKey: generateUniqueIdempotencyKey(),
    isManualOverride: false,
    lastSubmittedFingerprint: null,
    lastSubmittedKey: null,
    conflictBlocked: false,
  };
}

/**
 * Synchronize Idempotency-Key when form inputs change:
 * - Identical inputs preserve their active key so safe retries deduplicate.
 * - Any change in scenario inputs assigns a fresh unique key and clears any
 *   binding to a previously submitted key, preventing accidental 409 conflicts.
 */
export function syncIdempotencyForPayload(
  prev: IdempotencyTrackerState,
  nextPayload: CreateScenarioRequest
): IdempotencyTrackerState {
  const nextFp = buildSubmissionFingerprint(nextPayload);
  if (nextFp === prev.fingerprint) {
    return prev;
  }
  return {
    fingerprint: nextFp,
    activeKey: generateUniqueIdempotencyKey(),
    isManualOverride: false,
    lastSubmittedFingerprint: prev.lastSubmittedFingerprint,
    lastSubmittedKey: prev.lastSubmittedKey,
    conflictBlocked: false,
  };
}

export function markIdempotencySubmitted(
  prev: IdempotencyTrackerState,
  payload: CreateScenarioRequest,
  keyUsed: string
): IdempotencyTrackerState {
  const fp = buildSubmissionFingerprint(payload);
  return {
    ...prev,
    fingerprint: fp,
    activeKey: keyUsed,
    lastSubmittedFingerprint: fp,
    lastSubmittedKey: keyUsed,
    conflictBlocked: false,
  };
}

export function markIdempotencyConflict(
  prev: IdempotencyTrackerState
): IdempotencyTrackerState {
  return {
    ...prev,
    conflictBlocked: true,
  };
}

export function rotateIdempotencyKeyManually(
  prev: IdempotencyTrackerState
): IdempotencyTrackerState {
  return {
    ...prev,
    activeKey: generateUniqueIdempotencyKey(),
    isManualOverride: false,
    conflictBlocked: false,
  };
}
