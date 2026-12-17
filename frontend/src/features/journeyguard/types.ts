import type { UnknownValue } from "../../api/contracts";

export type RouteStatus =
  | "ROUTE_FOUND"
  | "NO_KNOWN_STEP_FREE_ROUTE"
  | UnknownValue;

export interface JourneyguardStep {
  edge_id: string;
  from_node: string;
  to_node: string;
  walk_minutes: number;
  step_free: boolean;
  availability_status: "AVAILABLE" | "UNAVAILABLE" | UnknownValue;
}

export interface JourneyguardPayload {
  route_status: RouteStatus;
  total_walk_minutes: number | null;
  steps: JourneyguardStep[];
  excluded_unknown_edges: string[];
  excluded_inaccessible_edges: string[];
}
