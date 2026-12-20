"""CRUD module generator: composes single-file generators into one operation."""

from dataclasses import dataclass
from pathlib import Path

from fastapi_modular_framework.cli.generators.base import BaseGenerator
from fastapi_modular_framework.cli.generators.components import (
    ControllerGenerator,
    ModelGenerator,
    RepositoryGenerator,
    ResourceGenerator,
    ServiceGenerator,
)
from fastapi_modular_framework.cli.generators.file_generator import WriteResult
from fastapi_modular_framework.cli.generators.template_engine import TemplateEngine
from fastapi_modular_framework.cli.utils.errors import FileExistsCLIError
from fastapi_modular_framework.cli.utils.naming import ComponentNames, parse_component_name
from fastapi_modular_framework.cli.utils.paths import ProjectLayout, detect_layout, legacy_layout


class _Fixed:
    """Mixin: always use one template (a CRUD module's files are a known set,
    so template choice must not depend on which files exist yet)."""

    fixed_template: str

    def template_name(self, names: ComponentNames) -> str:
        return self.fixed_template


class _CrudModel(_Fixed, ModelGenerator):
    fixed_template = "scaffold/model_crud.py.tpl"


class _CrudResource(_Fixed, ResourceGenerator):
    fixed_template = "scaffold/schema.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return ()


class _CrudRepository(_Fixed, RepositoryGenerator):
    fixed_template = "repository.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return ()


class _CrudService(_Fixed, ServiceGenerator):
    fixed_template = "scaffold/service_crud.py.tpl"


class _CrudController(_Fixed, ControllerGenerator):
    fixed_template = "scaffold/controller_crud.py.tpl"


class _CrudRoute(_Fixed, BaseGenerator):
    label = "API route"
    directory = "api/routes"
    fixed_template = "scaffold/route_crud.py.tpl"

    def filename(self, names: ComponentNames) -> str:
        return f"{names.plural}.py"


@dataclass(frozen=True)
class CrudResult:
    """Files written for one CRUD module (in creation order)."""

    names: ComponentNames
    files: tuple[tuple[str, WriteResult], ...]
    notes: tuple[str, ...]


class CrudGenerator:
    """Generate model, schemas, repository, service, controller and route.

    All names and targets are validated and rendered first; if any target
    already exists (and ``force`` is not set) nothing is written at all.
    """

    label = "CRUD module"

    def __init__(self, root: Path, engine: TemplateEngine | None = None, layout: ProjectLayout | None = None) -> None:
        engine = engine or TemplateEngine()
        self.root = root.resolve()
        self.layout = layout or detect_layout(self.root) or legacy_layout(self.root)
        self.parts: tuple[tuple[str, BaseGenerator], ...] = (
            ("Model", _CrudModel(root, engine, self.layout)),
            ("Schema", _CrudResource(root, engine, self.layout)),
            ("Repository", _CrudRepository(root, engine, self.layout)),
            ("Service", _CrudService(root, engine, self.layout)),
            ("Controller", _CrudController(root, engine, self.layout)),
            ("API route", _CrudRoute(root, engine, self.layout)),
        )

    def generate(self, raw_name: str, *, force: bool = False) -> CrudResult:
        names = parse_component_name(raw_name)
        rendered = [
            (label, generator, generator.render_names(names), generator.target(names))
            for label, generator in self.parts
        ]

        if not force:
            existing = [rel.as_posix() for _, _, _, (path, rel) in rendered if path.exists()]
            if existing:
                raise FileExistsCLIError(
                    "CRUD module not generated; these files already exist:\n  "
                    + "\n  ".join(existing)
                    + "\nNothing was written. Use --force to overwrite them."
                )

        written: list[tuple[str, WriteResult]] = []
        for label, generator, content, _ in rendered:
            result = generator.write_rendered(names, content, force=force)
            written.append((label, result.write))

        route_module = names.plural
        notes = (
            f"Review the model, then run 'python manage.py make:migration create_{names.plural}_table' "
            f"(models are discovered automatically; {self.layout.package_dir}/models/__init__.py is only extended by make:model/make:crud "
            f"when it carries the scaffold marker; make:crud never creates or applies a migration).",
            f"Register the route in {self.layout.package_dir}/api/router.py:\n"
            f"  from {self.layout.package}.api.routes.{route_module} import router as {route_module}_router\n"
            f"  app.include_router({route_module}_router, prefix=api_prefix)",
        )
        return CrudResult(names=names, files=tuple(written), notes=notes)
