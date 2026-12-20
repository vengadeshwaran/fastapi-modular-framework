"""STEP 9 Phase 3.4 - pre-flight additions CF-5 / CF-6 / CF-7 and the rollback checks (static scans + read-only database access)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fastapi_modular_framework.cli.services import migration_preflight as pf
from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.cli.utils.errors import MigrationError

from tests.phase34_helpers import (  # noqa: F401
    FRAMEWORK_HEAD, Recorder, create_table_revision, framework_row, invoke, isolate, project_with, requires, revision_source, sqlite_rows,
    sqlite_tables, use_database,
)


def revision_with(tmp_path: Path, upgrade: str, **extra: str) -> Path:
    path = tmp_path / "r.py"
    path.write_text(revision_source("r1", extra.get("down"), upgrade, "pass"))  # type: ignore[arg-type]
    return path


def test_pf2_an_existing_table_blocks_a_pending_project_revision(tmp_path, monkeypatch) -> None:
    import sqlite3

    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")
    with sqlite3.connect(tmp_path / "db.sqlite") as conn:
        conn.execute("CREATE TABLE posts (id INTEGER PRIMARY KEY)")
    with Recorder() as rec, pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "project")
    text = str(caught.value)
    assert "posts" in text and "p0001" in text and "scratch" in text and "--empty" in text and str(tmp_path) not in text
    assert rec.writes == [] and "alembic_version_blogapp" not in sqlite_tables(url)


def test_pf3_an_already_applied_revision_is_not_a_collision(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "all")
    assert all(not r.pending for r in migrations.run_migrate(root, "all").runs)


def test_pf4_dynamic_names_only_warn(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    root = project_with(tmp_path, {"0001_x.py": revision_source("p0001", None, 'name = "dyn"\n    op.create_table(name, sa.Column("id", sa.Integer()))', "pass")})
    assert any("0001_x.py" in w for w in migrations.run_migrate(root, "all").warnings)


@pytest.mark.parametrize(
    "header",
    [
        'down_revision = "0007_create_notifications_table"',
        'depends_on = "0004_rbac_refresh_tokens"',
        'depends_on = ["0004_rbac_refresh_tokens", "x"]',
    ],
)
def test_pf5_framework_revision_ids_are_never_dependency_edges(tmp_path, monkeypatch, header) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    source = create_table_revision("p0001", None, "posts")
    key = header.split(" =")[0]
    source = "\n".join(header if line.startswith(key + " =") else line for line in source.splitlines())
    root = project_with(tmp_path, {"0001_posts.py": source})
    for command in (["migrate"], ["migrate:status"], ["migrate:history"], ["rollback", "--yes"]):
        done = invoke(root, monkeypatch, *command)
        assert done.exit_code == 1 and "must not reference framework revisions" in done.output and "framework_requires" in done.output, command
    assert not Path(tmp_path / "db.sqlite").exists() or sqlite_tables(f"sqlite:///{tmp_path / 'db.sqlite'}") == set()


def test_pf6_framework_requires_is_not_an_edge(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    root = project_with(tmp_path, {"0001_posts.py": requires(create_table_revision("p0001", None, "posts"), "0004_rbac_refresh_tokens")})
    assert pf.framework_edge_problems(Path(root / "migrations" / "versions"), {"0004_rbac_refresh_tokens"}) == []
    assert migrations.run_migrate(root, "all").runs


@pytest.mark.parametrize(
    "upgrade, expected",
    [
        ('op.create_table("a", sa.Column("n", sa.Integer(), sa.ForeignKey("notifications.id", ondelete="CASCADE")))', "notifications.id"),
        ('op.create_table("a", sa.Column("n", sa.Integer()), sa.ForeignKeyConstraint(["n"], ["queued_jobs.id"], ondelete="CASCADE"))', "queued_jobs.id"),
        ('op.create_foreign_key("fk", "a", "scheduler_runs", ["n"], ["id"], ondelete="CASCADE")', "scheduler_runs.id"),
        ('op.create_table("a", sa.Column("n", sa.Integer(), sa.ForeignKey("users.email", ondelete="CASCADE")))', "users.email"),
    ],
)
def test_pf7_unsupported_framework_foreign_keys_are_refused(tmp_path, upgrade, expected) -> None:
    problems, warnings = pf.foreign_key_problems(revision_with(tmp_path, upgrade))
    assert any(expected in p for p in problems)


def test_pf7_supported_targets_are_accepted_and_a_missing_ondelete_warns(tmp_path) -> None:
    ok = 'op.create_table("a", sa.Column("u", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")), sa.Column("r", sa.Integer(), sa.ForeignKey("roles.id", ondelete="SET NULL")))'
    assert pf.foreign_key_problems(revision_with(tmp_path, ok)) == ([], [])
    missing = 'op.create_table("a", sa.Column("u", sa.Integer(), sa.ForeignKey("users.id")))'
    problems, warnings = pf.foreign_key_problems(revision_with(tmp_path, missing))
    assert problems == [] and any("ondelete" in w for w in warnings)


def test_pf7_a_pending_revision_with_an_unsupported_foreign_key_blocks_migrate(tmp_path, monkeypatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    bad = 'op.create_table("a", sa.Column("n", sa.Integer(), sa.ForeignKey("notifications.id", ondelete="CASCADE")))'
    root = project_with(tmp_path, {"0001_a.py": revision_source("p0001", None, bad, "pass")})
    with Recorder() as rec, pytest.raises(MigrationError, match="notifications.id"):
        migrations.run_migrate(root, "all")
    assert rec.writes == [] and sqlite_tables(url) == set()


def test_pf9_version_table_configuration_problems_are_refused(tmp_path, monkeypatch) -> None:
    from tests.phase32_helpers import write_project

    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    for index, name in enumerate(["alembic_version", "users", "x" * 64, "bad name", ""]):
        root = write_project(tmp_path / f"p{index}", version_table=name)
        for command in (["migrate"], ["rollback", "--yes"], ["migrate:reset", "--yes"], ["migrate:status"], ["migrate:history"]):
            done = invoke(root, monkeypatch, *command)
            assert done.exit_code != 0 and "Traceback" not in done.output, (name, command)


def test_pf11_scope_matrix_is_generated_from_the_shared_definition() -> None:
    from fastapi_modular_framework.cli.services import migration_plan as plan

    assert plan.parse_scope("all") == "all" and plan.parse_scope("framework", allowed=plan.ROLLBACK_SCOPES) == "framework"
    for bad in ("everything", "", "ALL", "framework,project"):
        with pytest.raises(plan.MigrationUsageError):
            plan.parse_scope(bad)
    with pytest.raises(plan.MigrationUsageError, match="one scope"):
        plan.parse_scope("all", allowed=plan.ROLLBACK_SCOPES)


def test_pf12_cross_scope_duplicates_still_only_for_scope_all(tmp_path, monkeypatch) -> None:
    from tests.phase34_helpers import framework_with_0008

    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    MigrationService.for_scope(tmp_path, "framework").upgrade("head")
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    with pytest.raises(MigrationError, match="0008_create_orders"):
        migrations.run_migrate(root, "all", framework=framework_with_0008(tmp_path))
    migrations.run_migrate(root, "project", framework=framework_with_0008(tmp_path))
    assert sqlite_rows(url, "alembic_version_blogapp") == ["p0001"]


def test_pf13_every_new_check_is_read_only(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    MigrationService.for_scope(tmp_path, "framework").upgrade("head")
    root = project_with(tmp_path, {"0001_orders.py": create_table_revision("p0001", None, "orders")})
    with Recorder() as rec:
        pf.run_preflight(root, "all", framework=MigrationService.for_scope(root, "framework"), project=MigrationService.for_scope(root, "project"))
    assert rec.writes == [] and rec.statements


def test_downgrade_irreversibility_is_detected_statically(tmp_path) -> None:
    path = tmp_path / "r.py"
    path.write_text(revision_source("r1", None, "pass", 'raise NotImplementedError("never")'))
    assert pf.downgrade_is_irreversible(path)
    path.write_text(revision_source("r1", None, "pass", 'raise RuntimeError("fails at runtime")'))
    assert not pf.downgrade_is_irreversible(path)
    path.write_text(revision_source("r1", None, "pass", "if True:\n        raise NotImplementedError('conditional')"))
    assert not pf.downgrade_is_irreversible(path)
    path.write_text(revision_source("r1", None, "pass", 'op.drop_table("x")'))
    assert not pf.downgrade_is_irreversible(path)
