"""Provider drivers. Built-in drivers are imported lazily, only when their name is configured.

Add your own provider (Twilio, SES, OneSignal ...) in your service provider without touching
the notification core::

    class NotificationServiceProvider(ServiceProvider):
        SMS_DRIVERS = {"twilio": build_twilio_driver}     # (settings) -> SmsDriver
"""

from collections.abc import Callable, Mapping
import importlib
from typing import Any

from fastapi_modular_framework.notifications.exceptions import NotificationConfigurationError

DriverFactory = Callable[[Any], Any]

#: name -> "module:function" (imported only when selected)
BUILTIN_MAIL = {"smtp": "fastapi_modular_framework.notifications.drivers.smtp:build"}
BUILTIN_SMS: dict[str, str] = {}  # none: no paid provider is hardcoded
BUILTIN_PUSH = {"fcm": "fastapi_modular_framework.notifications.drivers.fcm:build"}


def create_driver(kind: str, name: str, settings: Any, builtin: Mapping[str, str], custom: Mapping[str, DriverFactory]) -> Any:
    """Build the driver ``name`` for ``kind`` ('mail', 'sms' or 'push'): custom factories win."""
    if name in custom:
        return custom[name](settings)
    if name in builtin:
        module, _, function = builtin[name].partition(":")
        return getattr(importlib.import_module(module), function)(settings)
    known = sorted({*builtin, *custom})
    hint = f"Available: {', '.join(known)}." if known else f"No {kind} drivers are registered; add one in NotificationServiceProvider."
    raise NotificationConfigurationError(f"The {kind} driver '{name}' is not available. {hint}")
