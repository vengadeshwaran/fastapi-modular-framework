"""Concrete generators for controllers, models, services and repositories."""

from fastapi_modular_framework.cli.generators.base import BaseGenerator, GenerationResult
from fastapi_modular_framework.cli.utils.naming import ComponentNames, parse_component_name, to_pascal_case

MODELS_DIR = "models"  # relative to the application package
REPOSITORIES_DIR = "repositories"
MODELS_INIT_MARKER = "# fastapi-modular: managed model imports"  # written by create:project into models/__init__.py


class ControllerGenerator(BaseGenerator):
    """Function-based controller module (matches ``user_controller.py``)."""

    label = "Controller"
    suffix = "Controller"
    file_suffix = "_controller"
    directory = "controllers"

    def template_name(self, names: ComponentNames) -> str:
        return "controller.py.tpl"


class ModelGenerator(BaseGenerator):
    """SQLAlchemy 2.0 model on the project's existing ``Base``."""

    label = "Model"
    directory = MODELS_DIR

    def template_name(self, names: ComponentNames) -> str:
        return "model.py.tpl"

    def write_rendered(self, names: ComponentNames, content: str, *, force: bool = False) -> GenerationResult:
        """Write the model; append its import to ``models/__init__.py`` only when that file is the managed scaffold."""
        result = super().write_rendered(names, content, force=force)
        registered = self._register_import(names)
        if registered is None:
            return result
        notes = tuple(n for n in result.notes if not n.startswith("Import it in")) + (registered,)
        return GenerationResult(write=result.write, notes=notes)

    def _register_import(self, names: ComponentNames) -> str | None:
        init = self.root / self.target_directory / "__init__.py"
        try:
            if not init.is_file() or init.is_symlink():
                return None
            text = init.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        if MODELS_INIT_MARKER not in text:
            return None
        line = f"from {self.layout.package}.models.{names.snake} import {names.pascal}  # noqa: F401"
        relative = self.package_path("models/__init__.py")
        if line in text.splitlines():
            return f"{relative} already imports {names.pascal}."
        newline = "\r\n" if "\r\n" in text else "\n"
        addition = ("" if text.endswith(("\n", "\r")) else newline) + line + newline
        try:
            with init.open("a", encoding="utf-8", newline="") as handle:
                handle.write(addition)
        except OSError:
            return None
        return f"Added the import to {relative}. 'python manage.py make:migration' discovers models automatically."

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"Import it in {self.package_path('models/__init__.py')} so Alembic can detect it:\n"
            f"  from {self.layout.package}.models.{names.snake} import {names.pascal}",
        )


class RepositoryGenerator(BaseGenerator):
    """Repository; full CRUD when the matching model exists, else a skeleton."""

    label = "Repository"
    suffix = "Repository"
    file_suffix = "_repository"
    directory = REPOSITORIES_DIR

    def template_name(self, names: ComponentNames) -> str:
        if self.module_exists(MODELS_DIR, names.snake):
            return "repository.py.tpl"
        return "repository_basic.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        if self.module_exists(MODELS_DIR, names.snake):
            return ()
        return (
            f"Model {self.package_path('models')}/{names.snake}.py was not found, so a skeleton was "
            f"generated. Run 'make:model {names.pascal}' and re-run with --force "
            f"for the full CRUD repository.",
        )


class ServiceGenerator(BaseGenerator):
    """Service; wired to its repository when one exists."""

    label = "Service"
    suffix = "Service"
    file_suffix = "_service"
    directory = "services"

    def template_name(self, names: ComponentNames) -> str:
        if self.module_exists(REPOSITORIES_DIR, f"{names.snake}_repository"):
            return "service.py.tpl"
        return "service_basic.py.tpl"


class ResourceGenerator(BaseGenerator):
    """Pydantic v2 schemas: Create, Update, Response, ListResponse."""

    label = "Resource"
    directory = "schemas"

    def template_name(self, names: ComponentNames) -> str:
        return "scaffold/schema.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"{names.pascal}Response lists its fields explicitly; add new columns "
            f"there deliberately so sensitive data is never exposed by accident.",
        )


class MiddlewareGenerator(BaseGenerator):
    """Pure-ASGI middleware class in ``<package>/middleware`` (not auto-registered)."""

    label = "Middleware"
    suffix = "Middleware"
    directory = "middleware"
    ensure_package = True

    def template_name(self, names: ComponentNames) -> str:
        return "scaffold/middleware.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            "Not registered. Add a MiddlewareSpec for it in the framework's core/middleware.py registry "
            "(see its module docstring).",
        )


class ProviderGenerator(BaseGenerator):
    """Service provider in ``<package>/providers`` (not auto-registered)."""

    label = "Service provider"
    suffix = "ServiceProvider"
    directory = "providers"

    def parse_names(self, raw_name: str) -> ComponentNames:
        # Accept Payment, PaymentProvider and PaymentServiceProvider alike.
        wants_full = to_pascal_case(raw_name).lower().endswith("serviceprovider")
        return parse_component_name(raw_name, "ServiceProvider" if wants_full else "Provider")

    def template_name(self, names: ComponentNames) -> str:
        return "scaffold/provider.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"Not registered. Add {names.pascal}ServiceProvider to PROVIDERS in "
            f"{self.package_path('providers/__init__.py')}.",
        )


class CommandGenerator(BaseGenerator):
    """Custom CLI command module compatible with the command registry."""

    label = "Command"
    suffix = "Command"
    directory = "cli/commands"

    def build_context(self, names: ComponentNames) -> dict[str, str]:
        context = super().build_context(names)
        words = names.snake.split("_")
        context["command_name"] = (
            f"{words[0]}:{'_'.join(words[1:])}" if len(words) > 1 else names.snake
        )
        return context

    def template_name(self, names: ComponentNames) -> str:
        return "scaffold/command.py.tpl"

    def notes(self, names: ComponentNames) -> tuple[str, ...]:
        return (
            f"Not registered. Add {names.snake}.SPEC to the CLI command registry (cli/registry.py of the framework).",
        )
