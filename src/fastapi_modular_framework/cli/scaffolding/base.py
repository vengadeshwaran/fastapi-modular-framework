"""Data definitions of a module's scaffolding (no behavior, immutable)."""

from dataclasses import dataclass

TEMPLATE_ROOT = "project/modules"


@dataclass(frozen=True)
class ScaffoldFile:
    """One generated file.

    ``path`` and the template are rendered with the project variables (``{{ package }}``...). A ``raw`` file is
    copied verbatim: it may contain ``{{ ... }}`` that belongs to another template language (Jinja2).
    """

    path: str  # project-relative; may contain {{ package }}
    template: str  # name below templates/project/modules/
    raw: bool = False


@dataclass(frozen=True)
class ProviderOverride:
    """A project subclass of a framework provider (the framework's documented way to extend it).

    The framework providers are extended through class attributes or methods (``JOBS``, ``LISTENERS``,
    ``schedule()``...). The project subclass lives in ``<package>/providers/<name>.py`` and replaces the
    framework class in the provider list that is handed to the application factory.
    """

    name: str  # file name (without .py) inside <package>/providers/
    base: str  # "fastapi_modular_framework.providers.queue:QueueServiceProvider"
    template: str  # template of the provider file


@dataclass(frozen=True)
class ModuleScaffold:
    """Everything one module contributes to a generated project."""

    module: str
    files: tuple[ScaffoldFile, ...] = ()
    provider: ProviderOverride | None = None
    #: Extra lines (already indented 4 spaces) for ``ProjectSettings``; ``{{ package }}`` is substituted.
    settings: tuple[str, ...] = ()
    gitignore: tuple[str, ...] = ()
    #: Short markdown for the project README (the module's own README.md has the details).
    summary_template: str = ""
