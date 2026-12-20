"""Driver-specific requirements of *active* modules (checked separately from the static graph).

Nothing is imported or contacted: a third-party package is only looked up with
``importlib.util.find_spec`` (top-level name, no import) and only when the
selected driver needs it. Memory/local drivers need nothing.
"""

from collections.abc import Callable, Iterable
import importlib.util
from typing import Any

from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError


def package_installed(name: str) -> bool:
    """True when ``name`` is importable, without importing it."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


#: (module, setting, value, import name, pip name, why)
_PACKAGE_RULES: tuple[tuple[str, str, str, str, str], ...] = (
    ("cache", "CACHE_DRIVER", "redis", "redis", "redis"),
    ("queue", "QUEUE_DRIVER", "redis", "redis", "redis"),
    ("scheduler", "SCHEDULER_LOCK_DRIVER", "redis", "redis", "redis"),
    ("rate_limiting", "RATE_LIMIT_DRIVER", "redis", "redis", "redis"),
    ("storage", "STORAGE_DEFAULT_DISK", "s3", "boto3", "boto3"),
    ("notifications", "PUSH_DRIVER", "fcm", "firebase_admin", "firebase-admin"),
)


#: Public, read-only view of the driver rules (module, setting, value, import name, pip name).
PACKAGE_RULES = _PACKAGE_RULES


def validate_driver_packages(
    active: Iterable[str],
    settings: Any,
    package_available: Callable[[str], bool] = package_installed,
) -> None:
    """Raise if an active module's selected driver needs a package that is not installed."""
    enabled = set(active)
    for module, setting, value, import_name, pip_name in _PACKAGE_RULES:
        if module in enabled and getattr(settings, setting, None) == value and not package_available(import_name):
            raise InvalidModuleConfigurationError(
                f"Module '{module}' with {setting}={value} needs the optional package '{pip_name}', "
                f"which is not installed. Install it (pip install {pip_name}) or choose another driver."
            )
    if "notifications" in enabled and getattr(settings, "NOTIFICATION_QUEUE_ENABLED", False) and "queue" not in enabled:
        raise InvalidModuleConfigurationError(
            "NOTIFICATION_QUEUE_ENABLED=true requires module 'queue'. Add 'queue' to FRAMEWORK_MODULES."
        )
