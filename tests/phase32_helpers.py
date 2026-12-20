"""Shared helpers for the Phase 3.2 tests (SQLite only; no PostgreSQL, PgBouncer or Docker)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

from fastapi_modular_framework.core import config as app_config

SHIM_HEADER = "# fastapi-modular: managed project migrations environment (schema 1)"
SHIM_ENV = f"""{SHIM_HEADER}
from alembic import context

from fastapi_modular_framework.migrations.runtime import run_from_context

run_from_context(context)
"""
SECRET = "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"

REVISION = '''"""{message}"""

from alembic import op
import sqlalchemy as sa

revision = "{rev}"
down_revision = {down}
branch_labels = None
depends_on = None


def upgrade() -> None:
    {upgrade}


def downgrade() -> None:
    {downgrade}
'''


def use_database(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_SECRET_KEY", SECRET)
    app_config.get_settings.cache_clear()


def write_project(
    root: Path,
    *,
    package: str = "blogapp",
    directory: str = "migrations",
    version_table: str = "alembic_version_blogapp",
    models_module: str | None = None,
    enabled: bool | str = True,
    marker: dict | str | None = "default",
    env_source: str | None = SHIM_ENV,
    versions: bool = True,
    configuration: bool = True,
    extra_toml: str = "",
) -> Path:
    """Write a throw-away project: pyproject configuration, marker, shim environment and a (package) directory."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "manage.py").write_text("")
    pkg = root / package
    (pkg / "models").mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "models" / "__init__.py").write_text('"""Project models (none yet)."""\n')
    models_module = models_module or f"{package}.models"
    toml = f'[project]\nname = "x"\n\n[tool.fastapi-modular]\npackage = "{package}"\n'
    if configuration:
        value = "true" if enabled is True else "false" if enabled is False else enabled
        toml += (
            "\n[tool.fastapi-modular.migrations]\n"
            f"enabled = {value}\n"
            f'directory = "{directory}"\n'
            f'version_table = "{version_table}"\n'
            f'models_module = "{models_module}"\n'
        )
    toml += extra_toml
    (root / "pyproject.toml").write_text(toml)
    target = root / directory
    if directory and not directory.startswith(("/", "..")):
        target.mkdir(parents=True, exist_ok=True)
        if marker == "default":
            (target / ".fastapi-modular-migrations").write_text(json.dumps({"schema": 1, "package": package}))
        elif isinstance(marker, dict):
            (target / ".fastapi-modular-migrations").write_text(json.dumps(marker))
        elif isinstance(marker, str):
            (target / ".fastapi-modular-migrations").write_text(marker)
        if env_source is not None:
            (target / "env.py").write_text(env_source)
        if versions:
            (target / "versions").mkdir(exist_ok=True)
        (target / "script.py.mako").write_text((script_mako()))
    return root


def script_mako() -> str:
    from importlib import resources

    return (Path(str(resources.files("fastapi_modular_framework"))) / "migrations" / "script.py.mako").read_text()


def revision_source(rev: str, down: str | None, upgrade: str, downgrade: str, message: str = "x") -> str:
    return REVISION.format(message=message, rev=rev, down=repr(down), upgrade=upgrade, downgrade=downgrade)


def run_python(code: str, *args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a fresh interpreter (global SQLAlchemy state stays isolated)."""
    full_env = {k: v for k, v in os.environ.items() if k not in {"DATABASE_URL"}}
    full_env.update({"ENVIRONMENT": "development", "JWT_SECRET_KEY": SECRET, "PYTHONDONTWRITEBYTECODE": "1"})
    full_env.update(env or {})
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), *args], cwd=cwd, env=full_env, capture_output=True, text=True, timeout=120
    )
