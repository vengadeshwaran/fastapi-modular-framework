"""Notifications (optional; off unless ``NOTIFICATIONS_ENABLED=true``).

Imports are lazy, so importing ``fastapi_modular_framework.notifications`` never loads Jinja2, SMTP, FCM or any
channel::

    from fastapi_modular_framework.notifications import Notification
"""

from typing import Any

__all__ = [
    "AnonymousNotifiable", "Attachment", "Channel", "MailMessage", "Notification", "NotificationManager",
    "NotificationResult", "PushMessage", "SmsMessage",
]

_EXPORTS = {
    "Notification": "fastapi_modular_framework.notifications.base",
    "NotificationManager": "fastapi_modular_framework.notifications.manager",
    "NotificationResult": "fastapi_modular_framework.notifications.results",
    "Channel": "fastapi_modular_framework.notifications.contracts",
    "AnonymousNotifiable": "fastapi_modular_framework.notifications.recipients",
    "MailMessage": "fastapi_modular_framework.notifications.messages",
    "Attachment": "fastapi_modular_framework.notifications.messages",
    "SmsMessage": "fastapi_modular_framework.notifications.messages",
    "PushMessage": "fastapi_modular_framework.notifications.messages",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'fastapi_modular_framework.notifications' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(module), name)
