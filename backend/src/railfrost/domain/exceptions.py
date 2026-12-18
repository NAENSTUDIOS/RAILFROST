"""Safe domain, contract, and AWS adapter exceptions for RAILFROST."""


class RailfrostError(ValueError):
    """Base error carrying a safe, public error code without internal details."""

    def __init__(self, error_code: str, public_message: str) -> None:
        super().__init__(public_message)
        self.error_code = error_code
        self.public_message = public_message


class ContractValidationError(RailfrostError):
    """Raised when an input payload violates schema or domain invariants."""


class TimestampValidationError(ContractValidationError):
    """Raised when an ISO-8601 timestamp is missing UTC or malformed."""


class FutureSkewError(TimestampValidationError):
    """Raised when a timestamp exceeds allowed future clock skew."""


class PrivacyViolationError(ContractValidationError):
    """Raised when prohibited PII or diagnosis fields appear in an input."""


class IntegrityMismatchError(ContractValidationError):
    """Raised when a supplied input_hash fails canonical verification."""


class PayloadTooLargeError(ContractValidationError):
    """Raised when an HTTP request body exceeds safe maximum byte bounds."""


class UnsupportedMediaTypeError(ContractValidationError):
    """Raised when an HTTP request specifies an unsupported Content-Type."""


class UnauthorizedError(RailfrostError):
    """Raised when an operator request lacks valid authentication claims."""


class ForbiddenError(RailfrostError):
    """Raised when authenticated claims lack required operator role/group membership."""


class ResourceNotFoundError(RailfrostError):
    """Raised when a requested scenario, corridor, station, or dataset record does not exist."""


class IdempotencyConflictError(RailfrostError):
    """Raised when an Idempotency-Key is reused with a different canonical input_hash."""


class QuotaExceededError(RailfrostError):
    """Raised when configured daily or monthly simulation/AI cumulative limits are reached."""


class DatasetLoadError(RailfrostError):
    """Raised when private S3 dataset loading or validation fails."""


class PersistenceError(RailfrostError):
    """Raised when DynamoDB persistence fails."""


class EventPublishError(RailfrostError):
    """Raised when EventBridge PutEvents fails or returns partial entry failure."""
