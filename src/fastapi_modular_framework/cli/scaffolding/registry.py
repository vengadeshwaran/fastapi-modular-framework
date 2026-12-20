"""Selects the scaffolds of the resolved modules and checks them (per generation, no global mutable state)."""

from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from fastapi_modular_framework.cli.scaffolding.base import ModuleScaffold
from fastapi_modular_framework.cli.utils.errors import ProjectGenerationError


def default_scaffolds() -> tuple[ModuleScaffold, ...]:
    """The built-in scaffolds (an immutable tuple of frozen dataclasses)."""
    from fastapi_modular_framework.cli.scaffolding.catalog import SCAFFOLDS

    return SCAFFOLDS


class ScaffoldRegistry:
    """The scaffolds that apply to one project."""

    def __init__(self, scaffolds: Iterable[ModuleScaffold] | None = None) -> None:
        self._by_module: dict[str, ModuleScaffold] = {}
        for scaffold in default_scaffolds() if scaffolds is None else scaffolds:
            if scaffold.module in self._by_module:
                raise ProjectGenerationError(f"Module '{scaffold.module}' has two scaffolds.")
            self._by_module[scaffold.module] = scaffold

    def modules(self) -> tuple[str, ...]:
        return tuple(self._by_module)

    def for_modules(self, modules: Iterable[str]) -> tuple[ModuleScaffold, ...]:
        """Scaffolds of ``modules`` only, in the order of ``modules`` (the registry's dependency order)."""
        return tuple(self._by_module[name] for name in modules if name in self._by_module)

    @staticmethod
    def check_paths(paths: Mapping[str, str] | Iterable[str]) -> None:
        """Reject unsafe or duplicate project paths (the writer would also refuse overwriting)."""
        seen: set[str] = set()
        for path in paths:
            posix = PurePosixPath(path)
            if not path or posix.is_absolute() or ".." in posix.parts or "\\" in path:
                raise ProjectGenerationError(f"Unsafe scaffold path '{path}'.")
            if path in seen:
                raise ProjectGenerationError(f"Two scaffolds generate '{path}'.")
            seen.add(path)
