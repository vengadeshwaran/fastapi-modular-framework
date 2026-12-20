"""STEP 9 Phase 3.2 - backward compatibility of the bundled environment and the seven revision files."""

import hashlib
from pathlib import Path

import pytest
import sqlalchemy as sa

from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.core import config as app_config

from tests.phase32_helpers import use_database

ROOT = Path(__file__).resolve().parent.parent
BEFORE = ROOT / "docs" / "phase-3-2" / "revision_hashes_before.txt"


def _revision_files() -> dict[str, Path]:
    base = ROOT / "src" / "fastapi_modular_framework"
    found = {}
    for path in base.glob("**/migrations/**/*.py"):
        if path.name[:4].isdigit() and path.name[4] == "_":
            found[path.name] = path
    return found


def test_revision_files_are_byte_identical_to_the_recorded_baseline() -> None:
    recorded = {}
    for line in BEFORE.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 64:
            recorded[Path(parts[1]).name] = parts[0]
    files = _revision_files()
    assert len(files) == 7 and len(recorded) == 7
    for name, digest in recorded.items():
        assert hashlib.sha256(files[name].read_bytes()).hexdigest() == digest, name


def _schema(url: str) -> list[tuple]:
    engine = sa.create_engine(url)
    try:
        with engine.connect() as c:
            rows = c.execute(sa.text("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")).fetchall()
            return [tuple(r) for r in rows]
    finally:
        engine.dispose()


def test_bundled_env_builds_the_same_schema_as_the_original_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """V1/V2: the refactored env.py yields exactly the schema the original (pre-3.2) env.py logic produced."""
    import logging

    from alembic import command
    from alembic.runtime.environment import EnvironmentContext
    from alembic.script import ScriptDirectory

    from fastapi_modular_framework.cli.services.migrations import bundled_config
    from fastapi_modular_framework.database.base import Base
    import fastapi_modular_framework.models  # noqa: F401
    import fastapi_modular_framework.notifications.models  # noqa: F401
    import fastapi_modular_framework.queue.models  # noqa: F401
    import fastapi_modular_framework.scheduler.models  # noqa: F401

    saved = {n: (lg.disabled, lg.level) for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    try:
        new_url = f"sqlite:///{tmp_path / 'new.sqlite'}"
        use_database(monkeypatch, new_url)
        MigrationService.for_project(tmp_path).upgrade("head")

        old_url = f"sqlite:///{tmp_path / 'old.sqlite'}"
        config = bundled_config()
        script = ScriptDirectory.from_config(config)

        def run(rev, context):  # the ORIGINAL env.py behaviour, inlined
            return script._upgrade_revs("head", rev)

        engine = sa.create_engine(old_url, poolclass=sa.pool.NullPool)
        with EnvironmentContext(config, script, fn=run, as_sql=False, destination_rev="head") as env:
            with engine.connect() as connection:
                env.configure(connection=connection, target_metadata=Base.metadata)
                with env.begin_transaction():
                    env.run_migrations()
        engine.dispose()
    finally:
        app_config.get_settings.cache_clear()
        for n, (disabled, level) in saved.items():
            lg = logging.getLogger(n)
            lg.disabled, lg.level = disabled, level
    assert _schema(new_url) == _schema(old_url)
    assert any(r[1] == "alembic_version" for r in _schema(new_url)) and len(_schema(new_url)) > 10


def test_framework_upgrade_creates_only_the_framework_version_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    MigrationService.for_project(tmp_path).upgrade("head")
    names = {r[1] for r in _schema(url) if r[0] == "table"}
    assert "alembic_version" in names and not any(n.startswith("alembic_version_") for n in names)
