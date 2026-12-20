"""``create:project``: generate a new, minimal project from the ``templates/project`` templates.

Reuses the shared ``TemplateEngine`` (strict ``{{ var }}`` substitution), ``FileGenerator`` (exclusive
create, path containment) and the project-name rules. Generation is **staged**: every file is rendered and
checked first, written into a hidden sibling directory, and only then moved into place with one rename, so a
failure never leaves a half-written project. Existing user data is never overwritten or deleted.
"""

from collections.abc import Iterable
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import uuid

from fastapi_modular_framework.cli.generators.file_generator import FileGenerator
from fastapi_modular_framework.cli.generators.module_selection import MODULE_LABELS, ModuleSelectionError, resolve_selection
from fastapi_modular_framework._version import __version__
from fastapi_modular_framework.cli.generators.requirements import (
    framework_requirement,
    implied_settings,
    optional_integrations,
    render_requirements,
)
from fastapi_modular_framework.cli.generators.template_engine import TemplateEngine
from fastapi_modular_framework.cli.scaffolding import ScaffoldContext, ScaffoldRegistry
from fastapi_modular_framework.cli.services import project_migration_skeleton as skeleton_module
from fastapi_modular_framework.cli.scaffolding.base import TEMPLATE_ROOT, ModuleScaffold
from fastapi_modular_framework.cli.utils.errors import (
    CLIError,
    FileExistsCLIError,
    InvalidNameError,
    ProjectGenerationError,
    TemplateError,
    UnsafePathError,
)
from fastapi_modular_framework.cli.utils.paths import ensure_within
from fastapi_modular_framework.cli.utils.project_names import ProjectNames, parse_project_name

#: (path inside the project, template name). ``{{ package }}`` in a path is substituted.
PROJECT_FILES: tuple[tuple[str, str], ...] = (
    ("{{ package }}/__init__.py", "project/package_init.py.tpl"),
    ("{{ package }}/main.py", "project/main.py.tpl"),
    ("{{ package }}/api/__init__.py", "project/package_init_api.py.tpl"),
    ("{{ package }}/api/router.py", "project/router.py.tpl"),
    ("{{ package }}/api/routes/__init__.py", "project/package_init_api.py.tpl"),
    ("{{ package }}/api/routes/health.py", "project/health.py.tpl"),
    ("config/__init__.py", "project/config_init.py.tpl"),
    ("config/settings.py", "project/settings.py.tpl"),
    ("tests/__init__.py", "project/tests_init.py.tpl"),
    ("tests/test_health.py", "project/test_health.py.tpl"),
    (".env.example", "project/env.example.tpl"),
    (".gitignore", "project/gitignore.tpl"),
    ("requirements.txt", "project/requirements.txt.tpl"),
    ("pyproject.toml", "project/pyproject.toml.tpl"),
    ("manage.py", "project/manage.py.tpl"),
    ("README.md", "project/README.md.tpl"),
)
EXECUTABLE = frozenset({"manage.py"})


#: Commented, secret-free settings shown in .env.example for each selected module.
ENV_HINTS: dict[str, tuple[str, ...]] = {
    "database": (
        "DATABASE_HOST=localhost",
        "DATABASE_PORT=5432",
        "DATABASE_NAME=change_me",
        "DATABASE_USER=postgres",
        "DATABASE_PASSWORD=   # set it in your own .env; never commit it",
    ),
    "auth": ("JWT_SECRET_KEY=   # required in production: a random string of at least 32 characters",),
    "cache": ("CACHE_DRIVER=memory   # 'redis' needs: pip install redis",),
    "queue": ("QUEUE_DRIVER=database   # 'redis' needs: pip install redis",),
    "scheduler": ("SCHEDULER_LOCK_DRIVER=database   # 'redis' needs: pip install redis",),
    "notifications": ("NOTIFICATION_DEFAULT_CHANNEL=database",),
    "storage": ("STORAGE_DEFAULT_DISK=local   # 's3' needs: pip install boto3",),
    "rate_limiting": ("RATE_LIMIT_DRIVER=memory   # 'redis' needs: pip install redis",),
}


@dataclass(frozen=True)
class ProjectResult:
    names: ProjectNames
    target: Path
    files: tuple[str, ...]  # project-relative, sorted
    modules: tuple[str, ...] = ("core",)  # the FRAMEWORK_MODULES written into the project


def normalise_modules(modules: Iterable[str] | None) -> tuple[str, ...] | None:
    """The final, dependency-complete module list in registry order (``None`` stays ``None``).

    The generator never guesses: every required dependency must already be listed, so a caller that skipped the
    resolution step gets an error instead of a project that cannot start.
    """
    if modules is None:
        return None
    requested = tuple(modules)
    selection = resolve_selection(requested)
    expected = set(selection.modules)
    if set(requested) | {"core"} != expected:
        missing = sorted(expected - set(requested) - {"core"})
        raise ModuleSelectionError(
            f"The module list is missing required dependencies: {', '.join(missing)}. Resolve it first."
        )
    return selection.modules


def resolve_destination(path: str | None, *, cwd: Path | None = None) -> Path:
    """The directory the project directory is created in (must exist and be writable)."""
    if path is None:
        destination = (cwd or Path.cwd()).resolve()
    else:
        if not path.strip() or "\x00" in path:
            raise UnsafePathError("The destination path is empty or invalid.")
        raw = Path(path).expanduser()
        if ".." in raw.parts:
            raise UnsafePathError("Refusing a destination containing '..'; give the directory directly.")
        destination = (raw if raw.is_absolute() else (cwd or Path.cwd()) / raw).resolve()
    if not destination.exists():
        raise ProjectGenerationError(f"Destination directory does not exist: {destination}")
    if not destination.is_dir():
        raise ProjectGenerationError(f"Destination is not a directory: {destination}")
    if not os.access(destination, os.W_OK | os.X_OK):
        raise ProjectGenerationError(f"Destination is not writable: {destination}")
    return destination


def _class_of(path: str) -> str:
    return path.partition(":")[2]


def _project_class(path: str) -> str:
    """The project subclass of a framework provider: ``QueueServiceProvider`` -> ``ProjectQueueServiceProvider``."""
    return f"Project{_class_of(path)}"


def _tuple_literal(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(json.dumps(v) for v in values) + ("," if len(values) == 1 else "") + ")"


def _modules_readme(modules: tuple[str, ...], summaries: str, *, optional: bool) -> str:
    rows = "\n".join(f"* **{MODULE_LABELS.get(m, (m, ''))[0]}** (`{m}`)" for m in modules)
    if modules == ("core",):
        return (
            f"Only the framework core is enabled (`FRAMEWORK_MODULES` in `.env.example` and `config/settings.py`).\n\n"
            "To add a module later, list it (and the modules it requires) in `FRAMEWORK_MODULES` and add its packages to\n"
            "`requirements.txt`, or create a new project with `python manage.py create:project NAME --modules ...`."
        )
    text = (
        f"Enabled modules (`FRAMEWORK_MODULES` in `.env.example` and `config/settings.py`):\n\n{rows}\n\n"
        "Framework code (managers, providers, drivers) stays in the framework; this project only contains its own\n"
        "extension points under `modules/`, `providers/` and `models/`. To change the modules edit `FRAMEWORK_MODULES`\n"
        "(required dependencies must be listed too) and `requirements.txt`.\n"
    )
    if optional:
        text += "\nOptional drivers are never installed implicitly: `requirements.txt` lists the packages they need in a comment.\n"
    return text + "\n" + summaries.rstrip()


class ProjectGenerator:
    """Renders, stages and installs one project."""

    def __init__(
        self,
        destination: Path,
        engine: TemplateEngine | None = None,
        modules: Iterable[str] | None = None,
    ) -> None:
        """``modules`` is the final, resolved module list. ``None`` keeps the original behavior (core only,
        written as ``FRAMEWORK_MODULES=[]``)."""
        self.modules = normalise_modules(modules)
        self.scaffolds = ScaffoldRegistry()
        self.destination = destination.resolve()
        self.engine = engine or TemplateEngine()

    # ---------------------------------------------------------------- planning (no writes)
    def context(self, names: ProjectNames, target: Path) -> dict[str, str]:
        modules = self.modules or ("core",)
        scaffolds = self.scaffolds.for_modules(modules)
        ctx = ScaffoldContext(package=names.package, title=names.title, modules=modules)
        overrides = implied_settings(modules)
        env_lines: list[str] = []
        for name in modules:
            hints = [line for line in ENV_HINTS.get(name, ()) if line.partition("=")[0] not in overrides]
            if hints:
                env_lines += [f"# --- {name} ---", *(f"# {line}" for line in hints)]
        env_lines += [f"{key}={value}" for key, value in overrides.items()]
        extra_settings = "".join(
            f'\n    # {key} defaults to a module that is not enabled here.\n    {key}: str = "{value}"'
            for key, value in overrides.items()
        ) + "".join(
            f"\n    {self.engine.render_string(line, {'package': names.package})}" for sc in scaffolds for line in sc.settings
        )
        providers = [sc for sc in scaffolds if sc.provider]
        if providers:  # the project's provider factory, used by the web app and every CLI process
            extra_settings += (
                "\n    # Project providers (see providers/__init__.py): loaded by the web app and by the CLI workers.\n"
                f'    FRAMEWORK_PROVIDER_FACTORY: str | None = "{names.package}.providers:provider_classes"'
            )
        gitignore = [line for sc in scaffolds for line in sc.gitignore]
        return {
            "name": names.pascal,
            "slug": names.slug,
            "package": names.package,
            "title": names.title,
            "framework_requirement": framework_requirement(__version__, modules, overrides),
            "framework_version": __version__,
            "framework_major": __version__.split(".")[0],
            "modules_json": json.dumps(self.modules if self.modules is not None else [], separators=(",", ":")),
            "modules_literal": json.dumps(list(self.modules) if self.modules is not None else []),
            "modules_text": ", ".join(modules),
            "extra_settings": extra_settings,
            "env_modules": "".join(f"{line}\n" for line in env_lines),
            "requirements": render_requirements(names.title, modules, overrides, framework_version=__version__),
            "modules_readme": self._modules_readme(ctx, scaffolds),
            "provider_overrides": "".join(
                f'    "{sc.provider.base}": "{names.package}.providers.{sc.provider.name}:{_project_class(sc.provider.base)}",\n'
                for sc in providers
                if sc.provider
            ),
            "modules_tuple": _tuple_literal(modules),
            "provider_names_tuple": _tuple_literal(tuple(_project_class(sc.provider.base) for sc in providers if sc.provider)),
            "migrations_table": skeleton_module.pyproject_table(names.package, "\n") if "database" in modules else "",
            "gitignore_extra": ("\n# Storage (local disks)\n" + "".join(f"{line}\n" for line in gitignore)) if gitignore else "",
        }

    def scaffold_files(self, names: ProjectNames, target: Path) -> list[tuple[str, str, bool]]:
        """``(path, template, raw)`` of the files the selected modules add (no writes)."""
        modules = self.modules or ("core",)
        scaffolds = self.scaffolds.for_modules(modules)
        entries: list[tuple[str, str]] = []
        raw: dict[str, bool] = {}
        for scaffold in scaffolds:
            for file in scaffold.files:
                entries.append((file.path, f"{TEMPLATE_ROOT}/{file.template}"))
                raw[file.path] = file.raw
            if scaffold.provider:
                path = f"{{{{ package }}}}/providers/{scaffold.provider.name}.py"
                entries.append((path, f"{TEMPLATE_ROOT}/{scaffold.provider.template}"))
        if any(sc.provider for sc in scaffolds):
            entries.append(("{{ package }}/providers/__init__.py", "project/providers_init.py.tpl"))
        if any(f.path.startswith("{{ package }}/modules/") for sc in scaffolds for f in sc.files):
            entries.append(("{{ package }}/modules/__init__.py", "project/modules_init.py.tpl"))
        if scaffolds:
            entries.append(("tests/test_modules.py", "project/test_modules.py.tpl"))
        return [(p, t, raw.get(p, False)) for p, t in entries]

    def _modules_readme(self, ctx: ScaffoldContext, scaffolds: tuple[ModuleScaffold, ...]) -> str:
        return _modules_readme(ctx.modules, self._summaries(ctx, scaffolds), optional=bool(optional_integrations(ctx.modules, implied_settings(ctx.modules))))

    def _summaries(self, ctx: ScaffoldContext, scaffolds: tuple[ModuleScaffold, ...]) -> str:
        variables = {"package": ctx.package, "title": ctx.title}
        return "\n".join(
            self.engine.render(f"{TEMPLATE_ROOT}/{sc.summary_template}", variables).rstrip() + "\n"
            for sc in scaffolds
            if sc.summary_template
        )

    def render_all(self, names: ProjectNames, target: Path) -> dict[str, str]:
        """Render every file; refuses unsafe paths and Python that does not compile."""
        context = self.context(names, target)
        files: dict[str, str] = {}
        extra = self.scaffold_files(names, target)  # files of the selected modules only
        entries = [(p, t, False) for p, t in PROJECT_FILES] + extra
        self.scaffolds.check_paths(self.engine.render_string(p, context) for p, _t, _r in entries)
        for raw_path, template, raw in entries:
            relative = self.engine.render_string(raw_path, context)
            posix = PurePosixPath(relative)
            if posix.is_absolute() or ".." in posix.parts or "\\" in relative or not relative:
                raise UnsafePathError(f"Unsafe project file path '{relative}'.")
            if relative in files:
                raise ProjectGenerationError(f"Template list produces '{relative}' twice.")
            content = self.engine.load(template) if raw else self.engine.render(template, context)
            if relative.endswith(".py"):
                try:
                    compile(content, relative, "exec")
                except SyntaxError as exc:  # a template bug must never reach the user's disk
                    raise TemplateError(f"Template '{template}' generated invalid Python: {exc.msg} (line {exc.lineno}).") from exc
            files[relative] = content
        if "database" in (self.modules or ()):  # the project's own migration skeleton (core-only projects get none)
            skeleton = skeleton_module.skeleton_files(names.package)
            self.scaffolds.check_paths([*files, *skeleton])
            skeleton_module.validate({**skeleton, "pyproject.toml": files["pyproject.toml"]})  # the existing project-scope loader accepts it
            files.update(skeleton)
        return files

    def check_target(self, target: Path, *, force: bool) -> None:
        """Define what may be generated into: a missing path, or (with force) an EMPTY directory."""
        ensure_within(target, self.destination)
        if target.is_symlink():
            raise FileExistsCLIError(f"'{target.name}' is a symbolic link; refusing to generate into it.")
        if not target.exists():
            return
        if not target.is_dir():
            raise FileExistsCLIError(f"'{target.name}' already exists and is not a directory.")
        if any(target.iterdir()):
            raise FileExistsCLIError(
                f"Directory '{target.name}' already exists and is not empty. Nothing was changed.\n"
                f"create:project never overwrites or deletes existing files, with or without --force; "
                f"choose another name or destination."
            )
        if not force:
            raise FileExistsCLIError(
                f"Directory '{target.name}' already exists (it is empty). Use --force to generate into it."
            )

    # ------------------------------------------------------------------------- generation
    def generate(self, raw_name: str, *, force: bool = False) -> ProjectResult:
        names = parse_project_name(raw_name)
        target = self.destination / names.slug
        self.check_target(target, force=force)
        files = self.render_all(names, target)  # nothing is on disk yet

        staging = self.destination / f".{names.slug}.tmp-{uuid.uuid4().hex[:8]}"
        try:
            staging.mkdir()
            writer = FileGenerator(staging)
            for relative, content in files.items():
                directory, _, filename = relative.rpartition("/")
                writer.write(directory, filename, content)
                if relative in EXECUTABLE:
                    path = staging / relative
                    path.chmod(path.stat().st_mode | 0o111)
            self._install(staging, target, force=force)
        except CLIError:
            self._discard(staging)
            raise
        except BaseException as exc:
            self._discard(staging)
            if isinstance(exc, OSError):
                raise ProjectGenerationError(
                    f"Could not generate the project ({type(exc).__name__}: {exc.strerror or exc}). Nothing was left behind."
                ) from exc
            raise
        return ProjectResult(
            names=names, target=target, files=tuple(sorted(files)), modules=self.modules or ("core",)
        )

    def _install(self, staging: Path, target: Path, *, force: bool) -> None:
        """Move the finished staging directory into place (one rename)."""
        created_empty_dir_removed = False
        try:
            if target.exists():  # an empty directory (checked above); rmdir refuses anything else
                self.check_target(target, force=force)
                target.rmdir()
                created_empty_dir_removed = True
            staging.rename(target)
        except OSError as exc:
            if created_empty_dir_removed:
                try:
                    target.mkdir()  # put back what the user had
                except OSError:
                    pass
            raise ProjectGenerationError(
                f"Could not move the generated project into place ({exc.strerror or exc}); the destination changed while generating."
            ) from exc

    def _discard(self, staging: Path) -> None:
        """Remove only the staging directory this run created."""
        if staging.parent == self.destination and staging.name.startswith(".") and ".tmp-" in staging.name and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


__all__ = [
    "PROJECT_FILES",
    "ProjectGenerator",
    "ProjectResult",
    "normalise_modules",
    "resolve_destination",
    "InvalidNameError",
]
