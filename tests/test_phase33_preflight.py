"""STEP 9 Phase 3.3 - framework collision pre-flight and the --scope lifecycle (in-process, fresh SQLite databases)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import sqlite3

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from fastapi_modular_framework.cli.services import migration_preflight as pf
from fastapi_modular_framework.cli.services import migration_scopes as scopes
from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.cli.utils.errors import MigrationError
from fastapi_modular_framework.core import config as app_config
from fastapi_modular_framework.database import ownership

from tests.phase32_helpers import revision_source, use_database, write_project
from tests.phase33_helpers import sqlite_rows, sqlite_tables

FRAMEWORK_HEAD = "0007_create_notifications_table"


@pytest.fixture(autouse=True)
def _isolate():
    saved = {n: (lg.disabled, lg.level) for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    yield
    app_config.get_settings.cache_clear()
    for n, (disabled, level) in saved.items():
        lg = logging.getLogger(n)
        lg.disabled, lg.level = disabled, level


class Recorder:
    """Records every statement executed on any engine while active."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def _hook(self, conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ANN001
        self.statements.append(statement)

    def __enter__(self) -> "Recorder":
        event.listen(Engine, "before_cursor_execute", self._hook)
        return self

    def __exit__(self, *exc: object) -> None:
        event.remove(Engine, "before_cursor_execute", self._hook)

    @property
    def writes(self) -> list[str]:
        return [s for s in self.statements if not s.lstrip().upper().startswith(("SELECT", "PRAGMA"))]


def framework_with_0008(tmp_path: Path, table: str = "orders", body: str | None = None) -> MigrationService:
    """The framework scope plus a test-only revision 0008 (an extra version directory; the package is untouched)."""
    extra = tmp_path / "fw_extra"
    extra.mkdir(exist_ok=True)
    upgrade = body or f'op.create_table("{table}", sa.Column("id", sa.Integer(), primary_key=True))'
    (extra / "0008_create_orders.py").write_text(revision_source("0008_create_orders", FRAMEWORK_HEAD, upgrade, f'op.drop_table("{table}")', "orders"))
    config = scopes.framework_scope().alembic_config(tmp_path)
    config.set_main_option("version_locations", config.get_main_option("version_locations") + os.pathsep + str(extra))
    return MigrationService(tmp_path, config, scopes.framework_scope())


def project_with(tmp_path: Path, revisions: dict[str, str]) -> Path:
    root = write_project(tmp_path / "proj")
    for name, source in revisions.items():
        (root / "migrations" / "versions" / name).write_text(source)
    return root


def create_table_revision(rev: str, down: str | None, table: str) -> str:
    return revision_source(rev, down, f'op.create_table("{table}", sa.Column("id", sa.Integer(), primary_key=True))', f'op.drop_table("{table}")', table)


def at_framework_head(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    MigrationService.for_scope(tmp_path, "framework").upgrade("head")
    return url


# ---- AST scan -------------------------------------------------------------------------------------------------------


def test_created_tables_scans_create_and_rename_but_not_comments_or_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "r.py"
    path.write_text(
        revision_source(
            "r1", None,
            'op.create_table("a", sa.Column("id", sa.Integer()))\n    op.rename_table("old", "b")  # op.create_table("commented")\n    x = "op.create_table(\'inString\')"',
            'op.drop_table("a")\n    op.create_table("only_in_downgrade", sa.Column("id", sa.Integer()))',
        )
    )
    names, unresolved = pf.created_tables(path)
    assert names == {"a", "b"} and unresolved == []


def test_dynamic_names_are_reported_not_silently_passed(tmp_path: Path) -> None:
    path = tmp_path / "r.py"
    path.write_text(revision_source("r1", None, 'name = "x"\n    op.create_table(name, sa.Column("id", sa.Integer()))', "pass"))
    names, unresolved = pf.created_tables(path)
    assert names == set() and len(unresolved) == 1


def test_cf19_the_registry_equals_what_the_installed_chain_creates() -> None:
    chain = pf.chain_created_tables(MigrationService.for_scope(Path("."), "framework"))
    assert chain == {t: r for t, r in ownership.RESERVED_FRAMEWORK_TABLES.items()}


# ---- CF-1: framework upgrade ---------------------------------------------------------------------------------------------


def test_cf1_framework_tables_without_history_are_refused_before_any_ddl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    with sqlite3.connect(tmp_path / "db.sqlite") as conn:
        conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
    before = (tmp_path / "db.sqlite").read_bytes()
    with Recorder() as rec, pytest.raises(MigrationError) as caught:
        migrations.run_migrate(tmp_path, "all")
    assert "users" in str(caught.value) and "0001_create_users" in str(caught.value) and str(tmp_path) not in str(caught.value)
    assert rec.writes == [] and (tmp_path / "db.sqlite").read_bytes() == before


def test_cf2_a_foreign_table_named_like_a_pending_framework_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = at_framework_head(tmp_path, monkeypatch)
    with sqlite3.connect(tmp_path / "db.sqlite") as conn:
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY)")
    framework = framework_with_0008(tmp_path)
    with Recorder() as rec, pytest.raises(MigrationError, match="orders") as caught:
        migrations.run_migrate(tmp_path, "framework", framework=framework)
    assert "0008_create_orders" in str(caught.value) and rec.writes == []
    assert sqlite_rows(url, "alembic_version") == [FRAMEWORK_HEAD]


def test_cf3_a_project_owned_table_named_like_a_pending_framework_table(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = at_framework_head(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    MigrationService.for_scope(root, "project").upgrade("head")
    with Recorder() as rec, pytest.raises(MigrationError, match="orders"):
        migrations.run_migrate(root, "framework", framework=framework_with_0008(tmp_path))
    assert rec.writes == [] and sqlite_rows(url, "alembic_version") == [FRAMEWORK_HEAD]


def test_cf4_a_non_colliding_pending_revision_applies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = at_framework_head(tmp_path, monkeypatch)
    migrations.run_migrate(tmp_path, "framework", framework=framework_with_0008(tmp_path))
    assert "orders" in sqlite_tables(url) and sqlite_rows(url, "alembic_version") == ["0008_create_orders"]


def test_cf5_pending_range_collision_names_the_creating_revision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    MigrationService.for_scope(tmp_path, "framework").upgrade("0003_hash_plaintext_passwords")
    with sqlite3.connect(tmp_path / "db.sqlite") as conn:
        conn.execute("CREATE TABLE roles (id INTEGER PRIMARY KEY)")
    with pytest.raises(MigrationError) as caught:
        migrations.run_migrate(tmp_path, "framework")
    assert "roles" in str(caught.value) and "0004_rbac_refresh_tokens" in str(caught.value)


def test_cf6_tables_of_already_applied_revisions_are_not_collisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at_framework_head(tmp_path, monkeypatch)
    outcome = migrations.run_migrate(tmp_path, "all")
    assert all(run.after == run.before for run in outcome.runs)


# ---- CF-2 / CF-3 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("table", ["users", "notifications", "scheduler_locks", "alembic_version", "alembic_version_blogapp"])
def test_cf7_cf8_reserved_names_in_pending_project_revisions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = project_with(tmp_path, {"0001_x.py": create_table_revision("p0001", None, table)})
    with Recorder() as rec, pytest.raises(MigrationError, match=table):
        migrations.run_migrate(root, "all")
    assert rec.writes == [] and sqlite_tables(url) == set()


def test_cf9_cross_scope_duplicates_are_refused_before_the_framework_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = at_framework_head(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    with Recorder() as rec, pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "all", framework=framework_with_0008(tmp_path))
    assert "orders" in str(caught.value) and "0008_create_orders" in str(caught.value) and "p0001" in str(caught.value)
    assert rec.writes == [] and sqlite_rows(url, "alembic_version") == [FRAMEWORK_HEAD] and "orders" not in sqlite_tables(url)


def test_cf13_cf_3_applies_only_to_scope_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = at_framework_head(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    migrations.run_migrate(root, "project", framework=framework_with_0008(tmp_path))  # project alone: CF-2 only
    assert sqlite_rows(url, "alembic_version_blogapp") == ["p0001"]
    # framework alone afterwards: CF-1 sees the existing project table and refuses (independent executions keep their own checks)
    with pytest.raises(MigrationError, match="orders"):
        migrations.run_migrate(root, "framework", framework=framework_with_0008(tmp_path))


def test_cf10_rename_target_is_a_created_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    root = project_with(tmp_path, {"0001_x.py": revision_source("p0001", None, 'op.rename_table("old", "users")', "pass")})
    with pytest.raises(MigrationError, match="users"):
        migrations.run_migrate(root, "all")


def test_cf12_dynamic_project_names_produce_a_warning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at_framework_head(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_x.py": revision_source("p0001", None, 'name = "dyn"\n    op.create_table(name, sa.Column("id", sa.Integer()))', "pass")})
    outcome = migrations.run_migrate(root, "project")
    assert any("0001_x.py" in w for w in outcome.warnings)


def test_cf15_the_preflight_is_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    at_framework_head(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    with Recorder() as rec:
        pf.run_preflight(root, "all", framework=framework_with_0008(tmp_path, "other"), project=MigrationService.for_scope(root, "project"))
    assert rec.writes == [] and all(s.lstrip().upper().startswith(("SELECT", "PRAGMA")) for s in rec.statements)


def test_cf14_new_revisions_may_not_use_reserved_or_chain_names(tmp_path: Path) -> None:
    path = tmp_path / "r.py"
    path.write_text(create_table_revision("p1", None, "orders"))
    assert pf.reserved_name_problems(path, reserved={"orders", "users"})
    path.write_text(create_table_revision("p1", None, "posts"))
    assert pf.reserved_name_problems(path, reserved={"orders", "users"}) == []


# ---- lifecycle ---------------------------------------------------------------------------------------------------------


def test_l1_l3_l4_scope_all_runs_framework_then_project_with_independent_tables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    outcome = migrations.run_migrate(root, "all")
    assert [r.scope for r in outcome.runs] == ["framework", "project"]
    assert sqlite_rows(url, "alembic_version") == [FRAMEWORK_HEAD] and sqlite_rows(url, "alembic_version_blogapp") == ["p0001"]
    (root / "migrations" / "versions" / "0002_notes.py").write_text(create_table_revision("p0002", "p0001", "notes"))
    again = migrations.run_migrate(root, "all")
    assert [len(r.pending) for r in again.runs] == [0, 1] and sqlite_rows(url, "alembic_version_blogapp") == ["p0002"]


def test_l3_scope_framework_leaves_the_project_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")
    assert "posts" not in sqlite_tables(url) and "alembic_version_blogapp" not in sqlite_tables(url)


def test_l2_l8_the_framework_requirement_blocks_the_project_upgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    source = create_table_revision("p0001", None, "posts").replace("depends_on = None", 'depends_on = None\nframework_requires = "0004_rbac_refresh_tokens"')
    root = project_with(tmp_path, {"0001_posts.py": source})
    with pytest.raises(MigrationError, match="0004_rbac_refresh_tokens"):
        migrations.run_migrate(root, "project")
    assert sqlite_tables(url) == set()
    MigrationService.for_scope(root, "framework").upgrade("0003_hash_plaintext_passwords")
    with pytest.raises(MigrationError, match="0004_rbac_refresh_tokens"):
        migrations.run_migrate(root, "project")
    MigrationService.for_scope(root, "framework").upgrade("head")
    migrations.run_migrate(root, "project")
    assert "posts" in sqlite_tables(url)


def test_l5_without_project_configuration_the_run_is_the_framework_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    (tmp_path / "manage.py").write_text("")
    outcome = migrations.run_migrate(tmp_path, "all")
    assert [r.scope for r in outcome.runs] == ["framework"]
    with pytest.raises(MigrationError, match="project"):
        migrations.run_migrate(tmp_path, "project")


def test_l6_status_and_history_are_read_only_per_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from fastapi_modular_framework.cli.main import create_cli

    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "all")
    monkeypatch.chdir(root)
    snapshot = (tmp_path / "db.sqlite").read_bytes()
    runner = CliRunner()
    both = runner.invoke(create_cli(), ["migrate:status"])
    assert both.exit_code == 0 and "Framework" in both.output and "Project" in both.output and "p0001" in both.output
    only = runner.invoke(create_cli(), ["migrate:status", "--scope", "project"])
    assert only.exit_code == 0 and "Framework" not in only.output and "p0001" in only.output
    hist = runner.invoke(create_cli(), ["migrate:history", "--scope", "framework"])
    assert hist.exit_code == 0 and "p0001" not in hist.output and "0001_create_users" in hist.output
    bad = runner.invoke(create_cli(), ["migrate:status", "--scope", "everything"])
    assert bad.exit_code != 0
    assert (tmp_path / "db.sqlite").read_bytes() == snapshot


def test_l7_a_failing_project_revision_keeps_the_framework_upgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    bad = revision_source("p0001", None, 'raise RuntimeError("boom password=hunter2")', "pass")
    root = project_with(tmp_path, {"0001_bad.py": bad})
    with pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "all")
    assert "hunter2" not in str(caught.value) and "framework" in str(caught.value).lower()
    assert sqlite_rows(url, "alembic_version") == [FRAMEWORK_HEAD]
    assert "alembic_version_blogapp" not in sqlite_tables(url) or sqlite_rows(url, "alembic_version_blogapp") == []


# ---- generated-revision safety net (O9) ---------------------------------------------------------------------------------


def test_o9_the_generated_revision_net_rejects_unsafe_content(tmp_path: Path) -> None:
    reserved = {"users", "alembic_version"}
    path = tmp_path / "r.py"
    ok = revision_source("r1", None, 'op.create_table("posts", sa.Column("id", sa.Integer()))', 'op.drop_table("posts")')
    path.write_text(ok)
    assert pf.validate_revision_file(path, reserved) == []
    path.write_text(revision_source("r1", None, 'op.drop_table("posts")', "pass"))
    assert any("upgrade() contains drop_table" in p for p in pf.validate_revision_file(path, reserved))
    path.write_text(revision_source("r1", None, 'op.create_table("posts", sa.Column("id", sa.Integer()))', 'op.drop_table("users")'))
    assert any("downgrade() drops a table" in p for p in pf.validate_revision_file(path, reserved))
    path.write_text(revision_source("r1", None, 'op.create_table("users", sa.Column("id", sa.Integer()))', "pass"))
    assert any("reserved" in p for p in pf.validate_revision_file(path, reserved))
    path.write_text("from fastapi_modular_framework.models.user import User\n" + ok)
    assert any("must not import" in p for p in pf.validate_revision_file(path, reserved))
    path.write_text("def upgrade(:\n")
    assert pf.validate_revision_file(path, reserved)
