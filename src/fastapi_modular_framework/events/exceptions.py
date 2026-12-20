"""Event-system exceptions.

Messages are fixed, safe strings: they identify the event and listener *types*
but never include event payloads. Original errors are chained (``__cause__``).
"""

from fastapi_modular_framework.framework.exceptions import AppException


class EventException(AppException):
    """Base class for every event-system error."""

    status_code = 500
    error_code = "EVENT_ERROR"
    default_message = "An event error occurred."


class InvalidEventError(EventException, ValueError):
    """The object passed to ``dispatch`` is not a valid event (e.g. a class)."""

    error_code = "EVENT_INVALID"
    default_message = "Invalid event."


class InvalidEventNameError(EventException, ValueError):
    """An event name or wildcard pattern breaks the naming convention."""

    error_code = "EVENT_INVALID_NAME"
    default_message = "Invalid event name."


class InvalidListenerError(EventException, ValueError):
    """A listener is not usable (no ``handle`` method / not callable)."""

    error_code = "EVENT_INVALID_LISTENER"
    default_message = "Invalid event listener."


class DuplicateListenerError(EventException):
    """The same listener is already registered for the same event."""

    error_code = "EVENT_DUPLICATE_LISTENER"
    default_message = "The listener is already registered for this event."


class ListenerResolutionError(EventException):
    """A listener could not be built from the container."""

    error_code = "EVENT_LISTENER_RESOLUTION_FAILED"
    default_message = "A listener could not be resolved."


class EventContextError(EventException, RuntimeError):
    """An operation was used in an unsupported execution context."""

    error_code = "EVENT_CONTEXT_ERROR"
    default_message = "This operation is not supported in the current execution context."


class EventDispatcherClosedError(EventException, RuntimeError):
    """The dispatcher was shut down with its application."""

    error_code = "EVENT_DISPATCHER_CLOSED"
    default_message = "The event dispatcher has been shut down."


class ListenerDiscoveryError(EventException):
    """Automatic listener discovery found something it cannot use."""

    error_code = "EVENT_DISCOVERY_FAILED"
    default_message = "Listener discovery failed."
