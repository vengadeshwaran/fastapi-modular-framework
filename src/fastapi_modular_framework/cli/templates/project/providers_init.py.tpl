"""Providers of {{ title }}: subclasses of the framework's service providers that add this project's jobs, listeners,
tasks, notifications and rate-limit policies (the extension points the framework's providers document).

``provider_classes(settings)`` is this project's **provider factory** (``FRAMEWORK_PROVIDER_FACTORY`` in
``config/settings.py``): the framework's own provider list for the configured modules, with each extended provider
replaced by its project subclass. The framework calls it from ``create_application``, so the web application and
the CLI processes (``queue:work``, ``schedule:work``, ``schedule:run``, ``event:list``...) all use the same providers.
A subclass is imported only when its framework provider is part of the configured modules.
"""

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry, import_from_path, resolve_activation
from fastapi_modular_framework.framework.provider import ServiceProvider

#: "framework provider" -> "this project's subclass of it" (dotted paths, imported on demand)
OVERRIDES: dict[str, str] = {
{{ provider_overrides }}}


def provider_classes(settings: Settings) -> tuple[type[ServiceProvider], ...]:
    """The framework's providers for ``settings`` (modules and dependencies resolved), project subclasses substituted."""
    plan = resolve_activation(settings, ModuleRegistry(MANIFEST))
    classes: list[type[ServiceProvider]] = []
    for provider in plan.provider_classes():
        override = OVERRIDES.get(f"{provider.__module__}:{provider.__qualname__}")
        classes.append(import_from_path(override, "project") if override else provider)
    return tuple(classes)
