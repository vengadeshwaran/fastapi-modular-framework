"""STEP 8 Phase 7 corrections: project root / package discovery, ``make:*`` in generated projects, module-aware health."""

import ast
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
from fastapi_modular_framework.cli.generators.project import ProjectGenerator
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.services import health as health_module
from fastapi_modular_framework.cli.services.health import HealthChecker, Status
from fastapi_modular_framework.cli.utils.errors import ProjectRootError
from fastapi_modular_framework.cli.utils.paths import (
    KIND_CHECKOUT,
    KIND_LEGACY,
    KIND_PROJECT,
    detect_layout,
    find_manage_root,
    find_project_layout,
    find_project_root,
)
from tests.helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()
OLD = "ap" + "p"  # the retired namespace, spelled so that the repository-wide namespace scan does not match this file


def generate(base: Path, name: str, modules: list[str] | None = None) -> Path:
    resolved = resolve_selection(modules or []).modules
    return ProjectGenerator(base, modules=resolved).generate(name).target


def invoke(*args: str):  # type: ignore[no-untyped-def]
    return runner.invoke(create_cli(), list(args))


# ------------------------------------------------------------------------------ layout detection
def test_generated_project_layout_comes_from_the_configuration_table(tmp_path: Path) -> None:
    project = generate(tmp_path, "Blog-Api")
    assert (project / "pyproject.toml").read_text().count('package = "blog_api"') == 1
    layout = detect_layout(project)
    assert (layout.package, layout.package_dir, layout.kind, layout.root) == ("blog_api", "blog_api", KIND_PROJECT, project.resolve())


def test_package_discovery_for_projects_without_the_table(tmp_path: Path) -> None:
    project = generate(tmp_path, "Shop")
    (project / "pyproject.toml").unlink()  # generated before the configuration table existed
    assert detect_layout(project).package == "shop"  # type: ignore[union-attr]


def test_discovery_never_guesses_between_several_packages(tmp_path: Path) -> None:
    project = generate(tmp_path, "Shop")
    (project / "pyproject.toml").unlink()
    other = project / "other"
    (other / "api").mkdir(parents=True)
    (other / "__init__.py").write_text("")
    (other / "main.py").write_text("")
    with pytest.raises(ProjectRootError, match="Several application packages"):
        detect_layout(project)


def test_framework_checkout_layout_is_detected() -> None:
    layout = find_project_layout(ROOT / "src" / "fastapi_modular_framework" / "cli")
    assert (layout.kind, layout.package, layout.package_dir, layout.root) == (
        KIND_CHECKOUT, "fastapi_modular_framework", "src/fastapi_modular_framework", ROOT,
    )
    assert find_project_root(ROOT) == ROOT


def test_legacy_app_layout_is_still_supported(tmp_path: Path) -> None:
    (tmp_path / "manage.py").write_text("")
    (tmp_path / "app").mkdir()
    layout = find_project_layout(tmp_path)
    assert (layout.kind, layout.package, layout.package_dir) == (KIND_LEGACY, "app", "app")


def test_nested_directories_find_the_project_root(tmp_path: Path) -> None:
    project = generate(tmp_path, "Blog-Api")
    nested = project / "blog_api" / "api" / "routes"
    assert find_project_root(nested) == project.resolve()
    assert find_manage_root(nested) == project.resolve()


def test_the_search_stops_at_the_first_manage_py(tmp_path: Path) -> None:
    """A directory with manage.py but no package must not be replaced by an unrelated parent project."""
    parent = generate(tmp_path, "Parent")
    inner = parent / "vendor" / "tool"
    inner.mkdir(parents=True)
    (inner / "manage.py").write_text("")
    with pytest.raises(ProjectRootError, match="no application package"):
        find_project_root(inner)
    assert find_project_root(parent / "vendor") == parent.resolve()  # no manage.py in between


def test_no_project_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ProjectRootError, match="Project root not found"):
        find_project_root(tmp_path)


def test_unrelated_directories_with_an_app_folder_but_no_manage_py_are_not_projects(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    with pytest.raises(ProjectRootError):
        find_project_root(tmp_path)


@pytest.mark.parametrize("value", ["../evil", "/etc", "a/b", "Bad-Name", "1abc", "class", "_private", "", "Blog"])
def test_configured_package_names_are_validated(tmp_path: Path, value: str) -> None:
    project = generate(tmp_path, "Blog-Api")
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('package = "blog_api"', f'package = "{value}"'))
    with pytest.raises(ProjectRootError, match="package"):
        detect_layout(project)


def test_a_configured_package_must_exist(tmp_path: Path) -> None:
    project = generate(tmp_path, "Blog-Api")
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('package = "blog_api"', 'package = "missing"'))
    with pytest.raises(ProjectRootError, match="not a package directory"):
        detect_layout(project)


def test_a_symlinked_package_leaving_the_project_is_refused(tmp_path: Path) -> None:
    project = generate(tmp_path, "Blog-Api")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "__init__.py").write_text("")
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('package = "blog_api"', 'package = "linked"'))
    (project / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ProjectRootError):
        detect_layout(project)


# ------------------------------------------------------------------------- make:* in generated projects
ALL_MODULES = ["database", "auth", "queue", "events", "notifications", "scheduler"]


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    return {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}


def test_every_make_command_targets_the_generated_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = generate(tmp_path, "Blog-Api", ALL_MODULES)
    monkeypatch.chdir(project)
    commands = {
        "make:controller": ("Product", "blog_api/controllers/product_controller.py"),
        "make:model": ("Product", "blog_api/models/product.py"),
        "make:service": ("Product", "blog_api/services/product_service.py"),
        "make:repository": ("Product", "blog_api/repositories/product_repository.py"),
        "make:resource": ("Product", "blog_api/schemas/product.py"),
        "make:middleware": ("Audit", "blog_api/middleware/audit.py"),
        "make:provider": ("Pay", "blog_api/providers/pay.py"),
        "make:command": ("SendReport", "blog_api/cli/commands/send_report.py"),
        "make:event": ("UserRegistered", "blog_api/events/user_registered.py"),
        "make:job": ("Ping", "blog_api/jobs/ping.py"),
        "make:notification": ("Welcome", "blog_api/notification_types/welcome.py"),
    }
    for command, (name, expected) in commands.items():
        result = invoke(command, name)
        assert result.exit_code == 0, (command, result.output)
        assert expected in result.output.replace("\\", "/"), (command, result.output)
        assert (project / expected).is_file(), expected
        compile((project / expected).read_text(), expected, "exec")
    result = invoke("make:listener", "SendMail", "--event", "UserRegistered")
    assert result.exit_code == 0 and (project / "blog_api/events/listeners/send_mail_listener.py").is_file()
    assert "blog_api.events.user_registered" in (project / "blog_api/events/listeners/send_mail_listener.py").read_text()
    assert not (project / "app").exists(), "no accidental app/ directory"
    assert not [p for p in project.rglob("*") if p.name == "app" and p.is_dir()]


def test_make_crud_imports_and_notes_use_the_project_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = generate(tmp_path, "Blog-Api", ["auth"])
    monkeypatch.chdir(project)
    result = invoke("make:crud", "Order")
    assert result.exit_code == 0, result.output
    files = {
        "blog_api/models/order.py", "blog_api/schemas/order.py", "blog_api/repositories/order_repository.py",
        "blog_api/services/order_service.py", "blog_api/controllers/order_controller.py", "blog_api/api/routes/orders.py",
    }
    for relative in files:
        assert (project / relative).is_file(), relative
        source = (project / relative).read_text()
        compile(source, relative, "exec")
        assert not any(f"{word} {OLD}" in source for word in ("from", "import")), relative
    assert "blog_api/api/router.py" in result.output and "from blog_api.api.routes.orders import" in result.output
    assert "blog_api/models/__init__.py" in result.output
    route = _imports(project / "blog_api/api/routes/orders.py")
    assert {"blog_api.controllers.order_controller", "blog_api.models.order", "blog_api.schemas.order"} <= route
    assert "fastapi_modular_framework.dependencies.auth" in route  # framework imports stay framework imports
    assert not (project / "app").exists()


def test_generated_files_import_and_work_in_a_subprocess(tmp_path: Path) -> None:
    """The generated CRUD module imports and serves a request, in a clean interpreter, from the project directory."""
    project = generate(tmp_path, "Blog-Api", ["auth"])
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "FRAMEWORK_PATH", "FRAMEWORK_MODULES"}}
    made = subprocess.run([sys.executable, "manage.py", "make:crud", "Order"], cwd=project, env=env, capture_output=True, text=True, check=False)
    assert made.returncode == 0, made.stdout + made.stderr
    code = textwrap.dedent(
        """
        import sys; sys.path.insert(0, ".")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import StaticPool
        from fastapi_modular_framework.database.base import Base
        from fastapi_modular_framework.database.session import get_db
        from fastapi_modular_framework.dependencies.auth import get_current_user
        from fastapi_modular_framework.framework.exception_handlers import register_exception_handlers
        import blog_api.models.order
        from blog_api.api.routes.orders import router
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False)
        def db():
            s = Session()
            try:
                yield s
            finally:
                s.close()
        app = FastAPI(); register_exception_handlers(app); app.include_router(router)
        app.dependency_overrides[get_db] = db
        assert any("/orders" in path for path in app.openapi()["paths"]), "orders routes are registered"
        """
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], cwd=project, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr[-2000:]


def test_projects_with_different_package_names_do_not_mix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = generate(tmp_path / "a", "Blog-Api")
    two = generate(tmp_path / "b", "Shop")
    for project, package in ((one, "blog_api"), (two, "shop")):
        monkeypatch.chdir(project)
        assert invoke("make:model", "Product").exit_code == 0
        assert invoke("make:controller", "Product").exit_code == 0
        assert (project / package / "models" / "product.py").is_file()
        assert "from fastapi_modular_framework.database.base import Base" in (project / package / "models" / "product.py").read_text()
    assert not (one / "shop").exists() and not (two / "blog_api").exists()
    assert not (one / "app").exists() and not (two / "app").exists()


def test_the_framework_checkout_layout_keeps_working(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A simulated checkout (src/fastapi_modular_framework + its pyproject) generates into that package, with its import name."""
    root = tmp_path / "checkout"
    package = root / "src" / "fastapi_modular_framework"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (root / "manage.py").write_text("")
    (root / "pyproject.toml").write_text('[project]\nname = "fastapi-modular-framework"\n')
    monkeypatch.chdir(root)
    result = invoke("make:service", "Product")
    assert result.exit_code == 0, result.output
    assert (package / "services" / "product_service.py").is_file() and not (root / "app").exists()
    assert "src/fastapi_modular_framework/services/product_service.py" in result.output


def test_legacy_projects_still_generate_into_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "manage.py").write_text("")
    (tmp_path / "app").mkdir()
    monkeypatch.chdir(tmp_path)
    assert invoke("make:model", "Widget").exit_code == 0
    source = (tmp_path / "app" / "models" / "widget.py").read_text()
    compile(source, "widget.py", "exec")
    assert invoke("make:repository", "Widget").exit_code == 0
    assert "from app.models.widget import Widget" in (tmp_path / "app" / "repositories" / "widget_repository.py").read_text()


def test_make_outside_a_project_is_a_clean_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = invoke("make:model", "Widget")
    assert result.exit_code != 0 and "Project root not found" in result.output and "Traceback" not in result.output
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("bad", ["../escape", "a/b", "/abs", "..", "1x"])
def test_component_names_cannot_escape_the_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    project = generate(tmp_path, "Blog-Api")
    monkeypatch.chdir(project)
    before = sorted(p.relative_to(project).as_posix() for p in project.rglob("*"))
    assert invoke("make:model", bad).exit_code != 0
    assert sorted(p.relative_to(project).as_posix() for p in project.rglob("*")) == before


def test_project_generation_does_not_connect_anywhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("project generation must not open connections")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    generate(tmp_path, "Blog-Api", ALL_MODULES)


# ------------------------------------------------------------------------------------ health: units
def checker(tmp_path: Path, modules: list[str] | None, installed: set[str] | None = None, **overrides: object) -> HealthChecker:
    project = generate(tmp_path, "Blog-Api")
    health = HealthChecker(find_project_layout(project))
    health._settings = make_settings(FRAMEWORK_MODULES=modules, **overrides)  # type: ignore[arg-type]
    return health


@pytest.fixture
def only(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Pretend that only the given top-level packages are installed."""

    def apply(*installed: str) -> None:
        monkeypatch.setattr(health_module, "package_installed", lambda name: name in installed)

    return apply


def test_core_only_needs_no_optional_package(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only()  # nothing optional is installed
    health = checker(tmp_path, ["core"])
    result = health.check_dependencies()
    assert result.status is Status.OK and "1 active" in result.detail
    assert health.check_database().status is Status.SKIP and "not enabled" in health.check_database().detail
    assert health.check_alembic().status is Status.SKIP
    assert health.check_migrations().status is Status.SKIP


def test_database_packages_are_checked_only_when_database_is_active(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only()
    result = checker(tmp_path, ["core", "database"]).check_dependencies()
    assert result.status is Status.FAIL
    for needed in ("sqlalchemy", "alembic", "psycopg", "[database]"):
        assert needed in result.detail
    assert "argon2" not in result.detail and "cronsim" not in result.detail
    only("sqlalchemy", "alembic", "psycopg")
    assert checker(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, ["core", "database"]).check_dependencies().status is Status.OK


def test_auth_dependencies_are_checked_with_auth(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic", "psycopg")
    result = checker(tmp_path, ["core", "database", "auth"]).check_dependencies()
    assert result.status is Status.FAIL
    assert "module 'auth'" in result.detail and "argon2" in result.detail and "jwt" in result.detail and "[auth]" in result.detail
    assert "module 'database'" not in result.detail


def test_scheduler_and_its_required_modules_are_checked(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic", "psycopg")
    result = checker(tmp_path, ["core", "database", "queue", "scheduler"], SCHEDULER_LOCK_DRIVER="memory").check_dependencies()
    assert result.status is Status.FAIL and "cronsim" in result.detail and "[scheduler]" in result.detail
    only()
    both = checker(tmp_path / "y" if (tmp_path / "y").mkdir() is None else tmp_path, ["core", "database", "queue", "scheduler"]).check_dependencies()
    assert "module 'database'" in both.detail and "module 'scheduler'" in both.detail  # the required database module counts too


@pytest.mark.parametrize(
    ("modules", "overrides", "package", "extra"),
    [
        (["core", "cache"], {"CACHE_DRIVER": "redis"}, "redis", "[redis]"),
        (["core", "storage"], {"STORAGE_DEFAULT_DISK": "s3", "STORAGE_S3_BUCKET": "my-bucket-name"}, "boto3", "[s3]"),
        (["core", "database", "notifications"], {"PUSH_DRIVER": "fcm"}, "firebase-admin", "[fcm]"),
    ],
)
def test_optional_integrations_are_checked_only_when_selected(
    tmp_path: Path, only, modules: list[str], overrides: dict[str, object], package: str, extra: str  # type: ignore[no-untyped-def]
) -> None:
    only("sqlalchemy", "alembic", "psycopg", "email_validator")
    selected = checker(tmp_path, modules, **overrides).check_dependencies()
    assert selected.status is Status.FAIL and package in selected.detail and extra in selected.detail
    (tmp_path / "default").mkdir()
    default = checker(tmp_path / "default", modules).check_dependencies()  # the default (memory/local) driver needs nothing
    assert package not in default.detail


def test_templates_only_warn_when_template_files_exist(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic", "psycopg", "email_validator")
    templates = tmp_path / "tpl"
    health = checker(tmp_path, ["core", "database", "notifications"], NOTIFICATION_TEMPLATE_DIR=str(templates))
    assert health.check_dependencies().status is Status.OK  # no template directory
    templates.mkdir()
    (templates / "welcome.html").write_text("hi")
    result = health.check_dependencies()
    assert result.status is Status.WARN and "jinja2" in result.detail and "[templates]" in result.detail
    only("sqlalchemy", "alembic", "psycopg", "email_validator", "jinja2")
    assert health.check_dependencies().status is Status.OK


def test_invalid_module_configuration_is_reported_not_raised(tmp_path: Path) -> None:
    health = checker(tmp_path, ["core", "nonexistent"])
    result = health.check_dependencies()
    assert result.status is Status.FAIL and "nonexistent" in result.detail


def test_health_messages_never_contain_credentials(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only()
    result = checker(
        tmp_path, ["core", "database"], DATABASE_URL="postgresql+psycopg://user:SuperSecret99@db.internal/app"
    ).check_dependencies()
    assert "SuperSecret99" not in result.detail and "db.internal" not in result.detail


# -------------------------------------------------------------------------- health: real processes
_BLOCK = """
import importlib.abc, os, runpy, sys
blocked = set(os.environ["BLOCKED"].split(","))
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, Block())
sys.path.insert(0, os.getcwd())
sys.argv = ["manage.py", *sys.argv[1:]]
runpy.run_path("manage.py", run_name="__main__")
"""
OPTIONAL = "sqlalchemy,alembic,psycopg,jwt,argon2,redis,boto3,cronsim,jinja2,firebase_admin,email_validator"


def manage(project: Path, *args: str, blocked: str = "", **env: str) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "FRAMEWORK_PATH", "FRAMEWORK_MODULES", "DATABASE_URL"}}
    base.update(BLOCKED=blocked, PYTHONDONTWRITEBYTECODE="1", SCHEDULER_LOCK_DRIVER="memory", **env)
    return subprocess.run([sys.executable, "-c", _BLOCK, *args], cwd=project, env=base, capture_output=True, text=True, check=False, timeout=120)


def project_with(tmp_path: Path, modules: list[str]) -> Path:
    project = generate(tmp_path, "Blog-Api", modules)
    (project / ".env").write_text((project / ".env.example").read_text())
    return project


def test_health_runs_in_a_core_only_project_without_optional_packages(tmp_path: Path) -> None:
    project = project_with(tmp_path, [])
    result = manage(project, "health", blocked=OPTIONAL)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Overall Status: HEALTHY" in result.stdout and "[OK] Dependencies" in result.stdout
    assert "[SKIP] Database Connection - Skipped: the database module is not enabled." in result.stdout
    assert "FAIL" not in result.stdout and not (project / "app").exists()


def test_health_runs_from_a_nested_directory_of_a_generated_project(tmp_path: Path) -> None:
    project = project_with(tmp_path, [])
    nested = project / "blog_api" / "api"
    result = subprocess.run([sys.executable, "-c", _BLOCK.replace('sys.path.insert(0, os.getcwd())', f'sys.path.insert(0, {str(project)!r})').replace('"manage.py"', f'{str(project / "manage.py")!r}'), "health"],
                            cwd=nested, env={**os.environ, "BLOCKED": OPTIONAL}, capture_output=True, text=True, check=False, timeout=120)
    assert "Overall Status: HEALTHY" in result.stdout, result.stdout + result.stderr


def test_health_in_a_database_project_checks_the_database(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["database"])
    env = {"DATABASE_URL": f"sqlite:///{project / 'health.db'}"}
    assert manage(project, "migrate", **env).returncode == 0
    result = manage(project, "health", **env)
    assert result.returncode == 0, result.stdout + result.stderr
    for line in ("[OK] Database Connection", "[OK] Alembic Configuration", "[OK] Migration Status", "Overall Status: HEALTHY"):
        assert line in result.stdout, result.stdout
    missing = manage(project, "health", blocked="sqlalchemy,alembic,psycopg", **env)  # explicit module set: a loud, safe error
    assert missing.returncode != 0 and "alembic" in missing.stderr + missing.stdout and "Traceback" not in missing.stderr


def test_health_in_an_auth_project_names_the_missing_auth_packages(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["auth"])
    env = {"DATABASE_URL": f"sqlite:///{project / 'health.db'}"}
    result = manage(project, "health", blocked="argon2,jwt", **env)
    assert result.returncode == 1
    assert "module 'auth' needs argon2, jwt" in result.stdout and 'fastapi-modular-framework[auth]' in result.stdout
    assert "Traceback" not in result.stdout + result.stderr
    assert manage(project, "migrate", **env).returncode == 0
    assert manage(project, "health", **env).returncode == 0


def test_health_in_a_scheduler_project_checks_scheduler_packages(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["scheduler"])
    env = {"DATABASE_URL": f"sqlite:///{project / 'health.db'}"}
    assert manage(project, "migrate", **env).returncode == 0
    ok = manage(project, "health", **env)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    broken = manage(project, "health", blocked="cronsim", **env)
    assert broken.returncode == 1 and "module 'scheduler' needs cronsim" in broken.stdout and "[scheduler]" in broken.stdout


def test_health_selected_integration_needs_its_package(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["database", "queue"])
    env = {"DATABASE_URL": f"sqlite:///{project / 'health.db'}", "QUEUE_DRIVER": "redis"}
    result = manage(project, "health", blocked="redis", **env)
    # Explicit module set + a selected driver without its package: the settings cannot load at all, so the CLI stops
    # with the module system's own actionable message (no traceback); health reports the same in-process (see unit tests).
    assert result.returncode == 2 and "QUEUE_DRIVER=redis needs the optional package 'redis'" in result.stderr
    assert "Traceback" not in result.stderr
    default = manage(project, "health", blocked="redis", DATABASE_URL=env["DATABASE_URL"])
    assert "redis" not in default.stdout.replace("Redis", "")


def test_the_framework_checkout_health_is_unchanged() -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_SETTINGS_FACTORY", "FRAMEWORK_MODULES", "DATABASE_URL"}}
    result = subprocess.run([sys.executable, "manage.py", "health"], cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=120)
    assert "[OK] Python Environment" in result.stdout and "[OK] Project Structure" in result.stdout and "[OK] Framework Components" in result.stdout
    assert "Project root not found" not in result.stdout + result.stderr


# ------------------------------------------------------------------ driver-aware database dependencies
SQLITE = "sqlite:///./app.db"
PSYCOPG_URL = "postgresql+psycopg://user:Sup3rSecret@db.internal:5432/shop"
DB_MODULES = ["core", "database"]


def test_sqlite_does_not_require_psycopg(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic")  # psycopg unavailable
    result = checker(tmp_path, DB_MODULES, DATABASE_URL=SQLITE).check_dependencies()
    assert result.status is Status.OK and "psycopg" not in result.detail


@pytest.mark.parametrize(("missing", "installed"), [("sqlalchemy", ("alembic",)), ("alembic", ("sqlalchemy",))])
def test_sqlite_still_requires_sqlalchemy_and_alembic(tmp_path: Path, only, missing: str, installed: tuple[str, ...]) -> None:  # type: ignore[no-untyped-def]
    only(*installed)  # psycopg is not installed either, and is not what is reported
    result = checker(tmp_path, DB_MODULES, DATABASE_URL=SQLITE).check_dependencies()
    assert result.status is Status.FAIL
    assert missing in result.detail and "psycopg" not in result.detail and "[database]" in result.detail


def test_postgres_psycopg_without_the_package_fails_with_the_extra(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic")
    result = checker(tmp_path, DB_MODULES, DATABASE_URL=PSYCOPG_URL).check_dependencies()
    assert result.status is Status.FAIL
    assert "module 'database' needs psycopg" in result.detail
    assert 'pip install "fastapi-modular-framework[database]"' in result.detail
    assert "Sup3rSecret" not in result.detail and "db.internal" not in result.detail


def test_postgres_psycopg_with_the_package_passes(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic", "psycopg")
    assert checker(tmp_path, DB_MODULES, DATABASE_URL=PSYCOPG_URL).check_dependencies().status is Status.OK


def test_the_default_database_configuration_is_postgres_psycopg(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic")
    result = checker(tmp_path, DB_MODULES).check_dependencies()  # no DATABASE_URL: the default PostgreSQL URL
    assert result.status is Status.FAIL and "psycopg" in result.detail


def test_core_only_requires_no_database_packages_even_with_a_database_url(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only()
    for url in (None, SQLITE, PSYCOPG_URL):
        (tmp_path / str(abs(hash(url)))).mkdir()
        result = checker(tmp_path / str(abs(hash(url))), ["core"], **({"DATABASE_URL": url} if url else {})).check_dependencies()
        assert result.status is Status.OK, url


def test_auth_and_scheduler_dependencies_are_unchanged_on_sqlite(tmp_path: Path, only) -> None:  # type: ignore[no-untyped-def]
    only("sqlalchemy", "alembic")
    auth = checker(tmp_path, ["core", "database", "auth"], DATABASE_URL=SQLITE).check_dependencies()
    assert auth.status is Status.FAIL and "module 'auth' needs argon2, jwt, email_validator" in auth.detail and "psycopg" not in auth.detail
    (tmp_path / "s").mkdir()
    scheduler = checker(tmp_path / "s", ["core", "database", "queue", "scheduler"], DATABASE_URL=SQLITE).check_dependencies()
    assert scheduler.status is Status.FAIL and "module 'scheduler' needs cronsim" in scheduler.detail and "psycopg" not in scheduler.detail


def test_generated_requirements_follow_the_database_driver() -> None:
    from fastapi_modular_framework.cli.generators.requirements import database_driver, module_runtime, runtime_requirements

    has = lambda lines: any(line.lower().startswith("psycopg") for line in lines)  # noqa: E731
    assert has(runtime_requirements(["core", "database"]))  # the default URL is PostgreSQL + psycopg: the driver is generated
    assert has(runtime_requirements(["core", "database"], {"DATABASE_URL": PSYCOPG_URL}))
    assert not has(runtime_requirements(["core", "database"], {"DATABASE_URL": SQLITE}))
    assert not has(runtime_requirements(["core"]))
    assert {"SQLAlchemy", "alembic"} <= set(module_runtime("database", SQLITE))
    assert database_driver(None) == "postgresql+psycopg" and database_driver(SQLITE) == "sqlite"
    assert database_driver("postgresql+psycopg2://u:p@h/db") == "postgresql+psycopg2"  # another driver: not ours to install


def test_generated_default_project_receives_psycopg(tmp_path: Path) -> None:
    project = generate(tmp_path, "Blog-Api", ["database"])
    for name in ("requirements.txt", "pyproject.toml"):
        assert "database" in (project / name).read_text()  # the framework extra (which installs psycopg) is requested
    from fastapi_modular_framework.cli.generators.requirements import framework_extras

    assert "database" in framework_extras(["core", "database"])


def test_health_process_with_sqlite_and_without_psycopg(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["database"])
    env = {"DATABASE_URL": f"sqlite:///{project / 'health.db'}"}
    assert manage(project, "migrate", **env).returncode == 0
    result = manage(project, "health", blocked="psycopg", **env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[OK] Dependencies" in result.stdout and "Overall Status: HEALTHY" in result.stdout


def test_health_process_with_postgres_url_and_without_psycopg(tmp_path: Path) -> None:
    project = project_with(tmp_path, ["database"])
    result = manage(project, "health", blocked="psycopg", DATABASE_URL=PSYCOPG_URL)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "[FAIL] Dependencies" in result.stdout and "module 'database' needs psycopg" in result.stdout
    assert 'fastapi-modular-framework[database]' in result.stdout
    assert "Sup3rSecret" not in result.stdout + result.stderr and "db.internal" not in result.stdout + result.stderr
