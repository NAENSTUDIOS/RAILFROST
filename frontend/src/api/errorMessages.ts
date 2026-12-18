import { RailfrostApiError } from "./client";

export type ErrorCategory = "auth" | "conflict" | "validation" | "network" | "server";

export interface TranslatedApiError {
  title: string;
  userMessage: string;
  passengerMessage: string;
  technicalSummary?: string;
  category: ErrorCategory;
  isRetryable: boolean;
  isIdempotencyConflict: boolean;
}

/**
 * Translate raw AWS/HTTP error codes into calm, plain-language user feedback
 * while isolating technical identifiers to operator diagnostics only.
 */
export function translateApiError(error: unknown): TranslatedApiError {
  if (!(error instanceof RailfrostApiError)) {
    return {
      title: "Unable to Reach Disruption Service",
      userMessage:
        "An unexpected communication issue interrupted your request. Please try again in a moment.",
      passengerMessage:
        "Live journey updates are temporarily unavailable. Please check station boards or ask staff.",
      category: "server",
      isRetryable: true,
      isIdempotencyConflict: false,
    };
  }

  const tech = `HTTP ${error.statusCode || "NET"} · ${error.errorCode}`;

  if (error.errorCode === "AUTHENTICATION_REQUIRED" || error.statusCode === 401) {
    return {
      title: "Cognito Sign-In Required",
      userMessage:
        "Unlock with a designated operator access code (ALLOW_CUSTOM_AUTH) before submitting a scenario. Anonymous submissions are blocked.",
      passengerMessage:
        "Scenario updates require authorized operator sign-in. You can still view completed journey links shared by operations.",
      technicalSummary: tech,
      category: "auth",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (
    error.errorCode === "OPERATOR_GROUP_REQUIRED" ||
    error.errorCode === "OPERATOR_CLIENT_REQUIRED" ||
    error.errorCode === "DESIGNATED_OPERATOR_REQUIRED" ||
    error.statusCode === 403
  ) {
    return {
      title: "Operator Permission Required",
      userMessage:
        "Your signed-in session does not match the designated operator identity, 'operator' group, and Command Center CUSTOM_AUTH client required for scenario submission and station command actions.",
      passengerMessage:
        "This view shows passenger information only. Station management controls require designated operator access.",
      technicalSummary: tech,
      category: "auth",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "IDEMPOTENCY_KEY_CONFLICT") {
    return {
      title: "Submission Paused — Request Key Already Used",
      userMessage:
        "The active request key was already used with different scenario settings, so this submission was blocked to prevent duplicate or mismatched processing. Generate a fresh request key below before submitting again.",
      passengerMessage:
        "Your updated request could not be processed with a reused reference. Please ask staff or start a fresh check.",
      technicalSummary: tech,
      category: "conflict",
      isRetryable: false,
      isIdempotencyConflict: true,
    };
  }

  if (error.errorCode === "IDEMPOTENCY_PRIOR_FAILED") {
    return {
      title: "Previous Request Key Linked to Failed Run",
      userMessage:
        "The current request key belongs to a failed attempt. Generate a fresh request key before submitting a new scenario.",
      passengerMessage:
        "This journey request could not be completed. Please try checking again shortly.",
      technicalSummary: tech,
      category: "conflict",
      isRetryable: false,
      isIdempotencyConflict: true,
    };
  }

  if (error.statusCode === 409) {
    return {
      title: "Scenario State Conflict",
      userMessage: error.message,
      passengerMessage: "This journey status changed while loading. Refreshing may help.",
      technicalSummary: tech,
      category: "conflict",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "PASSENGER_GROUP_REQUIRED" || error.errorCode === "PASSENGER_JOURNEY_NOT_JOINED") {
    return {
      title: "Passenger Account Isolation Enforced",
      userMessage: error.message,
      passengerMessage:
        "Please sign in with your passenger account and enter your Journey Access Code to view this corridor update.",
      technicalSummary: tech,
      category: "auth",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "INVALID_JOURNEY_ACCESS_CODE") {
    return {
      title: "Journey Access Code Not Found",
      userMessage: "The entered Journey Access Code does not match an active or published simulation run.",
      passengerMessage:
        "We could not match that Journey Access Code. Please verify the code shared by station support.",
      technicalSummary: tech,
      category: "validation",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "SIMULATION_RUN_ALREADY_ACTIVE") {
    return {
      title: "Active Autonomous Simulation Already Running",
      userMessage:
        "Only one autonomous simulation run executes at a time to protect service limits and AWS spend. Stop or wait for the current run before starting another.",
      passengerMessage: "A corridor simulation is currently active.",
      technicalSummary: tech,
      category: "conflict",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (
    error.errorCode === "CUMULATIVE_SIMULATION_QUOTA_EXCEEDED" ||
    error.errorCode === "CUMULATIVE_AI_QUOTA_EXCEEDED" ||
    error.statusCode === 429
  ) {
    return {
      title: "Configured Cumulative AI / Cycle Safeguard Reached",
      userMessage:
        "Daily or monthly cumulative simulation / Bedrock / SageMaker hard budget limits were reached. Execution halted safely without invoking paid AI models.",
      passengerMessage: "Automated corridor simulation updates are paused cleanly for budget safety.",
      technicalSummary: tech,
      category: "conflict",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "FORBIDDEN_PII_FIELD") {
    return {
      title: "Privacy Protection Blocked Request",
      userMessage:
        "Personal or medical terms (such as phone numbers, PNRs, emails, names, GPS coordinates, or medical terms) are not permitted.",
      passengerMessage:
        "Please avoid entering personal details. Only corridor and accessibility preferences are used.",
      technicalSummary: tech,
      category: "validation",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.statusCode === 404) {
    return {
      title: "Scenario Not Found",
      userMessage: "No matching scenario record exists or its 7-day retention period has expired.",
      passengerMessage: "That journey reference could not be found or is no longer active.",
      technicalSummary: tech,
      category: "validation",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "API_BASE_URL_UNCONFIGURED") {
    return {
      title: "AWS Backend Endpoint Not Configured",
      userMessage:
        "This local build does not have an AWS API URL configured yet. Set VITE_RAILFROST_API_BASE_URL to connect to a deployed stack.",
      passengerMessage:
        "Live corridor updates are offline in this preview build.",
      technicalSummary: tech,
      category: "network",
      isRetryable: false,
      isIdempotencyConflict: false,
    };
  }

  if (error.errorCode === "REQUEST_TIMEOUT" || error.errorCode === "NETWORK_ERROR" || error.isRetryable) {
    return {
      title: "Temporary Connection Issue",
      userMessage:
        "The corridor service did not respond in time or experienced transient load. You can safely retry the same submission with its preserved request key.",
      passengerMessage:
        "Live journey updates are delayed right now. Please check station departure boards while reconnecting.",
      technicalSummary: tech,
      category: "network",
      isRetryable: true,
      isIdempotencyConflict: false,
    };
  }

  return {
    title: "Request Could Not Be Completed",
    userMessage: error.message || "Validation or processing could not be completed for these inputs.",
    passengerMessage:
      "Journey updates are temporarily unavailable. Please refer to station staff and display boards.",
    technicalSummary: tech,
    category: error.statusCode >= 500 ? "server" : "validation",
    isRetryable: error.statusCode >= 500,
    isIdempotencyConflict: false,
  };
}
