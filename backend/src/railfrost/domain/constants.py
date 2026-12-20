"""Domain constants, locked version identifiers, and enumerations for RAILFROST."""

from enum import StrEnum

ENGINE_BUNDLE_VERSION = "2.0.0"
DATASET_VERSION = "demo-corridor-v1"
SCHEMA_VERSION = "2.0.0"
SIMULATION_BUNDLE_VERSION = "3.0.0"
SIMULATION_DATASET_VERSION = "demo-corridor-v2"
SIMULATION_SCHEMA_VERSION = "3.0.0"
UNKNOWN_VALUE = "UNKNOWN"

DEFAULT_MAX_SOURCE_AGE_SECONDS = 900
DEFAULT_MAX_FUTURE_SKEW_SECONDS = 60
DYNAMODB_TTL_DAYS = 7
DYNAMODB_MAX_SAFE_ITEM_BYTES = 350_000
MAX_HTTP_PAYLOAD_BYTES = 65_536
EVENT_SOURCE_COMMAND = "railfrost.command"
DEFAULT_SQS_MAX_RECEIVE_COUNT = 5

DEFAULT_SIMULATION_MAX_CYCLES = 6
MAX_SIMULATION_CYCLES_CAP = 20
MIN_SIMULATION_INTERVAL_SECONDS = 60
MAX_SIMULATION_INTERVAL_SECONDS = 900
MAX_DAILY_SIMULATION_RUNS = 10
MAX_DAILY_SIMULATION_RUNS_CEILING = 25
MAX_DAILY_SIMULATION_CYCLES = 60
MAX_DAILY_SIMULATION_CYCLES_CEILING = 120
MAX_DAILY_AI_CALLS = 60
MAX_DAILY_AI_CALLS_CEILING = 120
MAX_MONTHLY_SIMULATION_CYCLES = 300
MAX_MONTHLY_SIMULATION_CYCLES_CEILING = 600
MAX_MONTHLY_AI_CALLS = 300
MAX_MONTHLY_AI_CALLS_CEILING = 600
DYNAMODB_QUOTA_MONTHLY_TTL_DAYS = 35
MAX_JUDGE_SCENARIOS_PER_DAY = 5
MAX_JUDGE_SCENARIOS_PER_DAY_CEILING = 10
MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY = 50
MAX_GLOBAL_JUDGE_SCENARIOS_PER_DAY_CEILING = 250
MAX_JUDGE_CONCURRENT_EXECUTIONS = 2
MAX_JUDGE_CONCURRENT_EXECUTIONS_CEILING = 3
SYNTHETIC_PASSENGER_COHORT_TOTAL = 500
REQUIRED_TRAIN_SERVICES_COUNT = 5
REQUIRED_PLATFORMS_COUNT = 2
REQUIRED_INCIDENT_TEMPLATES_COUNT = 20

OPERATOR_CODE_EXPIRY_SECONDS = 600
OPERATOR_CODE_MAX_ATTEMPTS = 5

# Forbidden personal and medical fields enforced across all passenger inputs.
FORBIDDEN_PII_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "full_name",
        "passenger_name",
        "user_name",
        "username",
        "phone",
        "phone_number",
        "mobile",
        "email",
        "pnr",
        "ticket",
        "ticket_id",
        "ticket_number",
        "gps",
        "latitude",
        "longitude",
        "lat",
        "lon",
        "exact_location",
        "coordinates",
        "disability",
        "disability_diagnosis",
        "diagnosis",
        "medical_condition",
        "aadhaar",
        "government_id",
        "face_id",
    }
)

# Token-level markers rejected when appearing in snake_case / camelCase keys (without false-positiving station_name).
FORBIDDEN_PII_TOKENS: frozenset[str] = frozenset(
    {
        "pnr",
        "phone",
        "mobile",
        "email",
        "gps",
        "latitude",
        "longitude",
        "aadhaar",
        "diagnosis",
        "medical",
        "disability",
        "ticket",
        "face_id",
        "passenger_name",
        "full_name",
    }
)


class DataMode(StrEnum):
    """Permitted provenance data modes."""

    SIMULATED = "SIMULATED"
    ESTIMATED_SIMULATION = "ESTIMATED_SIMULATION"
    DEMO_DATA = "DEMO_DATA"


class FreshnessStatus(StrEnum):
    """Explicit freshness policy classification."""

    FRESH = "FRESH"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"


class EngineName(StrEnum):
    """Locked deterministic module identifiers."""

    FOGCAST = "FOGCAST"
    FOGBRIDGE = "FOGBRIDGE"
    PLATFORMFLOW = "PLATFORMFLOW"
    JOURNEYGUARD = "JOURNEYGUARD"
    ALERT_GATE = "ALERT_GATE"


class EngineStatus(StrEnum):
    """Normalized execution status emitted by EngineResult."""

    OK = "OK"
    UNKNOWN = "UNKNOWN"
    PASSENGER_INFO = "PASSENGER_INFO"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    SUPPRESS = "SUPPRESS"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ERROR = "ERROR"


class DisruptionSeverity(StrEnum):
    """Configurable winter fog disruption severity bands."""

    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    SEVERE = "SEVERE"


class ScenarioLifecycleState(StrEnum):
    """Async scenario lifecycle states exposed via API and DynamoDB META."""

    ACCEPTED = "ACCEPTED"
    PROCESSING = "PROCESSING"
    RETRY_PENDING = "RETRY_PENDING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class TransferRiskBand(StrEnum):
    """FOGBRIDGE prototype transfer risk bands."""

    SAFE = "SAFE"
    TIGHT = "TIGHT"
    AT_RISK = "AT_RISK"
    UNKNOWN = "UNKNOWN"


class PressureBand(StrEnum):
    """PLATFORMFLOW station-zone pressure bands."""

    NORMAL = "NORMAL"
    BUSY = "BUSY"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class FacilityAvailability(StrEnum):
    """Station facility or edge availability states."""

    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class AlertGateDecision(StrEnum):
    """Alert Gate eligibility outcomes."""

    PASSENGER_INFO = "PASSENGER_INFO"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    SUPPRESS = "SUPPRESS"
    UNKNOWN = "UNKNOWN"


class PipelineStage(StrEnum):
    """Truthful AWS backend pipeline execution stages."""

    COMMAND_ACCEPTED = "COMMAND_ACCEPTED"
    EVENTBRIDGE_PUBLISH_ACCEPTED = "EVENTBRIDGE_PUBLISH_ACCEPTED"
    EVENTBRIDGE_PUBLISH_FAILED = "EVENTBRIDGE_PUBLISH_FAILED"
    SQS_MESSAGE_RECEIVED = "SQS_MESSAGE_RECEIVED"
    WORKER_STARTED = "WORKER_STARTED"
    RETRY_PENDING = "RETRY_PENDING"
    ENGINE_EXECUTION_COMPLETED = "ENGINE_EXECUTION_COMPLETED"
    RESULTS_PERSISTED = "RESULTS_PERSISTED"
    SCENARIO_COMPLETED = "SCENARIO_COMPLETED"
    SCENARIO_FAILED = "SCENARIO_FAILED"
    SQS_DLQ_ARCHIVED = "SQS_DLQ_ARCHIVED"
    OPERATOR_RECOVERY_REQUESTED = "OPERATOR_RECOVERY_REQUESTED"


class SimulationRunState(StrEnum):
    """Autonomous multi-cycle RAILFROST 3.0 simulation run lifecycle states."""

    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPING = "STOPPING"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"


class SimulationCycleStage(StrEnum):
    """Step stages executed inside a bounded autonomous cycle."""

    CYCLE_SCHEDULED = "CYCLE_SCHEDULED"
    STATE_GENERATED = "STATE_GENERATED"
    ENGINES_COMPLETED = "ENGINES_COMPLETED"
    SAGEMAKER_INFERRED = "SAGEMAKER_INFERRED"
    CANDIDATE_EVALUATED = "CANDIDATE_EVALUATED"
    BEDROCK_ANALYZED = "BEDROCK_ANALYZED"
    CYCLE_PERSISTED = "CYCLE_PERSISTED"
    NEXT_CYCLE_ENQUEUED = "NEXT_CYCLE_ENQUEUED"
    RUN_FINISHED = "RUN_FINISHED"
