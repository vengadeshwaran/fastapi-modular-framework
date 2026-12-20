"""Tests for the database & migration CLI (isolated SQLite databases only)."""

from collections.abc import Callable, Generator
import hashlib
from pathlib import Path
import re
import shutil
import sqlite3

from alembic.util.exc import CommandError
import logging
import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.services.migrations import (
    MigrationService,
    safe_error_text,
    validate_migration_message,
)
from fastapi_modular_framework.cli.utils.errors import InvalidNameError, MigrationError
from fastapi_modular_framework.core import config as app_config

REAL_ROOT = Path(__file__).resolve().parents[1]
REAL_VERSIONS = REAL_ROOT / "src" / "fastapi_modular_framework" / "migrations" / "versions"
runner = CliRunner()


def invoke(*args: str, input: str | None = None):  # type: ignore[no-untyped-def]
    return runner.invoke(create_cli(), list(args), input=input)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digests(directory: Path) -> dict[str, str]:
    return {p.name: digest(p) for p in sorted(directory.glob("*.py"))}


# ---- fixtures ---------------------------------------------------------------------

MIGRATION_TEMPLATE = '''"""{message}"""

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


def table_migration(rev: str, down: str | None, table: str, message: str) -> str:
    return MIGRATION_TEMPLATE.format(
        message=message,
        rev=rev,
        down=repr(down),
        upgrade=f'op.create_table("{table}", sa.Column("id", sa.Integer(), primary_key=True))',
        downgrade=f'op.drop_table("{table}")',
    )


def failing_migration(rev: str, down: str, *, upgrade_fails: bool, downgrade_fails: bool) -> str:
    return MIGRATION_TEMPLATE.format(
        message="failing migration",
        rev=rev,
        down=repr(down),
        upgrade='raise RuntimeError("boom password=hunter2")' if upgrade_fails else "pass",
        downgrade='raise RuntimeError("down boom token=abc123")' if downgrade_fails else "pass",
    )


@pytest.fixture(autouse=True)
def restore_logging_state() -> Generator[None, None, None]:
    """alembic/env.py calls logging.config.fileConfig, which disables loggers."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    disabled = {n: lg.disabled for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
    for name, lg in logging.root.manager.loggerDict.items():
        if isinstance(lg, logging.Logger):
            lg.disabled = disabled.get(name, False)


class Project:
    """A throw-away project root with its own alembic setup and database."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.db = root / "test.db"
        self.versions = root / "alembic" / "versions"

    def use_database(self, url: str) -> None:
        self.monkeypatch.setenv("DATABASE_URL", url)
        app_config.get_settings.cache_clear()
        app_config.settings = app_config.get_settings()

    def add_migration(self, filename: str, source: str) -> None:
        (self.versions / filename).write_text(source)

    def tables(self) -> set[str]:
        with sqlite3.connect(self.db) as conn:
            rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        return {r[0] for r in rows}

    def db_revision(self) -> str | None:
        with sqlite3.connect(self.db) as conn:
            try:
                row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            except sqlite3.OperationalError:
                return None
        return row[0] if row else None


@pytest.fixture
def make_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Callable[..., Project], None, None]:
    def factory(versions: str | dict[str, str] = "real") -> Project:
        root = tmp_path / "proj"
        root.mkdir()
        (root / "manage.py").write_text("")
        (root / "app").mkdir()
        ini = (REAL_ROOT / "alembic.ini").read_text()
        ini = re.sub(r"^script_location = .*$", "script_location = %(here)s/alembic", ini, flags=re.M)
        ini = re.sub(r"^version_locations = .*$", "version_locations = %(here)s/alembic/versions", ini, flags=re.M)
        (root / "alembic.ini").write_text(ini)
        shutil.copytree(
            REAL_VERSIONS.parent, root / "alembic", ignore=shutil.ignore_patterns("__pycache__", "versions")
        )
        (root / "alembic" / "versions").mkdir()
        project = Project(root, monkeypatch)
        if versions == "real":
            for f in REAL_VERSIONS.glob("*.py"):
                shutil.copy(f, project.versions / f.name)
        else:
            for name, source in versions.items():  # type: ignore[union-attr]
                project.add_migration(name, source)
        monkeypatch.chdir(root)
        project.use_database(f"sqlite:///{project.db}")
        return project

    yield factory
    monkeypatch.undo()
    app_config.get_settings.cache_clear()
    app_config.settings = app_config.get_settings()


SIMPLE = {
    "0001_a.py": table_migration("0001_a", None, "table_a", "create table a"),
    "0002_b.py": table_migration("0002_b", "0001_a", "table_b", "create table b"),
}


# ---- message validation ---------------------------------------------------------------


@pytest.mark.parametrize("ok", ["create_products_table", "add column-1", "Fix 2", "a"])
def test_valid_messages(ok: str) -> None:
    assert validate_migration_message(f"  {ok}  ") == ok


@pytest.mark.parametrize(
    "bad", ["", "   ", "../evil", "a/b", "drop table; --", "x\ny", "-leading", "é", "a" * 101, "a.py"]
)
def test_invalid_messages(bad: str) -> None:
    with pytest.raises(InvalidNameError):
        validate_migration_message(bad)


# ---- make:migration ---------------------------------------------------------------------


def test_make_migration_creates_revision_and_preserves_history(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    assert invoke("migrate").exit_code == 0
    before = tree_digests(project.versions)

    result = invoke("make:migration", "create_products_table")

    assert result.exit_code == 0, result.output
    after = tree_digests(project.versions)
    new_files = set(after) - set(before)
    assert len(new_files) == 1
    new_name = new_files.pop()
    assert new_name.endswith("_create_products_table.py")
    assert f"alembic/versions/{new_name}" in result.output
    assert "Revision:" in result.output
    # previous migration files are byte-for-byte unchanged
    assert all(after[name] == digest_ for name, digest_ in before.items())
    # the new revision extends (does not fork) the existing history
    history = MigrationService(project.root).history()
    assert [h.revision for h in history][:4] == [
        "0001_create_users",
        "0002_rename_password_hash",
        "0003_hash_plaintext_passwords",
        "0004_rbac_refresh_tokens",
    ]
    assert history[-1].parents == ("0004_rbac_refresh_tokens",)
    assert sum(h.is_head for h in history) == 1


def test_make_migration_empty_works_without_database(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("make:migration", "add_flags", "--empty")
    assert result.exit_code == 0, result.output
    assert any(p.name.endswith("_add_flags.py") for p in project.versions.glob("*.py"))


@pytest.mark.parametrize("bad", ["", "   ", "../evil", "drop table;", "a" * 120])
def test_make_migration_rejects_bad_messages(make_project, bad: str) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    before = tree_digests(project.versions)
    result = invoke("make:migration", bad, "--empty")
    assert result.exit_code == 2
    assert tree_digests(project.versions) == before


def test_make_migration_revision_failure_is_reported(make_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    before = tree_digests(project.versions)

    def boom(*args: object, **kwargs: object) -> None:
        raise CommandError("cannot write password=hunter2")

    monkeypatch.setattr("fastapi_modular_framework.cli.services.migrations.command.revision", boom)
    result = invoke("make:migration", "x", "--empty")
    assert result.exit_code == 1
    assert "Could not create the migration" in result.output
    assert "hunter2" not in result.output and "Traceback" not in result.output
    assert tree_digests(project.versions) == before


def test_make_migration_autogenerate_needs_database(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("make:migration", "x")
    assert result.exit_code == 1 and "Could not connect" in result.output


# ---- migrate ----------------------------------------------------------------------------


def test_migrate_applies_real_history(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    before = tree_digests(project.versions)
    result = invoke("migrate")
    assert result.exit_code == 0, result.output
    assert "Running 4 pending migration(s)" in result.output
    assert "Current revision: 0004_rbac_refresh_tokens" in result.output
    assert project.db_revision() == "0004_rbac_refresh_tokens"
    assert {"users", "roles", "user_roles", "refresh_tokens"} <= project.tables()
    assert tree_digests(project.versions) == before


def test_migrate_with_nothing_pending(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project()
    assert invoke("migrate").exit_code == 0
    result = invoke("migrate")
    assert result.exit_code == 0 and "Nothing to migrate" in result.output


def test_migrate_database_connection_failure(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("migrate")
    assert result.exit_code == 1
    assert "Could not connect to the database" in result.output
    assert "nonexistent" not in result.output


def test_migrate_execution_failure_exits_nonzero_and_is_redacted(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(
        {**SIMPLE, "0003_bad.py": failing_migration("0003_bad", "0002_b", upgrade_fails=True, downgrade_fails=False)}
    )
    result = invoke("migrate")
    assert result.exit_code == 1
    assert "Migration failed" in result.output and "RuntimeError" in result.output
    assert "hunter2" not in result.output and "Traceback" not in result.output


def test_migrate_refuses_multiple_heads(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project({**SIMPLE, "0002_c.py": table_migration("0002_c", "0001_a", "table_c", "branch c")})
    result = invoke("migrate")
    assert result.exit_code == 1 and "Multiple migration heads" in result.output
    assert not project.db.exists() or "table_a" not in project.tables()


def test_migrate_refuses_unknown_database_revision(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    with sqlite3.connect(project.db) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute("INSERT INTO alembic_version VALUES ('ghost')")
    result = invoke("migrate")
    assert result.exit_code == 1 and "ghost" in result.output


def test_migrate_has_no_sql_option() -> None:
    assert invoke("migrate", "--sql").exit_code == 2


# ---- migrate:status ----------------------------------------------------------------------


def test_status_without_any_migrations(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project({})
    result = invoke("migrate:status")
    assert result.exit_code == 0
    assert "No migrations found" in result.output and "Applied Migrations: 0" in result.output


def test_status_pending_then_up_to_date(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project(SIMPLE)
    pending = invoke("migrate:status")
    assert pending.exit_code == 0
    assert "Database Migration Status" in pending.output
    assert "Current Revision: none" in pending.output
    assert "Latest Revision: 0002_b" in pending.output
    assert "Pending Migrations: 2" in pending.output
    assert "Status: Pending migrations available." in pending.output

    invoke("migrate")
    done = invoke("migrate:status")
    assert "Current Revision: 0002_b" in done.output
    assert "Applied Migrations: 2" in done.output and "Pending Migrations: 0" in done.output
    assert "Status: Database is up to date." in done.output


def test_status_partially_applied(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    service = MigrationService(project.root)
    service.upgrade("0001_a")
    result = invoke("migrate:status")
    assert "Applied Migrations: 1" in result.output and "Pending Migrations: 1" in result.output
    assert "→ 0002_b" in result.output and "✔ 0001_a" in result.output


def test_status_reports_multiple_heads(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project({**SIMPLE, "0002_c.py": table_migration("0002_c", "0001_a", "table_c", "branch c")})
    result = invoke("migrate:status")
    assert result.exit_code == 0
    assert "Branches: 2 heads" in result.output and "Branched migration history" in result.output


def test_status_database_unavailable(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("migrate:status")
    assert result.exit_code == 1 and "Could not connect" in result.output


def test_status_does_not_modify_database(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project()
    invoke("migrate")
    before = project.db.read_bytes()
    assert invoke("migrate:status").exit_code == 0
    assert project.db.read_bytes() == before


# ---- migrate:history ----------------------------------------------------------------------


def test_history_lists_order_parent_and_message(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project()
    result = invoke("migrate:history")
    assert result.exit_code == 0
    lines = [l for l in result.output.splitlines() if "<-" in l]
    assert len(lines) == 4
    assert lines[0].lstrip().startswith("1. 0001_create_users  <- -")
    assert "<- 0003_hash_plaintext_passwords" in lines[3] and "[head]" in lines[3]
    assert "add rbac roles" in lines[3]


def test_history_marks_branches_and_needs_no_database(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project({**SIMPLE, "0002_c.py": table_migration("0002_c", "0001_a", "table_c", "branch c")})
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("migrate:history")
    assert result.exit_code == 0 and "Multiple heads" in result.output


def test_history_empty(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project({})
    assert "No migrations found" in invoke("migrate:history").output


# ---- rollback -----------------------------------------------------------------------------


def migrated(make_project, versions=SIMPLE) -> Project:  # type: ignore[no-untyped-def]
    project = make_project(versions)
    assert invoke("migrate").exit_code == 0
    return project


def test_rollback_requires_confirmation_and_declining_changes_nothing(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("rollback", input="n\n")
    assert result.exit_code == 1 and "Aborted" in result.output
    assert "Rolling back 1 migration(s) to: 0001_a" in result.output
    assert project.db_revision() == "0002_b"


def test_rollback_without_terminal_input_is_aborted(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("rollback")
    assert result.exit_code == 1 and project.db_revision() == "0002_b"


def test_rollback_confirmed_interactively_steps_back_exactly_one(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("rollback", input="y\n")
    assert result.exit_code == 0, result.output
    assert project.db_revision() == "0001_a"
    assert "table_b" not in project.tables() and "table_a" in project.tables()


def test_rollback_yes_skips_prompt(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("rollback", "--yes")
    assert result.exit_code == 0 and "Proceed" not in result.output
    assert "Current revision: 0001_a" in result.output
    assert project.db_revision() == "0001_a"


def test_rollback_steps_option(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    assert invoke("rollback", "--steps", "2", "-y").exit_code == 0
    assert project.db_revision() is None
    assert invoke("rollback", "--steps", "0", "-y").exit_code == 2


def test_rollback_with_nothing_to_roll_back(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project(SIMPLE)
    result = invoke("rollback", "--yes")
    assert result.exit_code == 1 and "Nothing to roll back" in result.output


def test_rollback_failure_is_reported_and_exit_nonzero(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(
        make_project,
        {**SIMPLE, "0003_bad.py": failing_migration("0003_bad", "0002_b", upgrade_fails=False, downgrade_fails=True)},
    )
    assert project.db_revision() == "0003_bad"
    result = invoke("rollback", "--yes")
    assert result.exit_code == 1
    assert "Rollback failed" in result.output and "abc123" not in result.output
    assert project.db_revision() == "0003_bad"


def test_real_irreversible_migration_0003_blocks_rollback(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, "real")
    assert invoke("rollback", "--yes").exit_code == 0  # 0004 -> 0003 is reversible
    result = invoke("rollback", "--yes")  # 0003 downgrade is irreversible by design
    assert result.exit_code == 1 and "Irreversible" in result.output
    assert project.db_revision() == "0003_hash_plaintext_passwords"


# ---- migrate:reset ------------------------------------------------------------------------


def test_reset_warns_and_requires_confirmation(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("migrate:reset")  # no --yes, no terminal
    assert result.exit_code == 1 and "Aborted" in result.output
    assert "DANGER" in result.output and "ALL DATA" in result.output
    assert "NOT the same as 'rollback'" in result.output and "NOT a database drop" in result.output
    assert project.db_revision() == "0002_b"


@pytest.mark.parametrize("answers", ["n\n", "y\n\n", "y\nnope\n", "y\nRESET\n"])
def test_reset_interactive_needs_yes_then_typed_word(make_project, answers: str) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("migrate:reset", input=answers)
    assert result.exit_code == 1
    assert project.db_revision() == "0002_b" and {"table_a", "table_b"} <= project.tables()


def test_reset_interactive_success_with_typed_word(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    result = invoke("migrate:reset", input="y\nreset\n")
    assert result.exit_code == 0, result.output
    assert project.db_revision() is None
    assert not {"table_a", "table_b"} & project.tables()


def test_reset_yes_downgrades_to_base_but_keeps_migration_files(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    before = tree_digests(project.versions)
    result = invoke("migrate:reset", "--yes")
    assert result.exit_code == 0 and "All migrations rolled back" in result.output
    assert project.db_revision() is None
    assert tree_digests(project.versions) == before  # no files deleted or edited
    assert project.db.exists()  # the database itself is not dropped


def test_reset_with_nothing_applied_does_nothing(make_project) -> None:  # type: ignore[no-untyped-def]
    make_project(SIMPLE)
    result = invoke("migrate:reset", "--yes")
    assert result.exit_code == 0 and "Nothing to reset" in result.output


def test_reset_stops_at_irreversible_migration_and_reports_failure(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, "real")
    before = tree_digests(project.versions)
    result = invoke("migrate:reset", "--yes")
    assert result.exit_code == 1 and "Irreversible" in result.output
    assert tree_digests(project.versions) == before


def test_reset_is_disabled_in_production(make_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("JWT_SECRET_KEY", "9f8e7d6c5b4a3928172635445362718099aabbccddeeff")
    app_config.get_settings.cache_clear()
    result = invoke("migrate:reset", "--yes")
    assert result.exit_code == 1 and "disabled" in result.output
    assert project.db_revision() == "0002_b"


# ---- db:check ------------------------------------------------------------------------------


def test_db_check_success(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    result = invoke("db:check")
    assert result.exit_code == 0
    assert result.output.splitlines() == [
        "Database Connection",
        "Status: Connected",
        "Database: SQLite",
        "Connection: Successful",
    ]
    assert str(project.db) not in result.output


def test_db_check_failure_exit_code(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database("sqlite:////nonexistent/dir/x.db")
    result = invoke("db:check")
    assert result.exit_code == 1
    assert "Status: Failed" in result.output and "Connection: Unsuccessful" in result.output


def test_db_check_never_prints_credentials_or_url(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database("postgresql+psycopg://appuser:SuperSecret99@127.0.0.1:1/appdb")
    result = invoke("db:check")
    assert result.exit_code == 1
    for leaked in ("SuperSecret99", "appuser", "appdb", "127.0.0.1", "postgresql+psycopg://"):
        assert leaked not in result.output
    assert "Database: PostgreSQL" in result.output


def test_db_check_disposes_its_engine(make_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    make_project(SIMPLE)
    disposed: list[bool] = []
    from sqlalchemy.engine import Engine

    original = Engine.dispose
    monkeypatch.setattr(Engine, "dispose", lambda self, *a, **k: (disposed.append(True), original(self, *a, **k))[1])
    assert invoke("db:check").exit_code == 0
    assert disposed


# ---- service helpers ----------------------------------------------------------------------------


def test_missing_alembic_ini_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(MigrationError, match="alembic.ini"):
        MigrationService(tmp_path)


def test_safe_error_text_redacts_and_hides_sql_details() -> None:
    from sqlalchemy.exc import OperationalError

    assert "hunter2" not in safe_error_text(RuntimeError("fail password=hunter2\nsecond line"))
    exc = OperationalError("SELECT secret", {}, Exception("host=10.0.0.1 password=pw"))
    assert safe_error_text(exc) == "OperationalError (Exception)"


def test_commands_registered_and_listed() -> None:
    output = invoke("list").output
    for name in ("make:migration", "migrate", "migrate:status", "migrate:history", "rollback", "migrate:reset", "db:check"):
        assert name in output


def test_real_migration_files_unchanged_by_test_run() -> None:
    expected = {
        "0001_create_users_table.py",
        "0002_rename_password_to_password_hash.py",
        "0003_hash_existing_plaintext_passwords.py",
        "0004_add_rbac_and_refresh_tokens.py",
    }
    assert {p.name for p in REAL_VERSIONS.glob("*.py")} == expected


# ---- missing database driver -------------------------------------------------------------

PG_URL = "postgresql+psycopg://appuser:SuperSecret99@127.0.0.1:1/appdb"
LEAKS = ("SuperSecret99", "appuser", "appdb", "127.0.0.1", "postgresql+psycopg://", "No module named")


@pytest.fixture
def no_psycopg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``import psycopg`` fail exactly like an uninstalled driver."""
    monkeypatch.setitem(__import__("sys").modules, "psycopg", None)


def test_db_check_with_missing_driver(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database(PG_URL)
    result = invoke("db:check")
    assert result.exit_code == 1
    assert result.output.splitlines()[:4] == [
        "Database Connection",
        "Status: Failed",
        "Database: PostgreSQL",
        "Connection: Unsuccessful",
    ]
    assert "driver" in result.output and "not installed" in result.output
    assert "Traceback" not in result.output
    for leaked in LEAKS:
        assert leaked not in result.output


def test_migrate_status_with_missing_driver(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database(PG_URL)
    result = invoke("migrate:status")
    assert result.exit_code == 1
    assert "driver" in result.output and "Traceback" not in result.output
    for leaked in LEAKS:
        assert leaked not in result.output


@pytest.mark.parametrize("command", [["migrate"], ["rollback", "--yes"], ["migrate:reset", "--yes"]])
def test_other_database_commands_with_missing_driver(make_project, no_psycopg, command: list[str]) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database(PG_URL)
    result = invoke(*command)
    assert result.exit_code == 1 and "driver" in result.output
    for leaked in LEAKS:
        assert leaked not in result.output


def test_make_migration_autogenerate_with_missing_driver(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database(PG_URL)
    before = tree_digests(project.versions)
    result = invoke("make:migration", "x")
    assert result.exit_code == 1, result.output
    assert "driver" in result.output and "Traceback" not in result.output
    for leaked in LEAKS:
        assert leaked not in result.output
    assert tree_digests(project.versions) == before


def test_make_migration_empty_needs_no_driver(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    project.use_database(PG_URL)
    assert invoke("make:migration", "x", "--empty").exit_code == 0


def test_missing_driver_keeps_original_exception_as_internal_cause(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.cli.services.database import check_connection
    from fastapi_modular_framework.cli.utils.errors import DatabaseConnectionError

    make_project(SIMPLE).use_database(PG_URL)
    with pytest.raises(DatabaseConnectionError) as info:
        check_connection()
    assert isinstance(info.value.__cause__, ImportError)
    assert "SuperSecret99" not in str(info.value) and "psycopg" not in str(info.value)


def test_unrelated_import_error_is_not_reported_as_driver_problem(make_project) -> None:  # type: ignore[no-untyped-def]
    broken = MIGRATION_TEMPLATE.format(
        message="imports a missing module",
        rev="0003_imp",
        down=repr("0002_b"),
        upgrade="import module_that_does_not_exist  # noqa",
        downgrade="pass",
    )
    make_project({**SIMPLE, "0003_imp.py": broken})
    result = invoke("migrate")
    assert result.exit_code == 1
    assert "driver" not in result.output and "Migration failed" in result.output
    assert "ModuleNotFoundError" in result.output


def test_non_import_errors_are_still_not_swallowed_as_driver_errors() -> None:
    from fastapi_modular_framework.cli.services.database import is_missing_driver_error

    assert is_missing_driver_error(ModuleNotFoundError("x", name="psycopg"))
    assert is_missing_driver_error(ImportError("x", name="psycopg.pq"))
    assert not is_missing_driver_error(ModuleNotFoundError("x", name="my_app.thing"))
    assert not is_missing_driver_error(RuntimeError("psycopg"))


# ---- rollback depth validation -----------------------------------------------------------------

THREE = {
    **SIMPLE,
    "0003_c.py": table_migration("0003_c", "0002_b", "table_c", "create table c"),
}


def test_rollback_more_steps_than_history_fails_safely(make_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    calls: list[str] = []
    monkeypatch.setattr(
        "fastapi_modular_framework.cli.services.migrations.command.downgrade", lambda *a, **k: calls.append("called")
    )
    result = invoke("rollback", "--steps", "10", "--yes")
    assert result.exit_code == 1
    assert "Cannot roll back 10 migration(s): only 3 can be rolled back" in result.output
    assert "--steps" in result.output
    assert "to: base" not in result.output and "Rolling back" not in result.output
    assert calls == []  # downgrade was never attempted
    assert project.db_revision() == "0003_c"


def test_rollback_exactly_the_whole_history_is_valid(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    result = invoke("rollback", "--steps", "3", "--yes")
    assert result.exit_code == 0 and "to: base" in result.output
    assert project.db_revision() is None


def test_rollback_one_step_still_valid(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    result = invoke("rollback", "--yes")
    assert result.exit_code == 0 and "to: 0002_b" in result.output
    assert project.db_revision() == "0002_b"


def test_rollback_multiple_steps_valid(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    result = invoke("rollback", "--steps", "2", "--yes")
    assert result.exit_code == 0 and "Rolling back 2 migration(s) to: 0001_a" in result.output
    assert project.db_revision() == "0001_a"
    assert {"table_a"} == {t for t in project.tables() if t.startswith("table_")}


def test_rollback_target_service_values_and_limits(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    service = MigrationService(project.root)
    assert service.rollback_target(1) == ("-1", "0002_b")
    assert service.rollback_target(3) == ("-3", "base")
    with pytest.raises(MigrationError, match="only 3"):
        service.rollback_target(4)


def test_rollback_too_many_steps_from_partially_rolled_back_state(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, THREE)
    assert invoke("rollback", "--steps", "2", "-y").exit_code == 0
    result = invoke("rollback", "--steps", "2", "-y")
    assert result.exit_code == 1 and "only 1 can be rolled back" in result.output
    assert project.db_revision() == "0001_a"


def test_rollback_across_merge_point_is_refused(make_project) -> None:  # type: ignore[no-untyped-def]
    merge = MIGRATION_TEMPLATE.format(
        message="merge heads",
        rev="0003_merge",
        down=repr(("0002_b", "0002_c")),
        upgrade="pass",
        downgrade="pass",
    )
    project = make_project(
        {**SIMPLE, "0002_c.py": table_migration("0002_c", "0001_a", "table_c", "branch c"), "0003_merge.py": merge}
    )
    assert invoke("migrate").exit_code == 0
    assert project.db_revision() == "0003_merge"
    result = invoke("rollback", "--yes")
    assert result.exit_code == 1 and "merge point" in result.output
    assert project.db_revision() == "0003_merge"


def test_rollback_multiple_heads_in_database_is_refused(make_project) -> None:  # type: ignore[no-untyped-def]
    project = make_project(SIMPLE)
    with sqlite3.connect(project.db) as conn:
        conn.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute("INSERT INTO alembic_version VALUES ('0001_a'), ('0002_b')")
    result = invoke("rollback", "--yes")
    assert result.exit_code == 1 and "multiple heads" in result.output


def test_irreversible_migration_still_blocks_multi_step_rollback(make_project) -> None:  # type: ignore[no-untyped-def]
    project = migrated(make_project, "real")
    result = invoke("rollback", "--steps", "2", "--yes")  # 0004 -> 0003 -> 0002 passes 0003
    assert result.exit_code == 1
    # Phase 3.4 (AD-5/OD-7): the irreversible revision is detected BEFORE any DDL, so the run no longer starts and fails part-way
    # ("Rollback failed" is gone); it is refused up front and the database stays at 0004.
    assert "Irreversible" in result.output and "nothing was changed" in result.output
    assert project.db_revision() == "0004_rbac_refresh_tokens"


# ---- ImportError classification in connection helpers ---------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        ModuleNotFoundError("No module named 'some_other_lib' password=hunter2", name="some_other_lib"),
        ImportError("cannot import name 'x' from 'app.thing' (SuperSecret99)", name="app.thing"),
        ImportError("plain import failure"),
    ],
)
def test_unrelated_import_errors_are_not_reported_as_missing_driver(make_project, monkeypatch: pytest.MonkeyPatch, error: ImportError) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.cli.services.database import check_connection
    from fastapi_modular_framework.cli.utils.errors import DatabaseConnectionError

    make_project(SIMPLE).use_database(PG_URL)

    def boom(*args: object, **kwargs: object) -> None:
        raise error

    monkeypatch.setattr("fastapi_modular_framework.cli.services.database.create_db_engine", boom)

    with pytest.raises(DatabaseConnectionError) as info:
        check_connection()
    message = str(info.value)
    assert "driver" not in message and "not installed" not in message
    assert type(error).__name__ in message and "unexpected import failure" in message
    for leaked in (*LEAKS, "hunter2", "some_other_lib", "app.thing"):
        assert leaked not in message
    assert info.value.__cause__ is error  # original preserved internally

    # same classification when reading the current revision
    with pytest.raises(DatabaseConnectionError) as status_info:
        MigrationService(Path.cwd()).current_revisions()
    assert "driver" not in str(status_info.value)
    assert status_info.value.__cause__ is error


def test_db_check_and_status_cli_for_unrelated_import_error(make_project, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    make_project(SIMPLE).use_database(PG_URL)
    monkeypatch.setattr(
        "fastapi_modular_framework.cli.services.database.create_db_engine",
        lambda *a, **k: (_ for _ in ()).throw(ModuleNotFoundError("No module named 'zzz'", name="zzz")),
    )
    for args in (["db:check"], ["migrate:status"], ["migrate"]):
        result = invoke(*args)
        assert result.exit_code == 1, args
        assert "unexpected import failure" in result.output
        assert "driver" not in result.output.replace("Database Connection", "")
        assert "zzz" not in result.output and "Traceback" not in result.output
        for leaked in LEAKS:
            assert leaked not in result.output
    assert "Database: PostgreSQL" in invoke("db:check").output


def test_missing_psycopg_is_still_classified_as_missing_driver(make_project, no_psycopg) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.cli.services.database import check_connection
    from fastapi_modular_framework.cli.utils.errors import DatabaseConnectionError

    make_project(SIMPLE).use_database(PG_URL)
    with pytest.raises(DatabaseConnectionError) as info:
        check_connection()
    assert "driver" in str(info.value) and "not installed" in str(info.value)
    assert isinstance(info.value.__cause__, ImportError)
    with pytest.raises(DatabaseConnectionError, match="driver"):
        MigrationService(Path.cwd()).current_revisions()
    for leaked in LEAKS:
        assert leaked not in str(info.value)
