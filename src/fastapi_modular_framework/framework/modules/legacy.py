"""Derive the enabled module set from the existing ``*_ENABLED`` settings.

Pure functions: they read the settings object and return names. They neither
mutate settings nor activate or disable any provider (that is Phase 3).
"""

from collections.abc import Iterable
from typing import Any

from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError
from fastapi_modular_framework.framework.modules.manifest import MANIFEST
from fastapi_modular_framework.framework.modules.spec import ModuleSpec

#: Existing configuration flag per optional module (names and defaults unchanged).
LEGACY_FLAGS: dict[str, str] = {
    "queue": "QUEUE_ENABLED",
    "scheduler": "SCHEDULER_ENABLED",
    "notifications": "NOTIFICATIONS_ENABLED",
    "storage": "STORAGE_ENABLED",
    "rate_limiting": "RATE_LIMIT_ENABLED",
    "events": "EVENTS_ENABLED",
}


def resolve_legacy_modules(settings: Any, manifest: Iterable[ModuleSpec] = MANIFEST) -> tuple[str, ...]:
    """Module names a legacy (flag-configured) application runs, in registration order.

    ``core``, ``database``, ``auth`` and ``cache`` are always part of a legacy
    application (their providers always register). Every other module follows
    its flag; a missing flag falls back to the spec's ``enabled_by_default``.
    Development-only modules are never included.
    """
    enabled: list[ModuleSpec] = []
    for spec in manifest:
        if spec.development_only:
            continue
        flag = LEGACY_FLAGS.get(spec.name)
        if flag is None:
            if spec.enabled_by_default:
                enabled.append(spec)
        elif bool(getattr(settings, flag, spec.enabled_by_default)):
            enabled.append(spec)
    return tuple(s.name for s in sorted(enabled, key=lambda s: (s.order, s.name)))


def validate_driver_requirements(enabled: Iterable[str], settings: Any) -> None:
    """Driver-specific dependencies, checked separately from the static graph.

    * ``queue`` with ``QUEUE_DRIVER=database`` needs ``database``.
    * ``scheduler`` with ``SCHEDULER_LOCK_DRIVER=database`` needs ``database``.
    """
    active = set(enabled)
    checks = (
        ("queue", "QUEUE_DRIVER", "database", "database"),
        ("scheduler", "SCHEDULER_LOCK_DRIVER", "database", "database"),
    )
    for module, setting, driver, needs in checks:
        if module in active and getattr(settings, setting, None) == driver and needs not in active:
            raise InvalidModuleConfigurationError(
                f"Module '{module}' with {setting}={driver} requires module '{needs}', which is not enabled."
            )
