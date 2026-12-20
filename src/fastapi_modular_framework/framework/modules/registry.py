"""Application-scoped module registry and dependency resolver.

One :class:`ModuleRegistry` is created per application (``app.state.modules``).
It holds its own private copy of the specs, never imports provider classes and
has no module-level mutable state, so registries in one process are independent.
"""

from collections.abc import Iterable, Mapping
import difflib

from fastapi_modular_framework.framework.modules.errors import (
    CircularModuleDependencyError,
    DuplicateModuleError,
    InvalidModuleConfigurationError,
    MissingModuleDependencyError,
    UnknownModuleError,
)
from fastapi_modular_framework.framework.modules.spec import ModuleSpec

CORE_MODULE = "core"


class ModuleRegistry:
    """Registers :class:`ModuleSpec` objects and resolves enabled module sets."""

    def __init__(self, specs: Iterable[ModuleSpec] = ()) -> None:
        self._specs: dict[str, ModuleSpec] = {}
        for spec in specs:
            self.register(spec)

    # ------------------------------------------------------------- registration
    def register(self, spec: ModuleSpec) -> None:
        if not isinstance(spec, ModuleSpec):
            raise InvalidModuleConfigurationError(f"Expected a ModuleSpec, got {type(spec).__name__}.")
        if spec.name in self._specs:
            raise DuplicateModuleError(spec.name)
        self._specs[spec.name] = spec

    # ---------------------------------------------------------------- inspection
    def has(self, name: str) -> bool:
        return name in self._specs

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def get(self, name: str) -> ModuleSpec:
        try:
            return self._specs[name]
        except (KeyError, TypeError):
            raise self._unknown(name) from None

    def list_modules(self) -> tuple[ModuleSpec, ...]:
        """All registered specs in deterministic (order, name) order."""
        return tuple(sorted(self._specs.values(), key=_sort_key))

    def names(self) -> tuple[str, ...]:
        return tuple(spec.name for spec in self.list_modules())

    def metadata(self, name: str) -> Mapping[str, object]:
        """A plain-dict view of a spec (for CLI/docs/debugging)."""
        spec = self.get(name)
        return {
            "name": spec.name,
            "provider": spec.provider,
            "requires": spec.requires,
            "optional_requires": spec.optional_requires,
            "routes": spec.routes,
            "commands": spec.commands,
            "models": spec.models,
            "migrations": spec.migrations,
            "extra_dependencies": spec.extra_dependencies,
            "enabled_by_default": spec.enabled_by_default,
            "development_only": spec.development_only,
            "order": spec.order,
        }

    # ---------------------------------------------------------------- resolution
    def validate(
        self,
        names: Iterable[str],
        *,
        include_dependencies: bool = False,
        include_development: bool = False,
    ) -> None:
        """Raise a :class:`ModuleError` subclass if ``names`` cannot be enabled."""
        self.resolve(names, include_dependencies=include_dependencies, include_development=include_development)

    def resolve(
        self,
        names: Iterable[str],
        *,
        include_dependencies: bool = False,
        include_development: bool = False,
    ) -> tuple[str, ...]:
        """Return the dependency-safe, deterministic registration order.

        ``core`` is always part of the result. By default every *required*
        module must be listed explicitly (a missing one raises
        :class:`MissingModuleDependencyError`); with ``include_dependencies=True``
        required modules are added transitively instead. Optional integrations
        are never added automatically and never affect the order.
        Nothing is imported.
        """
        requested = self._normalise(names)
        selected = {CORE_MODULE, *requested} if CORE_MODULE in self._specs else set(requested)

        for name in selected:
            spec = self.get(name)
            if spec.development_only and not include_development:
                raise InvalidModuleConfigurationError(
                    f"Module '{name}' is development-only and cannot be enabled as a runtime module."
                )

        self._check_cycles()

        if include_dependencies:
            pending = sorted(selected)
            while pending:
                spec = self.get(pending.pop())
                for dep in spec.requires:
                    self.get(dep)  # unknown dependency -> UnknownModuleError
                    if dep not in selected:
                        selected.add(dep)
                        pending.append(dep)
        else:
            for name in sorted(selected, key=lambda n: _sort_key(self._specs[n])):
                spec = self._specs[name]
                for dep in spec.requires:
                    self.get(dep)
                missing = tuple(dep for dep in spec.requires if dep not in selected)
                if missing:
                    raise MissingModuleDependencyError(name, missing)

        return self._toposort(selected)

    def optional_integrations(self, enabled: Iterable[str]) -> Mapping[str, tuple[str, ...]]:
        """For each enabled module, which of its optional integrations are also enabled."""
        active = set(enabled)
        result: dict[str, tuple[str, ...]] = {}
        for name in sorted(active, key=lambda n: _sort_key(self.get(n))):
            result[name] = tuple(d for d in self._specs[name].optional_requires if d in active)
        return result

    # ------------------------------------------------------------------ internals
    def _normalise(self, names: Iterable[str]) -> tuple[str, ...]:
        if isinstance(names, str):
            raise InvalidModuleConfigurationError("Module names must be an iterable of strings, not a single string.")
        out: list[str] = []
        for name in names:
            if not isinstance(name, str):
                raise InvalidModuleConfigurationError(f"Module names must be strings, got {type(name).__name__}.")
            self.get(name)
            if name not in out:  # duplicates are harmless
                out.append(name)
        return tuple(out)

    def _unknown(self, name: object) -> UnknownModuleError:
        label = str(name)
        close = difflib.get_close_matches(label, self._specs, n=1)
        return UnknownModuleError(label, self.names(), close[0] if close else None)

    def _check_cycles(self) -> None:
        """Depth-first search over ``requires`` (only registered nodes)."""
        done: set[str] = set()

        def visit(name: str, path: tuple[str, ...]) -> None:
            if name in path:
                raise CircularModuleDependencyError((*path[path.index(name):], name))
            if name in done or name not in self._specs:
                return
            for dep in self._specs[name].requires:
                visit(dep, (*path, name))
            done.add(name)

        for name in sorted(self._specs, key=lambda n: _sort_key(self._specs[n])):
            visit(name, ())

    def _toposort(self, selected: set[str]) -> tuple[str, ...]:
        """Kahn's algorithm; among ready modules the lowest (order, name) goes first."""
        remaining = {n: {d for d in self._specs[n].requires if d in selected} for n in selected}
        result: list[str] = []
        while remaining:
            ready = [n for n, deps in remaining.items() if not deps]
            if not ready:  # unreachable after _check_cycles; defensive
                raise CircularModuleDependencyError(tuple(sorted(remaining)))
            nxt = min(ready, key=lambda n: _sort_key(self._specs[n]))
            result.append(nxt)
            del remaining[nxt]
            for deps in remaining.values():
                deps.discard(nxt)
        return tuple(result)


def _sort_key(spec: ModuleSpec) -> tuple[int, str]:
    return (spec.order, spec.name)
