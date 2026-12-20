"""Read-only framework health checks.

Nothing here writes to the database or filesystem and nothing runs migrations.
Messages never include connection URLs, credentials, tracebacks or raw
exception text: only fixed wording, setting *names* and exception class names.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from importlib import resources
import importlib.util
from pathlib import Path
import sys
from typing import Any

from pydantic import ValidationError

from fastapi_modular_framework.cli.generators.requirements import (
    FRAMEWORK_DISTRIBUTION,
    IMPORT_NAMES,
    INTEGRATION_EXTRAS,
    MODULE_EXTRAS,
    canonical,
    module_runtime,
)
from fastapi_modular_framework.cli.utils.errors import CLIError
from fastapi_modular_framework.cli.utils.paths import ProjectLayout, detect_layout, legacy_layout
from fastapi_modular_framework.core.config import Settings, get_settings
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleError, ModuleRegistry, resolve_activation
from fastapi_modular_framework.framework.modules.drivers import PACKAGE_RULES, package_installed

PACKAGE_NAME = "fastapi_modular_framework"
MIN_PYTHON = (3, 12)

#: Directories of the framework package (relative to it) and of the project (relative to its root).
PACKAGE_DIRECTORIES = (
    "api/routes",
    "cli",
    "controllers",
    "core",
    "database",
    "framework",
    "models",
    "providers",
    "repositories",
    "schemas",
    "services",
    "migrations/versions",
)
PROJECT_DIRECTORIES = ("tests",)
REQUIRED_DIRECTORIES = tuple(f"{PACKAGE_NAME}/{d}" for d in PACKAGE_DIRECTORIES) + PROJECT_DIRECTORIES

PACKAGE_COMPONENTS = (
    "main.py",
    "core/application.py",
    "core/config.py",
    "core/middleware.py",
    "framework/container.py",
    "framework/provider.py",
    "framework/exception_handlers.py",
    "framework/middleware.py",
    "framework/logging.py",
    "cli/registry.py",
)
PROJECT_COMPONENTS = ("manage.py",)
REQUIRED_COMPONENTS = tuple(f"{PACKAGE_NAME}/{c}" for c in PACKAGE_COMPONENTS) + PROJECT_COMPONENTS


def framework_package_dir() -> Path:
    """Where the framework package lives (the installed package; a checkout's ``src`` when developing)."""
    return Path(str(resources.files(PACKAGE_NAME)))


#: Always needed (the core). Packages of optional modules are checked by ``check_dependencies`` for *active* modules only.
CORE_PACKAGES = ("fastapi", "pydantic_settings", "typer")


class Status(str, Enum):
    """Outcome of one check."""

    OK = "OK"
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"


@dataclass(frozen=True)
class CheckResult:
    """One line of the report."""

    name: str
    status: Status
    detail: str = ""


@dataclass(frozen=True)
class HealthReport:
    """All results plus the overall verdict."""

    results: tuple[CheckResult, ...]

    @property
    def overall(self) -> str:
        statuses = {r.status for r in self.results}
        if Status.FAIL in statuses:
            return "UNHEALTHY"
        if Status.WARN in statuses:
            return "DEGRADED"
        return "HEALTHY"

    @property
    def healthy(self) -> bool:
        """False only when a check failed (warnings do not fail the run)."""
        return self.overall != "UNHEALTHY"


def _config_error_summary(exc: ValidationError) -> str:
    """Name the invalid settings without echoing their values."""
    fields = sorted({str(err["loc"][0]) if err["loc"] else "settings" for err in exc.errors()})
    return f"Invalid configuration for: {', '.join(fields)}."


class HealthChecker:
    """Runs every check in order; one failing check never stops the others."""

    def __init__(self, root: "Path | ProjectLayout") -> None:
        layout = root if isinstance(root, ProjectLayout) else detect_layout(root.resolve()) or legacy_layout(root)
        self.layout = layout
        self.root = layout.root
        self.package = framework_package_dir()
        self._plan: Any = None
        self._settings: Settings | None = None
        self._database_ok = False
        self._alembic_ok = False

    def run(self) -> HealthReport:
        checks: tuple[tuple[str, Callable[[], CheckResult]], ...] = (
            ("Python Environment", self.check_python),
            ("Configuration", self.check_configuration),
            ("Dependencies", self.check_dependencies),
            ("Project Structure", self.check_structure),
            ("Framework Components", self.check_components),
            ("Database Connection", self.check_database),
            ("Alembic Configuration", self.check_alembic),
            ("Migration Status", self.check_migrations),
        )
        results = []
        for name, check in checks:
            try:
                results.append(check())
            except CLIError as exc:  # messages of CLIErrors are safe by contract
                results.append(CheckResult(name, Status.FAIL, str(exc)))
            except Exception as exc:  # noqa: BLE001 - isolate checks; never leak details
                results.append(
                    CheckResult(name, Status.FAIL, f"Unexpected error ({type(exc).__name__}).")
                )
        return HealthReport(tuple(results))

    # -- individual checks ---------------------------------------------------
    def check_python(self) -> CheckResult:
        name = "Python Environment"
        version = ".".join(map(str, sys.version_info[:3]))
        if sys.version_info < MIN_PYTHON:
            need = ".".join(map(str, MIN_PYTHON))
            return CheckResult(name, Status.FAIL, f"Python {version} found; {need}+ required.")
        missing = [p for p in CORE_PACKAGES if importlib.util.find_spec(p) is None]
        if missing:
            return CheckResult(name, Status.FAIL, f"Missing packages: {', '.join(missing)}.")
        return CheckResult(name, Status.OK, f"Python {version}")

    def check_configuration(self) -> CheckResult:
        name = "Configuration"
        try:
            self._settings = get_settings()
        except ValidationError as exc:
            self._settings = None
            return CheckResult(name, Status.FAIL, _config_error_summary(exc))
        if not (self.root / ".env").is_file():
            return CheckResult(
                name,
                Status.WARN,
                f"No .env file; using process environment ({self._settings.ENVIRONMENT}).",
            )
        return CheckResult(name, Status.OK, f"Environment: {self._settings.ENVIRONMENT}")

    def check_dependencies(self) -> CheckResult:
        """Packages of the *active* modules and of the selected drivers; nothing is imported or contacted."""
        name = "Dependencies"
        if self._settings is None:
            return CheckResult(name, Status.SKIP, "Skipped: configuration is invalid.")
        try:
            plan = resolve_activation(self._settings, ModuleRegistry(MANIFEST))
        except ModuleError as exc:
            return CheckResult(name, Status.FAIL, self._with_extra_hint(str(exc)))
        self._plan = plan
        missing: list[str] = []
        url = plan.settings.sqlalchemy_database_url if "database" in plan.active else None  # only its scheme is read
        for module in plan.active:
            absent = [
                IMPORT_NAMES[canonical(d)] for d in module_runtime(module, url) if not package_installed(IMPORT_NAMES[canonical(d)])
            ]
            if absent:
                extra = MODULE_EXTRAS.get(module, module)
                missing.append(f"module '{module}' needs {', '.join(absent)} (pip install \"{FRAMEWORK_DISTRIBUTION}[{extra}]\")")
        for module, setting, value, import_name, pip_name in PACKAGE_RULES:
            if module in plan.active and getattr(plan.settings, setting, None) == value and not package_installed(import_name):
                extra = INTEGRATION_EXTRAS.get(canonical(pip_name), pip_name)
                missing.append(f"{setting}={value} needs {import_name} (pip install \"{FRAMEWORK_DISTRIBUTION}[{extra}]\")")
        if missing:
            return CheckResult(name, Status.FAIL, "Missing packages: " + "; ".join(missing) + ".")
        if "notifications" in plan.active and not package_installed("jinja2") and self._has_notification_templates(plan.settings):
            return CheckResult(
                name, Status.WARN, f"Notification templates exist but jinja2 is not installed (pip install \"{FRAMEWORK_DISTRIBUTION}[templates]\")."
            )
        return CheckResult(name, Status.OK, f"{len(plan.active)} active module(s)")

    @staticmethod
    def _with_extra_hint(message: str) -> str:
        """Point a "missing optional package" error at the matching ``fastapi-modular-framework`` extra."""
        for _module, _setting, _value, import_name, pip_name in PACKAGE_RULES:
            if f"'{pip_name}'" in message or f"'{import_name}'" in message:
                extra = INTEGRATION_EXTRAS.get(canonical(pip_name), pip_name)
                return f"{message} Or: pip install \"{FRAMEWORK_DISTRIBUTION}[{extra}]\"."
        return message

    def _has_notification_templates(self, settings: Any) -> bool:
        directory = Path(str(getattr(settings, "NOTIFICATION_TEMPLATE_DIR", "") or ""))
        directory = directory if directory.is_absolute() else self.root / directory
        try:
            return directory.is_dir() and any(entry.is_file() for entry in directory.iterdir())
        except OSError:
            return False

    def _database_active(self) -> bool:
        return self._plan is not None and self._plan.is_active("database")

    def check_structure(self) -> CheckResult:
        missing = [f"{PACKAGE_NAME}/{d}" for d in PACKAGE_DIRECTORIES if not (self.package / d).is_dir()]
        missing += [d for d in PROJECT_DIRECTORIES if not (self.root / d).is_dir()]
        if not self.layout.path.is_dir():
            missing.append(self.layout.package_dir)
        if missing:
            return CheckResult(
                "Project Structure", Status.FAIL, f"Missing directories: {', '.join(missing)}."
            )
        return CheckResult("Project Structure", Status.OK)

    def check_components(self) -> CheckResult:
        missing = [f"{PACKAGE_NAME}/{f}" for f in PACKAGE_COMPONENTS if not (self.package / f).is_file()]
        missing += [f for f in PROJECT_COMPONENTS if not (self.root / f).is_file()]
        if missing:
            return CheckResult(
                "Framework Components", Status.FAIL, f"Missing files: {', '.join(missing)}."
            )
        return CheckResult("Framework Components", Status.OK)

    def check_database(self) -> CheckResult:
        name = "Database Connection"
        if self._settings is None:
            return CheckResult(name, Status.SKIP, "Skipped: configuration is invalid.")
        if self._plan is not None and not self._database_active():
            return CheckResult(name, Status.SKIP, "Skipped: the database module is not enabled.")
        try:
            from fastapi_modular_framework.cli.services.database import check_connection  # lazy: needs the optional database packages
        except ImportError:
            self._database_ok = False
            return CheckResult(name, Status.SKIP, "Skipped: the database packages are not installed.")
        try:
            backend = check_connection(self._settings)
        except CLIError as exc:
            self._database_ok = False
            return CheckResult(name, Status.FAIL, str(exc))
        self._database_ok = True
        return CheckResult(name, Status.OK, backend)

    def check_alembic(self) -> CheckResult:
        name = "Alembic Configuration"
        if self._plan is not None and not self._database_active():
            self._alembic_ok = False
            return CheckResult(name, Status.SKIP, "Skipped: the database module is not enabled.")
        try:
            from fastapi_modular_framework.cli.services.migrations import MigrationService  # lazy: needs alembic
        except ImportError:
            self._alembic_ok = False
            return CheckResult(name, Status.SKIP, "Skipped: alembic is not installed.")
        try:
            service = MigrationService.for_project(self.root)
            heads = service.heads()
            count = len(service.history())
        except CLIError as exc:
            self._alembic_ok = False
            return CheckResult(name, Status.FAIL, str(exc))
        self._alembic_ok = True
        if len(heads) > 1:
            return CheckResult(name, Status.WARN, f"{len(heads)} migration heads: merge them.")
        return CheckResult(name, Status.OK, f"{count} migration(s)")

    def check_migrations(self) -> CheckResult:
        name = "Migration Status"
        if not (self._database_ok and self._alembic_ok):
            return CheckResult(name, Status.SKIP, "Skipped: database or Alembic unavailable.")
        from fastapi_modular_framework.cli.services.migrations import MigrationService  # lazy: needs alembic

        from fastapi_modular_framework.cli.services.migration_scopes import load_project_scope

        scopes = [("framework", MigrationService.for_project(self.root))]  # raises for a configured-but-broken project setup
        if load_project_scope(self.root) is not None:
            scopes.append(("project", MigrationService.for_scope(self.root, "project")))
        problems: list[str] = []
        pending: list[str] = []
        for label, service in scopes:
            status = service.status()  # read-only
            prefix = f"{label}: " if len(scopes) > 1 else ""
            if status.unknown_current:
                return CheckResult(name, Status.FAIL, f"{prefix}Database revision is unknown to this project.")
            if status.has_multiple_heads:
                problems.append(f"{prefix}Multiple migration heads.")
            if status.pending:
                pending.append(f"{prefix}{len(status.pending)} pending migration(s)")
        if problems:
            return CheckResult(name, Status.WARN, " ".join(problems))
        if pending:
            return CheckResult(name, Status.WARN, f"{'; '.join(pending)}; run 'python manage.py migrate'.")
        return CheckResult(name, Status.OK, "Up to date" + (" (framework and project)" if len(scopes) > 1 else ""))
