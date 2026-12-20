"""Shared helpers for framework tests (isolated, no .env or external services)."""

from pathlib import Path
import re
import shutil

from pydantic import SecretStr

from fastapi_modular_framework.core.config import Settings


def make_settings(**overrides: object) -> Settings:
    """Build Settings from explicit values only (ignores .env files)."""
    values: dict[str, object] = {
        "ENVIRONMENT": "testing",
        "DEBUG": False,
        "JWT_SECRET_KEY": SecretStr("t" * 40 + "-unit-test-secret"),
        "LOG_FORMAT": "console",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


PACKAGE_NAME = "fastapi_modular_framework"


def package_dir() -> "Path":
    """The framework package being tested (``src/fastapi_modular_framework`` in a checkout)."""
    return Path(__file__).resolve().parents[1] / "src" / PACKAGE_NAME


def add_alembic(project: "Path") -> "Path":
    """Give a throw-away project the classic layout: ``alembic.ini`` + ``alembic/`` (env, template and the main
    versions) and the module migrations inside its private copy of the framework package."""
    root = Path(__file__).resolve().parents[1]
    migrations = package_dir() / "migrations"
    shutil.copytree(migrations, project / "alembic", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    ini = (root / "alembic.ini").read_text()
    package = f"%(here)s/{PACKAGE_NAME}"
    ini = re.sub(r"^script_location = .*$", "script_location = %(here)s/alembic", ini, flags=re.M)
    ini = re.sub(
        r"^version_locations = .*$",
        f"version_locations = %(here)s/alembic/versions:{package}/queue/migrations:{package}/scheduler/migrations:"
        f"{package}/notifications/migrations",
        ini,
        flags=re.M,
    )
    (project / "alembic.ini").write_text(ini)
    return project


def make_app_project(project: "Path", *ignore: str, alembic: bool = True) -> "Path":
    """A throw-away project root: ``manage.py``, an empty ``app/`` directory (the layout the ``make:*`` generators
    write to) and a private copy of the framework package, which wins over the installed one because the script
    directory comes first on ``sys.path``. ``alembic`` adds the classic ``alembic.ini`` + ``alembic/`` setup."""
    ignore_names = shutil.ignore_patterns("__pycache__", "*.pyc", *ignore)
    shutil.copytree(package_dir(), project / PACKAGE_NAME, ignore=ignore_names)
    shutil.copy(Path(__file__).resolve().parents[1] / "manage.py", project / "manage.py")
    (project / "app").mkdir(exist_ok=True)
    return add_alembic(project) if alembic else project
