"""Module activation: turn settings into the set of modules one application runs.

Two mutually exclusive modes, chosen by ``settings.FRAMEWORK_MODULES``:

* ``None`` (unset) -> **legacy**. ``resolve_legacy_modules`` (the ``*_ENABLED`` flags)
  decides what is *active*; for backward compatibility every runtime module's
  code is still *loaded* and registered exactly as before (inert providers
  no-op themselves), so providers, routes and CLI commands are unchanged.
* a list (possibly empty) -> **explicit**. Exactly ``core`` + the listed modules +
  their *required* dependencies are active **and** loaded. Nothing else is imported.
  The ``*_ENABLED`` flags are not merged: an explicitly set flag that contradicts
  the list is a configuration error, and the application receives an *effective*
  copy of the settings whose flags mirror the module set.

Resolution is pure: it never imports a provider, never connects anywhere and
never mutates the settings it is given.
"""

import copy
from dataclasses import dataclass
import importlib
from typing import Any

from fastapi_modular_framework.framework.modules.drivers import package_installed, validate_driver_packages
from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError, ModuleLoadError
from fastapi_modular_framework.framework.modules.legacy import LEGACY_FLAGS, resolve_legacy_modules, validate_driver_requirements
from fastapi_modular_framework.framework.modules.registry import ModuleRegistry
from fastapi_modular_framework.framework.provider import ServiceProvider

LEGACY = "legacy"
EXPLICIT = "explicit"


def import_from_path(path: str, module: str = "?") -> Any:
    """Import ``'package.module:attribute'`` (lazily, on demand)."""
    module_path, _, attr = path.partition(":")
    try:
        return getattr(importlib.import_module(module_path), attr)
    except (ImportError, AttributeError) as exc:
        raise ModuleLoadError(module, path, f"{type(exc).__name__}: {exc}") from exc


@dataclass(frozen=True, slots=True)
class ActivationPlan:
    """The outcome of activation for one application (stored on ``app.state.active_modules``)."""

    mode: str
    active: tuple[str, ...]
    loaded: tuple[str, ...]
    settings: Any
    registry: ModuleRegistry

    def is_active(self, name: str) -> bool:
        return name in self.active

    def is_loaded(self, name: str) -> bool:
        return name in self.loaded

    @property
    def explicit(self) -> bool:
        return self.mode == EXPLICIT

    def provider_classes(self) -> tuple[type[ServiceProvider], ...]:
        """Import (only now) the provider classes of the loaded modules, in registration order."""
        classes: list[type[ServiceProvider]] = []
        for name in self.loaded:
            path = self.registry.get(name).provider
            if path is None:
                continue
            cls = import_from_path(path, name)
            if not (isinstance(cls, type) and issubclass(cls, ServiceProvider)):
                raise ModuleLoadError(name, path, "not a ServiceProvider subclass")
            classes.append(cls)
        return tuple(classes)

    def routers(self) -> tuple[Any, ...]:
        """Import (only now) the routers contributed by the loaded modules."""
        return tuple(
            import_from_path(path, name)
            for name in self.loaded
            for path in self.registry.get(name).routes
        )

    def command_paths(self) -> tuple[tuple[str, str], ...]:
        """``(module, path)`` for every command of the loaded modules (nothing imported)."""
        return tuple((name, path) for name in self.loaded for path in self.registry.get(name).commands)


def resolve_activation(
    settings: Any,
    registry: ModuleRegistry,
    *,
    package_available=package_installed,  # noqa: ANN001 - Callable[[str], bool]; injectable for tests
) -> ActivationPlan:
    """Resolve and validate the module set for ``settings`` (raises ``ModuleError`` subclasses)."""
    configured = getattr(settings, "FRAMEWORK_MODULES", None)
    runtime = tuple(s.name for s in registry.list_modules() if not s.development_only)

    if configured is None:
        active = resolve_legacy_modules(settings, registry.list_modules())
        # No dependency validation here: legacy flag combinations (e.g. the scheduler without the queue)
        # have always been allowed and are handled by the providers themselves.
        validate_driver_requirements(active, settings)
        loaded = registry.resolve(runtime)  # legacy keeps registering every provider, as before
        return ActivationPlan(LEGACY, active, loaded, settings, registry)

    if isinstance(configured, str) or not isinstance(configured, (list, tuple)):
        raise InvalidModuleConfigurationError("FRAMEWORK_MODULES must be a list of module names (or unset).")
    production = bool(getattr(settings, "is_production", False))
    active = registry.resolve(configured, include_dependencies=True, include_development=not production)
    _check_flag_conflicts(settings, active)
    effective = _effective_settings(settings, active)
    validate_driver_requirements(active, effective)
    validate_driver_packages(active, effective, package_available)
    loaded = tuple(n for n in active if not registry.get(n).development_only)
    return ActivationPlan(EXPLICIT, active, loaded, effective, registry)


def _check_flag_conflicts(settings: Any, active: tuple[str, ...]) -> None:
    """Explicitly set ``*_ENABLED`` flags must agree with FRAMEWORK_MODULES (defaults are ignored)."""
    explicit = set(getattr(settings, "model_fields_set", ()))
    for module, flag in LEGACY_FLAGS.items():
        if flag not in explicit:
            continue
        value = bool(getattr(settings, flag))
        if value and module not in active:
            raise InvalidModuleConfigurationError(
                f"{flag}=true conflicts with FRAMEWORK_MODULES, which does not enable '{module}'. "
                f"Add '{module}' to FRAMEWORK_MODULES or remove {flag} (explicit mode ignores the *_ENABLED flags)."
            )
        if not value and module in active:
            raise InvalidModuleConfigurationError(
                f"{flag}=false conflicts with FRAMEWORK_MODULES, which enables '{module}'"
                f"{'' if module in getattr(settings, 'FRAMEWORK_MODULES', ()) else ' (required by another listed module)'}. "
                f"Remove {flag} or remove the module."
            )


def _effective_settings(settings: Any, active: tuple[str, ...]) -> Any:
    """A copy whose ``*_ENABLED`` flags mirror the module set; the original is untouched."""
    updates = {
        flag: module in active
        for module, flag in LEGACY_FLAGS.items()
        if bool(getattr(settings, flag, False)) != (module in active)
    }
    if not updates:
        return settings
    if hasattr(settings, "model_copy"):
        return settings.model_copy(update=updates)
    clone = copy.copy(settings)
    for key, value in updates.items():
        setattr(clone, key, value)
    return clone
