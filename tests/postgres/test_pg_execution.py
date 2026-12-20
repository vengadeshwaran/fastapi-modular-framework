"""Phase 3.6 A - migration execution on real PostgreSQL (separate OS processes, disposable databases)."""

from __future__ import annotations

import pytest

from tests.integration.fixtures import run_cli
from tests.integration.probes import advisory_locks, ddl_count, log_count, make_role, make_table, observe, project, revision_log  # noqa: F401
from tests.phase32_helpers import revision_source

pytestmark = pytest.mark.postgres
FW_HEAD = "0007_create_notifications_table"
FRAMEWORK_TABLES = {"users", "roles", "user_roles", "refresh_tokens", "queued_jobs", "failed_jobs", "scheduler_locks", "scheduler_runs", "notifications"}


def versions(target, table):  # type: ignore[no-untyped-def]
    return [r[0] for r in target.sql(f"SELECT version_num FROM {table}")] if table in target.tables() else None


def test_mx1_framework_only(pg_db, tmp_path):
    root = project(tmp_path, {})
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")
    assert code == 0, out
    assert FRAMEWORK_TABLES <= pg_db.tables() and versions(pg_db, "alembic_version") == [FW_HEAD]
    assert versions(pg_db, "alembic_version_blogapp") is None


def test_mx2_project_only(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "posts")})
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    assert code == 0, out
    assert "posts" in pg_db.tables() and not (FRAMEWORK_TABLES & pg_db.tables())
    assert versions(pg_db, "alembic_version_blogapp") == ["p1"] and versions(pg_db, "alembic_version") is None


def fk_revision():
    body = ('op.create_table("posts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), '
            'sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False))')
    return revision_source("p1", None, body, 'op.drop_table("posts")', "posts")


def test_mx3_combined_order_independent_version_tables_and_fk(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": fk_revision()})
    code, out = run_cli(root, pg_db.direct_url, "migrate")
    assert code == 0, out
    assert versions(pg_db, "alembic_version") == [FW_HEAD] and versions(pg_db, "alembic_version_blogapp") == ["p1"]
    fks = pg_db.sql("SELECT confrelid::regclass::text, confdeltype FROM pg_constraint WHERE conrelid = 'posts'::regclass AND contype = 'f'")
    assert fks == [("users", "c")]  # the project FK exists, so the framework `users` table was created first


def test_mx7_repeated_execution_is_a_noop(pg_db, pg_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "posts")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    ddl_before = ddl_count(pg_stack, "CREATE TABLE")
    for _ in range(2):
        code, out = run_cli(root, pg_db.direct_url, "migrate")
        assert code == 0, out
    assert ddl_count(pg_stack, "CREATE TABLE") == ddl_before  # no DDL on repeats
    assert versions(pg_db, "alembic_version") == [FW_HEAD] and versions(pg_db, "alembic_version_blogapp") == ["p1"]


def failing(rev, down):
    return make_table(rev, down, "halfway", 'op.execute("SELECT 1/0")')


def test_mx8_mx9_mx10_partial_failure_atomicity_and_recovery(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "first"), "0002_b.py": failing("p2", "p1")})
    code, out = run_cli(root, pg_db.direct_url, "migrate")
    assert code != 0 and pg_db.tables() >= FRAMEWORK_TABLES
    assert versions(pg_db, "alembic_version") == [FW_HEAD]                      # framework committed
    assert "first" not in pg_db.tables() and "halfway" not in pg_db.tables()    # the whole project upgrade rolled back
    assert not versions(pg_db, "alembic_version_blogapp")
    assert not advisory_locks(pg_db)
    observe("MX8 partial failure report", out)
    (root / "migrations" / "versions" / "0002_b.py").write_text(make_table("p2", "p1", "second"))
    code, out = run_cli(root, pg_db.direct_url, "migrate")
    assert code == 0, out
    assert versions(pg_db, "alembic_version_blogapp") == ["p2"] and {"first", "second"} <= pg_db.tables()


def test_mx5_existing_database_at_older_framework_revision(pg_db, tmp_path):
    root = project(tmp_path, {})
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")
    assert code == 0, out
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "framework", "--steps", "3", "--yes")
    assert code == 0, out
    assert versions(pg_db, "alembic_version") == ["0004_rbac_refresh_tokens"] and "queued_jobs" not in pg_db.tables()
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")
    assert code == 0, out
    assert versions(pg_db, "alembic_version") == [FW_HEAD] and "queued_jobs" in pg_db.tables()


def test_mx6_unmanaged_framework_tables_refused_before_ddl(pg_db, pg_stack, tmp_path):
    pg_db.sql("CREATE TABLE queued_jobs (id integer)")
    root = project(tmp_path, {})
    ddl = ddl_count(pg_stack, "CREATE TABLE")
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")
    assert code != 0 and "queued_jobs" in out
    assert pg_db.tables() == {"queued_jobs"} and ddl_count(pg_stack, "CREATE TABLE") == ddl  # nothing was created


def test_mx14_role_without_ddl_cannot_migrate_cleanly(pg_db, pg_stack, tmp_path):
    from tests.integration.probes import admin_script

    admin_script(pg_stack, ["REVOKE CREATE ON SCHEMA public FROM PUBLIC"], pg_db.name)
    url = make_role(pg_stack, pg_db, "rt", read_only=False)
    root = project(tmp_path, {})
    code, out = run_cli(root, url, "migrate", "--scope", "framework")
    assert code != 0 and "Traceback" not in out
    assert pg_stack.password not in out and "postgresql" not in out.lower().replace("postgresql server", "")
    observe("MX14 role without DDL", out)
    assert not pg_db.tables()
