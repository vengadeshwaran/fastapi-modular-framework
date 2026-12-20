"""``ModuleSpec``: immutable, data-only description of a framework module.

A spec never imports anything. Everything that points at code (provider,
routes, commands, models) is a dotted-path *string* that is resolved lazily,
and only for modules that are actually enabled (Phase 3).

Path formats:
    provider / routes / commands   ``"package.module:attribute"``
    models                         ``"package.module"`` (imported for table metadata)
    migrations                     directory relative to the framework package
"""

from dataclasses import dataclass
import re

from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_ATTR_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*$")
_MODULE_PATH = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


def is_valid_module_name(name: object) -> bool:
    return isinstance(name, str) and bool(_NAME.fullmatch(name))


def _dedupe(values: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


@dataclass(frozen=True, slots=True)
class ModuleSpec:
    """Metadata for one module.

    ``requires``           hard dependencies: all must be enabled.
    ``optional_requires``  integrations used only when also enabled; never mandatory
                           and they do not influence ordering.
    ``order``              tie-break priority for deterministic ordering (lower first);
                           the legacy provider order is the baseline.
    ``development_only``   not a production runtime module (e.g. ``testing``).
    ``enabled_by_default`` whether a legacy application runs it with default settings.
    ``extra_dependencies`` third-party distributions the module may import lazily.
    """

    name: str
    provider: str | None = None
    requires: tuple[str, ...] = ()
    optional_requires: tuple[str, ...] = ()
    routes: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    migrations: tuple[str, ...] = ()
    extra_dependencies: tuple[str, ...] = ()
    enabled_by_default: bool = False
    development_only: bool = False
    order: int = 1000

    def __post_init__(self) -> None:
        name = self.name
        if not is_valid_module_name(name):
            raise InvalidModuleConfigurationError(
                f"Invalid module name {name!r}: use lowercase letters, digits and underscores, starting with a letter."
            )
        for field in ("requires", "optional_requires", "routes", "commands", "models", "migrations", "extra_dependencies"):
            value = getattr(self, field)
            if isinstance(value, str) or not isinstance(value, tuple):
                raise InvalidModuleConfigurationError(f"Module '{name}': '{field}' must be a tuple of strings, not {type(value).__name__}.")
            if not all(isinstance(v, str) and v for v in value):
                raise InvalidModuleConfigurationError(f"Module '{name}': '{field}' must contain non-empty strings only.")
            object.__setattr__(self, field, _dedupe(value))
        for field in ("requires", "optional_requires"):
            for dep in getattr(self, field):
                if not is_valid_module_name(dep):
                    raise InvalidModuleConfigurationError(f"Module '{name}': invalid module name {dep!r} in '{field}'.")
        if name in self.requires or name in self.optional_requires:
            raise InvalidModuleConfigurationError(f"Module '{name}' cannot depend on itself.")
        overlap = set(self.requires) & set(self.optional_requires)
        if overlap:
            raise InvalidModuleConfigurationError(
                f"Module '{name}': {sorted(overlap)} listed as both required and optional."
            )
        if self.provider is not None and not _ATTR_PATH.fullmatch(self.provider):
            raise InvalidModuleConfigurationError(
                f"Module '{name}': provider {self.provider!r} must look like 'package.module:ClassName'."
            )
        for field in ("routes", "commands"):
            for path in getattr(self, field):
                if not _ATTR_PATH.fullmatch(path):
                    raise InvalidModuleConfigurationError(
                        f"Module '{name}': {field} entry {path!r} must look like 'package.module:attribute'."
                    )
        for path in self.models:
            if not _MODULE_PATH.fullmatch(path):
                raise InvalidModuleConfigurationError(f"Module '{name}': models entry {path!r} must be a dotted module path.")
        if not isinstance(self.order, int) or isinstance(self.order, bool):
            raise InvalidModuleConfigurationError(f"Module '{name}': 'order' must be an integer.")
