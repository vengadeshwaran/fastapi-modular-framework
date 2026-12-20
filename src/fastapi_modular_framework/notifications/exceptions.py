"""Notification exceptions. Messages are fixed, safe strings: they never contain
credentials, addresses, message bodies or payloads. Original errors are chained."""

from typing import TYPE_CHECKING, Any

from fastapi_modular_framework.framework.exceptions import AppException

if TYPE_CHECKING:
    from fastapi_modular_framework.notifications.results import NotificationResult


class NotificationException(AppException):
    status_code = 500
    error_code = "NOTIFICATION_ERROR"
    default_message = "A notification error occurred."


class NotificationsDisabledError(NotificationException):
    error_code = "NOTIFICATIONS_DISABLED"
    default_message = "Notifications are disabled (set NOTIFICATIONS_ENABLED=true)."


class NotificationConfigurationError(NotificationException):
    """A channel or driver is missing or misconfigured (clear, actionable message)."""

    error_code = "NOTIFICATION_CONFIGURATION_ERROR"
    default_message = "Notification configuration is invalid."


class NotificationDependencyError(NotificationConfigurationError):
    """An optional package (jinja2, firebase-admin...) is not installed."""

    error_code = "NOTIFICATION_DEPENDENCY_MISSING"
    default_message = "A required optional package is not installed."


class InvalidNotificationError(NotificationException, ValueError):
    error_code = "NOTIFICATION_INVALID"
    default_message = "Invalid notification."


class UnknownNotificationError(NotificationException):
    """The notification name is not registered (only trusted classes are ever rebuilt)."""

    error_code = "NOTIFICATION_UNKNOWN"
    default_message = "The notification is not registered."


class DuplicateNotificationError(NotificationException):
    error_code = "NOTIFICATION_DUPLICATE"
    default_message = "A notification with this name is already registered."


class UnknownChannelError(NotificationException):
    error_code = "NOTIFICATION_UNKNOWN_CHANNEL"
    default_message = "The channel is not registered (is its driver configured and enabled?)."


class DuplicateChannelError(NotificationException):
    error_code = "NOTIFICATION_DUPLICATE_CHANNEL"
    default_message = "A channel with this name is already registered."


class InvalidRecipientError(NotificationException, ValueError):
    """The notifiable cannot be addressed on a channel (no email, bad phone...)."""

    status_code = 422
    error_code = "NOTIFICATION_INVALID_RECIPIENT"
    default_message = "Invalid notification recipient."


class RecipientNotFoundError(NotificationException):
    error_code = "NOTIFICATION_RECIPIENT_NOT_FOUND"
    status_code = 404
    default_message = "The notification recipient no longer exists."


class NotificationPayloadError(NotificationException, ValueError):
    status_code = 422
    error_code = "NOTIFICATION_INVALID_PAYLOAD"
    default_message = "Invalid notification payload."


class TemplateError(NotificationException):
    error_code = "NOTIFICATION_TEMPLATE_ERROR"
    default_message = "A notification template could not be rendered."


class AttachmentError(NotificationException, ValueError):
    status_code = 422
    error_code = "NOTIFICATION_INVALID_ATTACHMENT"
    default_message = "Invalid attachment."


class ChannelDeliveryError(NotificationException):
    """A channel failed to deliver (provider rejected, unreachable...)."""

    status_code = 502
    error_code = "NOTIFICATION_DELIVERY_FAILED"
    default_message = "The notification could not be delivered."


class DeliveryTimeoutError(ChannelDeliveryError):
    status_code = 504
    error_code = "NOTIFICATION_DELIVERY_TIMEOUT"
    default_message = "The notification delivery timed out."


class NotificationDeliveryError(NotificationException):
    """One or more channels failed. ``result`` holds the structured outcome of every channel."""

    status_code = 502
    error_code = "NOTIFICATION_DELIVERY_FAILED"
    default_message = "One or more notification channels failed."

    def __init__(
        self,
        message: str | None = None,
        *,
        result: "NotificationResult | None" = None,
        results: "tuple[NotificationResult, ...]" = (),
        details: Any = None,
    ) -> None:
        super().__init__(message, details=details)
        self.result = result  # single recipient
        self.results = results or ((result,) if result is not None else ())  # every recipient (send_many)
