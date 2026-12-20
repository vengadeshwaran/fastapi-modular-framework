"""The per-generation scaffolding context (built fresh for every project; never shared)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ScaffoldContext:
    """What a scaffolder may know: the project names and the final resolved module list."""

    package: str
    title: str
    modules: tuple[str, ...]  # dependency-resolved, registry order, includes core

    def has(self, module: str) -> bool:
        return module in self.modules
