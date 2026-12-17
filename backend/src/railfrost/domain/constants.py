"""Domain constants, locked version identifiers, and enumerations for RAILFROST."""

from enum import StrEnum

ENGINE_BUNDLE_VERSION = "2.0.0"
DATASET_VERSION = "demo-corridor-v1"
SCHEMA_VERSION = "2.0.0"
UNKNOWN_VALUE = "UNKNOWN"

DEFAULT_MAX_SOURCE_AGE_SECONDS = 900
DEFAULT_MAX_FUTURE_SKEW_SECONDS = 60
DYNAMODB_TTL_DAYS = 7
DYNAMODB_MAX_SAFE_ITEM_BYTES = 350_000
MAX_HTTP_PAYLOAD_BYTES = 65_536
EVENT_SOURCE_COMMAND = "railfrost.command"
DEFAULT_SQS_MAX_RECEIVE_COUNT = 3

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
