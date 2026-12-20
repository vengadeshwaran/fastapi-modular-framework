"""Application service providers, in registration order.

The provider modules are **not imported here**. ``create_application`` imports only
the providers of the active modules, using the module manifest. For backward
compatibility ``PROVIDERS`` and the individual provider class names are still
importable from this package; they are resolved lazily (PEP 562) on first access,
so ``import fastapi_modular_framework.providers`` alone loads nothing.
"""

from typing import Any

from fastapi_modular_framework.framework.provider import ServiceProvider

#: provider class name -> module (legacy public names kept importable)
_PROVIDER_CLASSES = {
    "CoreServiceProvider": "fastapi_modular_framework.providers.core",
    "DatabaseServiceProvider": "fastapi_modular_framework.providers.database",
    "AuthenticationServiceProvider": "fastapi_modular_framework.providers.authentication",
    "CacheServiceProvider": "fastapi_modular_framework.providers.cache",
    "QueueServiceProvider": "fastapi_modular_framework.providers.queue",
    "SchedulerServiceProvider": "fastapi_modular_framework.providers.scheduler",
    "NotificationServiceProvider": "fastapi_modular_framework.providers.notifications",
    "StorageServiceProvider": "fastapi_modular_framework.providers.storage",
    "RateLimitServiceProvider": "fastapi_modular_framework.providers.rate_limit",
    "EventServiceProvider": "fastapi_modular_framework.providers.events",
}

__all__ = [*_PROVIDER_CLASSES, "PROVIDERS"]


def __getattr__(name: str) -> Any:
    import importlib

    if name in _PROVIDER_CLASSES:
        return getattr(importlib.import_module(_PROVIDER_CLASSES[name]), name)
    if name == "PROVIDERS":
        # The legacy provider order, computed from the manifest (never cached globally).
        from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry

        registry = ModuleRegistry(MANIFEST)
        loaded = registry.resolve([s.name for s in registry.list_modules() if not s.development_only])
        providers: tuple[type[ServiceProvider], ...] = tuple(
            getattr(importlib.import_module(path.partition(":")[0]), path.partition(":")[2])
            for path in (registry.get(n).provider for n in loaded)
            if path
        )
        return providers
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
