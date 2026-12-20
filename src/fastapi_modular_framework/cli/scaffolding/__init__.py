"""Module-aware project scaffolding (``create:project``).

Each selectable framework module may contribute *project-owned* files (extension points, starter templates,
documentation). The scaffolders are plain data (``catalog.py``); a :class:`ScaffoldRegistry` is built per
generation from the final, dependency-resolved module list. Nothing here imports a provider or any optional
module, and nothing is copied from the framework.
"""

from fastapi_modular_framework.cli.scaffolding.base import ModuleScaffold, ProviderOverride, ScaffoldFile
from fastapi_modular_framework.cli.scaffolding.context import ScaffoldContext
from fastapi_modular_framework.cli.scaffolding.registry import ScaffoldRegistry, default_scaffolds

__all__ = [
    "ModuleScaffold",
    "ProviderOverride",
    "ScaffoldContext",
    "ScaffoldFile",
    "ScaffoldRegistry",
    "default_scaffolds",
]
