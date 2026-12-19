/**
 * Shared TypeScript contracts mirroring backend Phase 3A HTTP API Gateway v2,
 * Command Lambda, Worker Lambda, ScenarioContext, EngineResult, and
 * ProvenanceEnvelope schemas (schema_version = "2.0.0").
 */

export const ENGINE_BUNDLE_VERSION = "2.0.0" as const;
export const DATASET_VERSION = "demo-corridor-v1" as const;

export type DataMode = "SIMULATED" | "ESTIMATED_SIMULATION" | "DEMO_DATA";
export type FreshnessStatus = "FRESH" | "STALE" | "UNKNOWN";

export type EngineName =
  | "FOGCAST"
  | "FOGBRIDGE"
  | "PLATFORMFLOW"
  | "JOURNEYGUARD"
  | "ALERT_GATE";

export type EngineStatus =
  | "OK"
  | "UNKNOWN"
  | "PASSENGER_INFO"
  | "REVIEW_REQUIRED"
  | "SUPPRESS"
  | "ERROR";

export type DisruptionSeverity = "LOW" | "MODERATE" | "HIGH" | "SEVERE";

export type ScenarioLifecycleState =
  | "ACCEPTED"
  | "PROCESSING"
  | "RETRY_PENDING"
  | "COMPLETE"
  | "FAILED";

export type PipelineStageName =
  | "COMMAND_ACCEPTED"
  | "EVENTBRIDGE_PUBLISH_ACCEPTED"
  | "EVENTBRIDGE_PUBLISH_FAILED"
  | "SQS_MESSAGE_RECEIVED"
  | "WORKER_STARTED"
  | "RETRY_PENDING"
  | "ENGINE_EXECUTION_COMPLETED"
  | "RESULTS_PERSISTED"
  | "SCENARIO_COMPLETED"
  | "SCENARIO_FAILED"
  | "SQS_DLQ_ARCHIVED"
  | "OPERATOR_RECOVERY_REQUESTED";

export type TransferRiskBand = "SAFE" | "TIGHT" | "AT_RISK" | "UNKNOWN";
export type PressureBand = "NORMAL" | "BUSY" | "HIGH" | "CRITICAL" | "UNKNOWN";
export type AlertGateDecision =
  | "PASSENGER_INFO"
  | "REVIEW_REQUIRED"
  | "SUPPRESS"
  | "UNKNOWN";

export type UnknownValue = "UNKNOWN";

export interface ProvenanceEnvelope {
  data_mode: DataMode;
  dataset_version: string;
  engine_bundle_version: string;
  generated_at: string; // UTC ISO-8601
  input_hash: string;
  freshness_status: FreshnessStatus;
  limitations: string[];
}

export interface OutputAttribution {
  source_id: string;
  source_timestamp: string | null;
  schema_version: string;
  engine_version: string;
  rule_id: string;
}

export interface DisruptionSpec {
  disruption_type: string;
  severity: DisruptionSeverity;
  seed_delay_minutes: number;
  origin_station_id: string;
  affected_service_id: string;
}

export interface PassengerRoutingPreferences {
  step_free_required: boolean;
  avoid_crowded_zones: boolean;
}

export interface PipelineTelemetryEntry {
  stage: PipelineStageName | string;
  timestamp: string;
  status: string;
  event_id?: string;
  eventbridge_event_id?: string;
  failure_reason_code?: string;
  reason_code?: string;
  attempt?: number;
  max_receive_count?: number;
  receive_count?: number;
  duration_ms?: number;
  alert_gate_decision?: string;
  message_id?: string;
}

export interface OperatorAcknowledgementEntry {
  action: "ACKNOWLEDGE" | "REPLAY_DUPLICATE_EVENT" | "REPROCESS_FAILED_SCENARIO" | string;
  acknowledged: boolean;
  acknowledged_at: string;
  acknowledged_by_role: string;
  note: string;
  replayed_event_id?: string;
  recovery_event_id?: string;
  eventbridge_event_id?: string;
}

export interface EngineResult<TResult = Record<string, unknown>>
  extends ProvenanceEnvelope,
    OutputAttribution {
  engine_name: EngineName;
  status: EngineStatus;
  result: TResult;
  explanation: string;
  warnings: string[];
  provenance?: ProvenanceEnvelope;
  attribution?: OutputAttribution;
}

export interface FogcastLegEstimate {
  service_id: string;
  leg_index: number;
  from_station_id: string;
  to_station_id: string;
  scheduled_departure_utc: string;
  scheduled_arrival_utc: string;
  predicted_departure_utc: string | null;
  predicted_arrival_utc: string | null;
  departure_delay_minutes: number | UnknownValue;
  estimated_delay_minutes: number | UnknownValue;
  scheduled_dwell_minutes: number;
  minimum_turnaround_minutes: number;
  status: string;
}

export interface FogcastResultPayload {
  affected_stations: string[];
  leg_estimates: FogcastLegEstimate[];
  propagation_parameters?: Record<string, unknown>;
}

export interface FogbridgeResultPayload {
  from_service_id: string;
  to_service_id: string;
  transfer_station_id: string;
  predicted_arrival_utc: string | null;
  connecting_departure_utc: string | null;
  remaining_transfer_minutes: number | UnknownValue;
  minimum_transfer_minutes: number | UnknownValue;
  buffer_after_minimum: number | UnknownValue;
  risk_band: TransferRiskBand;
  arithmetic_trace: string;
  threshold_disclaimer: string;
}

export interface PlatformflowZoneEstimate {
  station_id: string;
  zone_id: string;
  window_start_utc: string;
  window_end_utc: string;
  occupancy_baseline: number | UnknownValue;
  average_group_size: number | UnknownValue;
  estimated_exits_per_window: number | UnknownValue;
  arrivals_t: number;
  departures_t: number;
  raw_occupancy: number | UnknownValue;
  estimated_occupancy: number | UnknownValue;
  configured_capacity: number | UnknownValue;
  pressure_ratio: number | null;
  pressure_band: PressureBand;
  reason_code: string;
}

export interface PlatformflowResultPayload {
  window_minutes: number;
  field_units?: Record<string, string>;
  zone_estimates: PlatformflowZoneEstimate[];
}

export interface JourneyguardStep {
  edge_id: string;
  from_node: string;
  to_node: string;
  walk_minutes: number;
  crowd_preference_penalty: number;
  preference_cost: number;
  step_free: boolean;
  availability_status: string;
  target_zone_id: string;
  target_pressure_band: PressureBand;
  target_staffing_status: string;
}

export interface JourneyguardResultPayload {
  station_id: string;
  origin_node_id: string;
  destination_node_id: string;
  step_free_required: boolean;
  avoid_crowded_zones: boolean;
  route_status: string;
  reason_code: string;
  total_walk_minutes: number | null;
  total_preference_cost: number | null;
  steps: JourneyguardStep[];
  excluded_unknown_edges: string[];
  excluded_inaccessible_edges: string[];
  excluded_unavailable_edges: string[];
  penalty_note: string;
}

export interface AlertGateResultPayload {
  decision: AlertGateDecision;
  notification_eligible: boolean;
  dispatch_status: string;
  delivered: boolean;
  sns_transport_enabled: boolean;
  decision_table_version: string;
  priority_evaluated: number;
  reason_codes: string[];
  input_freshness_summary: Record<string, FreshnessStatus>;
  overall_freshness_status: FreshnessStatus;
  priority_4_flags: {
    material_risk: boolean;
    incomplete_context: boolean;
    triggered: boolean;
  };
  connection_notice: {
    included: boolean;
    risk_band: TransferRiskBand;
    remaining_transfer_minutes: number | UnknownValue;
    buffer_after_minimum: number | UnknownValue;
    summary: string;
  };
  route_guidance: {
    included: boolean;
    route_status: string;
    step_free_required: boolean;
    steps: JourneyguardStep[];
    excluded_unknown_edges: string[];
    note: string;
  };
  crowd_advisory: {
    included: boolean;
    pressure_status: string;
    zone_bands?: Record<string, PressureBand>;
    summary: string;
  };
}

export interface ScenarioBundleSummary extends ProvenanceEnvelope {
  scenario_id: string;
  event_id: string;
  state: ScenarioLifecycleState;
  alert_gate_decision: AlertGateDecision;
  notification_eligible: boolean;
  dispatch_status: string;
  fogbridge_risk_band: TransferRiskBand;
  journeyguard_route_status: string;
  duration_ms: number;
  provenance: ProvenanceEnvelope;
}

export interface ScenarioBundle {
  summary: ScenarioBundleSummary;
  engines: {
    fogcast: EngineResult<FogcastResultPayload>;
    fogbridge: EngineResult<FogbridgeResultPayload>;
    platformflow: EngineResult<PlatformflowResultPayload>;
    journeyguard: EngineResult<JourneyguardResultPayload>;
    alert_gate: EngineResult<AlertGateResultPayload>;
  };
}

export interface CreateScenarioRequest {
  corridor_id: string;
  occurred_at?: string;
  disruption: DisruptionSpec;
  passenger_routing_preferences: PassengerRoutingPreferences;
  origin_node_id: string;
  destination_node_id: string;
  station_graph_id?: string;
  data_mode?: DataMode;
  dataset_version?: string;
  engine_bundle_version?: string;
  include_unknown_fixtures?: boolean;
  service_source_timestamp?: string;
}

export interface CreateScenarioResponse extends ProvenanceEnvelope {
  scenario_id: string;
  state: ScenarioLifecycleState;
  event_id: string;
  eventbridge_event_id?: string;
  idempotent_replay?: boolean;
  pipeline_telemetry: PipelineTelemetryEntry[];
  provenance: ProvenanceEnvelope;
}

export interface ScenarioStatusResponse extends ProvenanceEnvelope {
  scenario_id: string;
  state: ScenarioLifecycleState;
  event_id?: string;
  corridor_id?: string;
  occurred_at?: string;
  created_at?: string;
  updated_at?: string;
  route_query?: {
    origin_node_id: string;
    destination_node_id: string;
  };
  pipeline_telemetry?: PipelineTelemetryEntry[];
  operator_acknowledgements?: OperatorAcknowledgementEntry[];
  failure_reason_code?: string;
  last_error_code?: string;
  retry_count?: number;
  max_receive_count?: number;
  dlq_archived?: boolean;
  dlq_archived_at?: string;
  bundle: ScenarioBundle | null;
  provenance: ProvenanceEnvelope;
}

export interface CorridorStationZoneSummary {
  station_id: string;
  station_name: string;
  fog_risk_profile?: string;
  zones: Array<{
    zone_id: string;
    zone_name?: string;
    configured_capacity: number | UnknownValue;
    capacity_source: string;
    source_id: string;
    source_timestamp: string | null;
  }>;
}

export interface CorridorServiceLeg {
  leg_index: number;
  from_station_id: string;
  to_station_id: string;
  scheduled_departure_utc: string;
  scheduled_arrival_utc: string;
  scheduled_dwell_minutes: number;
  minimum_turnaround_minutes: number;
}

export interface CorridorServiceSummary {
  service_id: string;
  service_name: string;
  legs: CorridorServiceLeg[];
}

export interface CorridorResponse extends ProvenanceEnvelope {
  corridor_id: string;
  corridor_name: string;
  stations: CorridorStationZoneSummary[];
  services: CorridorServiceSummary[];
  default_transfer_policy: Record<string, unknown>;
  provenance: ProvenanceEnvelope;
}

export interface StationZonesResponse extends ProvenanceEnvelope {
  corridor_id: string;
  station_id: string;
  station_name: string;
  fog_risk_profile?: string;
  zones: Array<{
    zone_id: string;
    zone_name?: string;
    configured_capacity: number | UnknownValue;
    capacity_source: string;
    baseline?: {
      occupancy_baseline: number | UnknownValue;
      average_group_size: number | UnknownValue;
      estimated_exits_per_window: number | UnknownValue;
      source_timestamp: string | null;
    } | null;
  }>;
  provenance: ProvenanceEnvelope;
}

export interface OperatorScenarioIndexItem {
  scenario_id: string;
  event_id?: string;
  corridor_id: string;
  occurred_at: string;
  state: ScenarioLifecycleState;
  freshness_status: FreshnessStatus;
  alert_gate_decision?: AlertGateDecision;
  failure_reason_code?: string;
  last_error_code?: string;
  retry_count?: number;
  dlq_archived?: boolean;
  updated_at: string;
}

export interface DlqArchiveItem {
  scenario_id: string;
  event_id: string;
  message_id: string;
  receive_count: number;
  reason_code: string;
  dlq_origin?: string;
  eventbridge_failure?: Record<string, string>;
  archived_at: string;
}

export interface OperatorOverviewResponse extends ProvenanceEnvelope {
  scenarios: OperatorScenarioIndexItem[];
  count: number;
  failed_count: number;
  retry_pending_count: number;
  dlq_status: {
    configured: boolean;
    status: string;
    approximate_messages?: number;
    approximate_in_flight?: number;
    archived_dlq_count: number;
    dlq_exhausted_scenarios: DlqArchiveItem[];
    exhausted_detected: boolean;
  };
  provenance: ProvenanceEnvelope;
}

export interface OperatorAcknowledgeRequest {
  action: "ACKNOWLEDGE" | "REPLAY_DUPLICATE_EVENT" | "REPROCESS_FAILED_SCENARIO";
  note: string;
}

export interface OperatorAcknowledgeResponse extends ProvenanceEnvelope {
  scenario_id: string;
  acknowledged: boolean;
  acknowledged_at: string;
  acknowledged_by_role: string;
  note: string;
  action: string;
  state?: ScenarioLifecycleState;
  replayed_event_id?: string;
  recovery_event_id?: string;
  eventbridge_event_id?: string;
  provenance: ProvenanceEnvelope;
}

export interface PublicErrorResponse {
  error: {
    code: string;
    message: string;
  };
  provenance?: ProvenanceEnvelope;
}

/* ---------- RAILFROST 3.0 Autonomous Simulation, ML, AI & Isolated Passenger Contracts ---------- */

export const SIMULATION_BUNDLE_VERSION = "3.0.0" as const;
export const SIMULATION_DATASET_VERSION = "demo-corridor-v2" as const;
export const DEFAULT_SIMULATION_MAX_CYCLES = 6;
export const MAX_SIMULATION_CYCLES_CAP = 20;
export const MIN_SIMULATION_INTERVAL_SECONDS = 60;

export type SimulationRunState =
  | "RUNNING"
  | "PAUSED"
  | "STOPPING"
  | "RECOVERY_REQUIRED"
  | "COMPLETED"
  | "ABORTED"
  | "FAILED";

export interface IncidentTemplateDisruption {
  disruption_type: string;
  affected_service_id: string;
  origin_station_id: string;
  seed_delay_minutes: number;
}

export interface IncidentTemplateSpec {
  template_id: string;
  title: string;
  category?: string;
  severity: DisruptionSeverity | string;
  disruptions: IncidentTemplateDisruption[];
  platform_surge: Record<string, number>;
  lift_pf2_status: "AVAILABLE" | "UNAVAILABLE" | "UNKNOWN" | string;
  include_unknown_annex: boolean;
  stale_telemetry: boolean;
  unknown_transfer_policy?: boolean;
  unknown_pf2_baseline?: boolean;
  conflicting_source?: boolean;
  scenario_category?: string;
  composition_mode?: "SEED_TEMPLATE" | "DYNAMIC_COMPOSED" | string;
}

export interface PassengerCohortSpec {
  cohort_id: string;
  label: string;
  passenger_count: number;
  from_service_id: string;
  to_service_id: string | null;
  transfer_link_id?: string | null;
  platform_zone_id: string;
  origin_node_id: string;
  destination_node_id: string;
  step_free_required: boolean;
  avoid_crowded_zones: boolean;
}

export interface TrainForecastSummary {
  service_id: string;
  service_name?: string;
  disrupted: boolean;
  seed_delay_minutes: number;
  predicted_hub_delay_minutes: number;
  leg_count: number;
  mean_dwell_minutes: number;
}

export interface PlatformSummary {
  station_id: string;
  zone_id: string;
  pressure_band: PressureBand | string;
  pressure_ratio: number | null;
  estimated_occupancy: number | UnknownValue;
  configured_capacity: number | UnknownValue;
}

export interface SageMakerPredictionRow {
  service_id: string;
  predicted_delay_minutes: number | UnknownValue;
  simulated_delay_minutes: number | UnknownValue;
  signed_error_minutes: number | null;
  abs_error_minutes: number | null;
  interval_low_minutes: number | UnknownValue;
  interval_high_minutes: number | UnknownValue;
  within_prediction_band: boolean | null;
  confidence_score: number | UnknownValue;
}

export interface SageMakerBatchResult {
  status: string;
  endpoint_name: string;
  model_version: string;
  feature_schema_version?: string;
  predicted_at: string;
  batch_size: number;
  invocation_count: number;
  reason_code?: string;
  predictions: SageMakerPredictionRow[];
  error_metrics: {
    mae_minutes: number | UnknownValue;
    rmse_minutes: number | UnknownValue;
    interval_coverage: number | UnknownValue;
    mean_confidence: number | UnknownValue;
  };
  limitation_notice: string;
}

export interface BedrockCycleAnalysis {
  director_source: string;
  model_id: string;
  composition_mode?: "SEED_TEMPLATE" | "DYNAMIC_COMPOSED" | string;
  analyst_summary?: string;
  executive_summary?: string;
  incident_explanation?: string;
  evidence_findings?: string[];
  discrepancies?: string[];
  discrepancies_identified?: string[];
  uncertainty_notes?: string[];
  weaknesses_identified?: string[];
  missing_evidence?: string[];
  limitations?: string[];
  limitations_disclosed?: string[];
  recommended_simulation_adjustments?: string[];
  recalled_playbooks?: Array<{ playbook_id?: string; template_id?: string; validation_status?: string }>;
  recalled_playbook_ids?: string[];
  recalled_playbook_evaluations?: Array<{
    playbook_id: string;
    template_id: string;
    validation_status: string;
    applicable: boolean;
    reason: string;
  }>;
  next_selection_rationale?: string;
  next_cycle_plan?: {
    template_id: string;
    title: string;
    severity: string;
    scenario_category?: string;
    composition_mode?: string;
    rationale?: string;
    director_source: string;
    candidate_adjustment?: {
      dwell_absorption_bonus_minutes: number;
      staggered_boarding_relief_ratio: number;
      pre_transfer_advisory_lead_minutes: number;
      adjustment_version: string;
    };
  } | null;
}

export interface CandidateComparisonResult {
  adjustment_tested: Record<string, unknown>;
  baseline_metrics: Record<string, number | UnknownValue>;
  candidate_metrics: Record<string, number | UnknownValue>;
  deltas: {
    mean_train_delay_minutes_delta: number;
    at_risk_passengers_delta: number;
    eligible_notice_passengers_delta: number;
    step_free_verified_passengers_delta: number;
    max_platform_pressure_ratio_delta: number | UnknownValue;
  };
  recalled_playbook_id?: string | null;
  recalled_playbook_evaluations?: Array<{
    playbook_id: string;
    template_id: string;
    validation_status: string;
    applicable: boolean;
    reason: string;
  }>;
  improvement_validated: boolean;
  safety_note: string;
}

export interface SimulationCycleRecord {
  cycle_index: number;
  artifacts: {
    META?: Record<string, unknown>;
    STATE?: {
      plan: IncidentTemplateSpec & { incident_fingerprint?: string; director_source?: string };
      trains: TrainForecastSummary[];
      platforms: PlatformSummary[];
      passenger_summary: Record<string, number>;
      cohort_outcomes: Array<Record<string, unknown>>;
    };
    "ENGINE#FOGCAST"?: Record<string, unknown>;
    "ENGINE#FOGBRIDGE"?: Record<string, unknown>;
    "ENGINE#PLATFORMFLOW"?: Record<string, unknown>;
    "ENGINE#JOURNEYGUARD"?: Record<string, unknown>;
    "ENGINE#ALERT_GATE"?: Record<string, unknown>;
    "ML#SAGEMAKER"?: SageMakerBatchResult;
    "AI#BEDROCK"?: BedrockCycleAnalysis;
    "IMPROVEMENT#COMPARISON"?: CandidateComparisonResult;
  };
}

export interface SimulationRunMeta {
  run_id: string;
  corridor_id: string;
  state: SimulationRunState;
  state_version?: number;
  stop_requested: boolean;
  current_cycle: number;
  max_cycles: number;
  interval_seconds: number;
  started_at: string;
  updated_at: string;
  persisted_at?: string;
  covered_template_ids?: string[];
  latest_passenger_view?: PassengerSafeAdvisory;
}

export interface ValidatedPlaybookRecord {
  playbook_id: string;
  template_id: string;
  incident_fingerprint: string;
  incident_type?: string;
  affected_services?: string[];
  validation_status?: "VALIDATED" | "REJECTED_NO_GAIN" | "NOT_APPLICABLE" | string;
  applicable_conditions?: Record<string, unknown>;
  adjustment: Record<string, unknown>;
  deltas: Record<string, unknown>;
  model_version?: string;
  ruleset_version?: string;
  validated_at: string;
  source_run_id: string;
  source_cycle_index: number;
}

export interface SimulationCycleDlqRecord {
  dlq_sk?: string;
  entity_type?: string;
  dlq_classification?: string;
  dlq_origin?: string;
  run_id: string;
  cycle_event_id: string;
  cycle_index: number;
  state_version?: number;
  receive_count: number;
  reason_code: string;
  archived_at: string;
  recovery_status?: string;
  manual_recovery_required?: boolean;
  recovered_at?: string;
}

export interface SimulationCatalogResponse extends ProvenanceEnvelope {
  runs: SimulationRunMeta[];
  validated_playbooks: ValidatedPlaybookRecord[];
  dlq_simulation_cycles?: SimulationCycleDlqRecord[];
  incident_templates: IncidentTemplateSpec[];
  passenger_cohorts: {
    total_passengers?: number;
    cohorts?: PassengerCohortSpec[];
  };
  services: Array<Record<string, unknown>>;
  stations: Array<Record<string, unknown>>;
}

export interface SimulationRunBundleResponse extends ProvenanceEnvelope {
  meta: SimulationRunMeta;
  cycles: SimulationCycleRecord[];
}

export interface StartSimulationRequest {
  max_cycles: number;
  interval_seconds: number;
  initial_template_id: string;
}

export interface StartSimulationResponse extends ProvenanceEnvelope {
  run_id: string;
  corridor_id: string;
  state: SimulationRunState;
  current_cycle: number;
  max_cycles: number;
  interval_seconds: number;
  initial_template_id: string;
  first_cycle_event_id: string;
}

export interface StopSimulationResponse extends ProvenanceEnvelope {
  run_id: string;
  state: SimulationRunState;
  stop_requested: boolean;
  current_cycle: number;
  max_cycles: number;
  updated_at: string;
}

export interface PauseResumeSimulationResponse extends ProvenanceEnvelope {
  run_id: string;
  state: SimulationRunState;
  state_version?: number;
  current_cycle: number;
  max_cycles: number;
  next_cycle_index?: number;
  next_cycle_event_id?: string;
  dispatch_status?: string;
  updated_at: string;
  persisted_at?: string;
}

export interface PassengerSafeAdvisory {
  occurred_at: string;
  incident_title: string;
  severity: string;
  freshness_status: FreshnessStatus | string;
  stale_warning?: string | null;
  service_updates: Array<{
    service_label?: string;
    service_id?: string;
    service_name?: string;
    predicted_hub_delay_minutes?: number | UnknownValue;
    predicted_arrival_utc?: string;
  }>;
  transfer_status: string;
  transfer_explanation: string;
  crowding_summary?: string;
  platform_crowding?: Array<{
    area_label?: string;
    crowding_label: string;
    pressure_band?: string;
  }>;
  accessible_route_status: string;
  accessibility_state?: string;
  accessible_route_explanation: string;
  verified_path_steps?: Array<{
    from_label: string;
    to_label: string;
    walk_minutes?: number | null;
  }>;
  passenger_information_allowed: boolean;
  passenger_guidance_headline: string;
  passenger_guidance_detail: string;
  data_disclaimer: string;
}

export interface PassengerJourneySelectionLegInput {
  trip_instance_id: string;
  service_date: string;
  board_stop_id: string;
  board_stop_sequence: number;
  alight_stop_id: string;
  alight_stop_sequence: number;
}

export interface PassengerJourneySelectionRequest {
  legs: PassengerJourneySelectionLegInput[];
}

export type PassengerJourneySelectionPayload =
  | PassengerJourneySelectionLegInput
  | PassengerJourneySelectionRequest;

export interface PassengerJourneyLegRecord
  extends PassengerJourneySelectionLegInput {
  leg_id: string;
  journey_id: string;
  leg_order: number;
  service_id: string;
  source_id: string;
  schedule_status: string;
  realtime_status: string;
  schedule_version?: string;
}

export interface PassengerJourneyConnectionRecord {
  connection_id: string;
  journey_id: string;
  connection_order: number;
  from_leg_id: string;
  to_leg_id: string;
  transfer_station_id?: string;
  minimum_transfer_minutes: number | "UNKNOWN";
  available_transfer_minutes: number | null;
  status: string;
  policy_status?: string;
  connecting_departure_utc?: string | null;
  policy_source_id?: string | null;
  policy_source_timestamp?: string | null;
  reason_codes?: string[];
}

export interface PassengerItineraryRecord {
  journey_id: string;
  journey_schema_version?: number;
  status: string;
  leg_count: number;
  connection_count: number;
  schedule_status: string;
  realtime_status: string;
  legs: PassengerJourneyLegRecord[];
  connections: PassengerJourneyConnectionRecord[];
  [key: string]: unknown;
}

export interface PassengerJourneySelectionResponse {
  journey: PassengerItineraryRecord;
  data_mode: "SYNTHETIC";
  realtime_status: string;
}

export interface PassengerJourneySummary {
  run_id: string;
  corridor_label?: string;
  corridor_id?: string;
  state: string;
  state_version?: number;
  updated_at: string;
  persisted_at?: string;
  joined: boolean;
  joined_at?: string;
  step_free_required?: boolean;
  avoid_crowded_zones?: boolean;
  passenger_advisory: PassengerSafeAdvisory | null;
  synthetic_disclosure: string;
}

export interface PassengerJourneysResponse {
  journeys: PassengerJourneySummary[];
  data_mode: "SYNTHETIC";
  synthetic_disclosure: string;
}

export interface PassengerItinerariesResponse {
  itineraries: PassengerItineraryRecord[];
  data_mode: "SYNTHETIC";
  synthetic_disclosure: string;
}

export interface PassengerItineraryResponse {
  journey: PassengerItineraryRecord;
  data_mode: "SYNTHETIC";
  realtime_status: string;
  synthetic_disclosure: string;
}

export function formatUtcToIstLabel(utcIsoTimestamp: string | null | undefined): string {
  if (!utcIsoTimestamp) {
    return "UNKNOWN";
  }
  const parsed = new Date(utcIsoTimestamp);
  if (Number.isNaN(parsed.getTime())) {
    return "UNKNOWN";
  }
  return (
    new Intl.DateTimeFormat("en-IN", {
      timeZone: "Asia/Kolkata",
      dateStyle: "medium",
      timeStyle: "medium",
      hour12: false,
    }).format(parsed) + " IST"
  );
}
