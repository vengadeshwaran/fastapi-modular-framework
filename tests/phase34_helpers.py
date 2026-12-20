"""Helpers for the Phase 3.4 tests (SQLite only; no PostgreSQL, PgBouncer or Docker)."""

from __future__ import annotations

import logging
from pathlib import Path
import sqlite3

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.core import config as app_config

from tests.phase32_helpers import revision_source, use_database, write_project  # noqa: F401
from tests.phase33_helpers import sqlite_rows, sqlite_tables  # noqa: F401
from tests.test_phase33_preflight import Recorder, create_table_revision, framework_with_0008, project_with  # noqa: F401

FRAMEWORK_HEAD = "0007_create_notifications_table"
PROD_SECRET = "9f8e7d6c5b4a3928172635445362718099aabbccddeeff"
SENTINEL = "SENTINELpw9"


@pytest.fixture(autouse=True)
def isolate():
    """``fileConfig`` disables loggers and settings are cached: restore both after every test."""
    saved = {n: (lg.disabled, lg.level) for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    yield
    app_config.get_settings.cache_clear()
    for n, (disabled, level) in saved.items():
        lg = logging.getLogger(n)
        lg.disabled, lg.level = disabled, level


def set_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("JWT_SECRET_KEY", PROD_SECRET)
    app_config.get_settings.cache_clear()


def invoke(root: Path, monkeypatch: pytest.MonkeyPatch, *args: str, input: str | None = None):  # type: ignore[no-untyped-def]
    monkeypatch.chdir(root)
    return CliRunner().invoke(create_cli(), list(args), input=input)


def requires(source: str, revision: str) -> str:
    """A project revision carrying the static ``framework_requires`` annotation."""
    return source.replace("depends_on = None", f'depends_on = None\nframework_requires = "{revision}"')


def applied_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revisions: dict[str, str] | None = None, *, apply: bool = True) -> tuple[Path, str]:
    """A hand-written project (two table revisions by default) on a fresh SQLite database, upgraded with ``migrate``."""
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    revisions = revisions or {
        "0001_posts.py": create_table_revision("p0001", None, "posts"),
        "0002_notes.py": create_table_revision("p0002", "p0001", "notes"),
    }
    root = project_with(tmp_path, revisions)
    if apply:
        migrations.run_migrate(root, "all")
    return root, url


def database_bytes(url: str) -> bytes:
    return Path(url.removeprefix("sqlite:///")).read_bytes()


def project_row(url: str) -> list[str]:
    return sqlite_rows(url, "alembic_version_blogapp")


def framework_row(url: str) -> list[str]:
    return sqlite_rows(url, "alembic_version")


def integrity_ok(url: str) -> bool:
    with sqlite3.connect(url.removeprefix("sqlite:///")) as conn:
        return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
