"""Queue exceptions. Messages are fixed, safe strings: they never contain job
payloads, credentials or connection details. Original errors are chained."""

from fastapi_modular_framework.framework.exceptions import AppException


class QueueException(AppException):
    """Base class for every queue error."""

    status_code = 500
    error_code = "QUEUE_ERROR"
    default_message = "A queue error occurred."


class QueueConfigurationError(QueueException):
    error_code = "QUEUE_CONFIGURATION_ERROR"
    default_message = "Queue configuration is invalid."


class QueueDisabledError(QueueException):
    error_code = "QUEUE_DISABLED"
    default_message = "The queue system is disabled (set QUEUE_ENABLED=true)."


class InvalidJobError(QueueException, ValueError):
    """A job class or instance is unusable (bad options, not a Job...)."""

    error_code = "QUEUE_INVALID_JOB"
    default_message = "Invalid job."


class UnknownJobError(QueueException):
    """The job class / name is not registered (only trusted classes may run)."""

    error_code = "QUEUE_UNKNOWN_JOB"
    default_message = "The job is not registered."


class DuplicateJobError(QueueException):
    error_code = "QUEUE_DUPLICATE_JOB"
    default_message = "A job with this name is already registered."


class JobPayloadError(QueueException, ValueError):
    """A payload is not serializable, is invalid, or does not match the job."""

    error_code = "QUEUE_INVALID_PAYLOAD"
    default_message = "Invalid job payload."


class InvalidQueueArgumentError(QueueException, ValueError):
    """A queue name, delay or priority supplied by the caller is invalid."""

    error_code = "QUEUE_INVALID_ARGUMENT"
    default_message = "Invalid queue argument."


class QueueDriverUnavailableError(QueueException):
    """An optional driver dependency (the Redis client) is not installed."""

    error_code = "QUEUE_DRIVER_UNAVAILABLE"
    default_message = "The configured queue driver is not available."


class QueueConnectionError(QueueException):
    status_code = 503
    error_code = "QUEUE_UNAVAILABLE"
    default_message = "The queue backend is unavailable."


class QueueDriverError(QueueException):
    error_code = "QUEUE_OPERATION_FAILED"
    default_message = "A queue operation failed."


class FailedJobNotFoundError(QueueException):
    status_code = 404
    error_code = "QUEUE_FAILED_JOB_NOT_FOUND"
    default_message = "No failed job with that id."


class JobTimeoutError(QueueException, TimeoutError):
    """A job exceeded its timeout."""

    error_code = "QUEUE_JOB_TIMEOUT"
    default_message = "The job exceeded its timeout."
