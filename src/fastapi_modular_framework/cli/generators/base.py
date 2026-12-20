"""Base class for component generators."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from fastapi_modular_framework.cli.generators.file_generator import FileGenerator, WriteResult
from fastapi_modular_framework.cli.generators.template_engine import TemplateEngine
from fastapi_modular_framework.cli.utils.naming import ComponentNames, parse_component_name
from fastapi_modular_framework.cli.utils.paths import ProjectLayout, detect_layout, legacy_layout


@dataclass(frozen=True)
class GenerationResult:
    """What a generator produced, plus follow-up hints for the user."""

    write: WriteResult
    notes: tuple[str, ...] = field(default_factory=tuple)


class BaseGenerator(ABC):
    """Template-driven generator for one kind of component.

    Subclasses declare where files go and which template to use; everything
    else (validation, rendering, safe writing) is shared.
    """

    label: str  # "Controller" (used in messages)
    suffix: str = ""  # class-name suffix, "" for models
    file_suffix: str = ""  # "_controller"
    directory: str  # relative to the application package, e.g. "controllers" (-> blog_api/controllers)
    ensure_package: bool = False  # create <directory>/__init__.py if missing

    def __init__(self, root: Path, engine: TemplateEngine | None = None, layout: ProjectLayout | None = None) -> None:
        self.root = root.resolve()
        # the application package of this project (blog_api, app, ...); never assumed to be ``app``
        self.layout = layout or detect_layout(self.root) or legacy_layout(self.root)
        self.engine = engine or TemplateEngine()
        self.writer = FileGenerator(self.root)

    @property
    def target_directory(self) -> str:
        """``directory`` below the project root (POSIX), e.g. ``blog_api/controllers``."""
        return f"{self.layout.package_dir}/{self.directory}"

    def package_path(self, relative: str = "") -> str:
        """A path inside the application package, relative to the project root (for messages)."""
        return f"{self.layout.package_dir}/{relative}" if relative else self.layout.package_dir

    @abstractmethod
    def template_name(self, names: ComponentNames) -> str:
        """Return the template file to render."""

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        """Variables available to templates."""
        return {
            "app_package": self.layout.package,
            "name": names.pascal,
            "class_name": f"{names.pascal}{self.suffix}",
            "snake": names.snake,
            "plural": names.plural,
            "human": names.human,
            "table_name": names.plural,
            "title": names.human.title(),
            "plural_title": names.plural.replace("_", " ").title(),
            "route_prefix": names.plural.replace("_", "-"),
        }

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        """Optional hints printed after success."""
        return ()

    def filename(self, names: ComponentNames) -> str:
        """Module file name, e.g. ``product_controller.py``."""
        return f"{names.snake}{self.file_suffix}.py"

    def parse_names(self, raw_name: str) -> ComponentNames:
        """Validate ``raw_name`` and derive its name forms."""
        return parse_component_name(raw_name, self.suffix)

    def render_names(self, names: ComponentNames) -> str:
        """Render the file content for already-validated names."""
        return self.engine.render(self.template_name(names), self.build_context(names))

    def render(self, raw_name: str) -> tuple[ComponentNames, str]:
        """Validate the name and render the file content (no writing)."""
        names = self.parse_names(raw_name)
        return names, self.render_names(names)

    def target(self, names: ComponentNames) -> tuple[Path, Path]:
        """Safe (absolute, relative) target path for ``names``."""
        return self.writer.resolve(self.target_directory, self.filename(names))

    def generate(self, raw_name: str, *, force: bool = False) -> GenerationResult:
        """Validate, render and write the component."""
        names, content = self.render(raw_name)
        return self.write_rendered(names, content, force=force)

    def write_rendered(self, names: ComponentNames, content: str, *, force: bool = False) -> GenerationResult:
        """Write already-rendered content (and a package ``__init__`` if needed)."""
        result = self.writer.write(self.target_directory, self.filename(names), content, force=force)
        notes = list(self.notes(names))
        if self.ensure_package and not (self.root / self.target_directory / "__init__.py").exists():
            init = self.writer.write(
                self.target_directory, "__init__.py", f'"""{self.label} package."""\n'
            )
            notes.insert(0, f"Created package file {init.relative_path.as_posix()}.")
        return GenerationResult(write=result, notes=tuple(notes))

    def module_exists(self, directory: str, module: str) -> bool:
        """True if ``<package>/<directory>/<module>.py`` exists (``directory`` is relative to the package)."""
        return (self.root / self.target_directory_of(directory) / f"{module}.py").is_file()

    def target_directory_of(self, directory: str) -> str:
        return f"{self.layout.package_dir}/{directory}"
