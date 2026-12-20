"""Scheduler exceptions. Messages are fixed, safe strings: never task arguments,
credentials or connection details. Original errors are chained."""

from fastapi_modular_framework.framework.exceptions import AppException


class SchedulerException(AppException):
    """Base class for every scheduler error."""

    status_code = 500
    error_code = "SCHEDULER_ERROR"
    default_message = "A scheduler error occurred."


class SchedulerDisabledError(SchedulerException):
    error_code = "SCHEDULER_DISABLED"
    default_message = "The scheduler is disabled (set SCHEDULER_ENABLED=true)."


class SchedulerConfigurationError(SchedulerException):
    error_code = "SCHEDULER_CONFIGURATION_ERROR"
    default_message = "Scheduler configuration is invalid."


class InvalidTaskError(SchedulerException, ValueError):
    """A task definition is invalid (name, options, handler, arguments)."""

    error_code = "SCHEDULER_INVALID_TASK"
    default_message = "Invalid scheduled task."


class DuplicateTaskError(SchedulerException):
    error_code = "SCHEDULER_DUPLICATE_TASK"
    default_message = "A task with this name is already registered."


class UnknownTaskError(SchedulerException):
    error_code = "SCHEDULER_UNKNOWN_TASK"
    status_code = 404
    default_message = "The scheduled task is not registered."


class InvalidScheduleError(SchedulerException, ValueError):
    """A cron expression, time, weekday or timezone is invalid."""

    error_code = "SCHEDULER_INVALID_SCHEDULE"
    default_message = "Invalid schedule."


class SchedulerDependencyError(SchedulerException):
    """An optional dependency (cron parser, redis) is missing."""

    error_code = "SCHEDULER_DEPENDENCY_MISSING"
    default_message = "A required optional package is not installed."


class LockError(SchedulerException):
    """The lock backend failed (not the same as 'the lock is held')."""

    status_code = 503
    error_code = "SCHEDULER_LOCK_ERROR"
    default_message = "The scheduler lock backend failed."


class HistoryError(SchedulerException):
    error_code = "SCHEDULER_HISTORY_ERROR"
    default_message = "The scheduler history store failed."


class TaskTimeoutError(SchedulerException, TimeoutError):
    error_code = "SCHEDULER_TASK_TIMEOUT"
    default_message = "The task exceeded its timeout."


class TaskDispatchError(SchedulerException):
    """A queued task could not be handed to the queue."""

    error_code = "SCHEDULER_DISPATCH_FAILED"
    default_message = "The task could not be dispatched to the queue."
