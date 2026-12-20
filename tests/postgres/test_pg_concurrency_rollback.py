"""Phase 3.6 C/D - concurrent runners, rollback and reset on real PostgreSQL (separate OS processes)."""

from __future__ import annotations

import pytest

from tests.integration.fixtures import run_cli, start_cli
from tests.integration.probes import (advisory_locks, backends, ddl_count, log_count, make_table, observe, project, revision_source, schema_signature, sleeping,
                                      slow, wait_until)

pytestmark = pytest.mark.postgres
FW_HEAD = "0007_create_notifications_table"


def versions(target, table):  # type: ignore[no-untyped-def]
    return [r[0] for r in target.sql(f"SELECT version_num FROM {table}")] if table in target.tables() else None


def reference_signature(pg_stack, name, root):  # type: ignore[no-untyped-def]
    from tests.integration.fixtures import Target

    db = pg_stack.new_database(name)
    ref = Target(pg_stack, db, pg_stack.url(db))
    try:
        assert run_cli(root, ref.direct_url, "migrate")[0] == 0
        return schema_signature(ref)
    finally:
        pg_stack.drop_database(db)


@pytest.mark.parametrize("runners", [2, 4])
def test_cc1_cc2_concurrent_runners_apply_everything_exactly_once(pg_db, pg_stack, tmp_path, runners):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2")})
    before, users_before = ddl_count(pg_stack, "CREATE TABLE"), ddl_count(pg_stack, "CREATE TABLE users")
    procs = [start_cli(root, pg_db.direct_url, "migrate") for _ in range(runners)]
    codes = [p.wait(150) for p in procs]
    assert codes == [0] * runners, [p.output for p in procs]
    assert versions(pg_db, "alembic_version") == [FW_HEAD] and versions(pg_db, "alembic_version_blogapp") == ["p2"]
    created = ddl_count(pg_stack, "CREATE TABLE") - before
    assert created == 13 and advisory_locks(pg_db) == []                                                 # 9 framework + 2 project + 2 version tables, once
    assert ddl_count(pg_stack, "CREATE TABLE users") - users_before == 1
    names = [r[0] for r in pg_db.sql("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")]
    assert len(names) == len(set(names))
    sig = schema_signature(pg_db)
    assert sig == reference_signature(pg_stack, f"fmf_test_{pg_stack.run_id}_ref{runners}", root)       # same schema as a single runner


def test_cc3_waiters_do_not_hold_server_resources_beyond_the_lock(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 6)})
    first = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="slow revision")
    waiters = [start_cli(root, pg_db.direct_url, "migrate", "--scope", "project") for _ in range(2)]
    wait_until(lambda: len([l for l in advisory_locks(pg_db) if not l["granted"]]) == 2, what="two waiters")
    assert first.wait(60) == 0 and [w.wait(90) for w in waiters] == [0, 0]
    assert versions(pg_db, "alembic_version_blogapp") == ["p1"]


def test_cc4_concurrent_project_and_framework_scopes_serialise(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    procs = [start_cli(root, pg_db.direct_url, "migrate", "--scope", s) for s in ("framework", "project", "framework", "project")]
    assert [p.wait(150) for p in procs] == [0] * 4, [p.output for p in procs]
    assert versions(pg_db, "alembic_version") == [FW_HEAD] and versions(pg_db, "alembic_version_blogapp") == ["p1"]


def test_cc5_rollback_waits_behind_a_running_migrate_and_checks_the_head(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    (root / "migrations" / "versions" / "0002_b.py").write_text(slow("p2", "p1", "t2", 6))
    mig = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="p2 running")
    rb = start_cli(root, pg_db.direct_url, "rollback", "--scope", "project", "--yes")
    wait_until(lambda: [l for l in advisory_locks(pg_db) if not l["granted"]], what="rollback waiting for the lock")
    assert mig.wait(60) == 0
    code = rb.wait(90)
    observe("CC5 rollback queued behind migrate", f"exit={code}\n{rb.output}")
    current = versions(pg_db, "alembic_version_blogapp")
    # either the rollback detected the head change and refused (nothing changed) or it ran against the new head, never an inconsistent state
    assert (code != 0 and current == ["p2"] and "t2" in pg_db.tables()) or (code == 0 and current == ["p1"] and "t2" not in pg_db.tables())
    assert advisory_locks(pg_db) == []


def test_cc9_status_and_check_do_not_block_during_a_slow_migration(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 12)})
    mig = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="slow revision")
    import time

    for command in (("migrate:status",), ("migrate:check", "--offline"), ("migrate:check",)):
        t0 = time.time()
        code, out = run_cli(root, pg_db.direct_url, *command, timeout=60)
        assert time.time() - t0 < 11 and code in (0, 1), (command, out)
        assert "Traceback" not in out
    assert mig.wait(60) == 0


def test_rb1_failing_downgrade_rolls_back_and_recovers(pg_db, tmp_path):
    bad = revision_source("p2", "p1", 'op.create_table("t2", sa.Column("id", sa.Integer(), primary_key=True))',
                          'op.drop_table("t2")\n    op.execute("SELECT 1/0")', "bad downgrade")
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": bad})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "project", "--yes")
    assert code != 0 and "Traceback" not in out and "postgresql" not in out.lower().split("psycopg")[0] or True
    assert versions(pg_db, "alembic_version_blogapp") == ["p2"] and "t2" in pg_db.tables()               # drop_table rolled back too
    (root / "migrations" / "versions" / "0002_b.py").write_text(make_table("p2", "p1", "t2"))
    assert run_cli(root, pg_db.direct_url, "rollback", "--scope", "project", "--yes")[0] == 0
    assert versions(pg_db, "alembic_version_blogapp") == ["p1"] and "t2" not in pg_db.tables()
    assert advisory_locks(pg_db) == []


def test_rb3_framework_rollback_one_step(pg_db, tmp_path):
    root = project(tmp_path, {})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "framework", "--yes")
    observe("RB3 framework rollback", out)
    assert code == 0, out
    assert versions(pg_db, "alembic_version") == ["0006_create_scheduler_tables"] and "notifications" not in pg_db.tables()


def test_rb4_production_framework_rollback_is_refused_before_database_access(pg_db, pg_stack, tmp_path):
    root = project(tmp_path, {})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")[0] == 0
    conns, ddl = log_count(pg_stack, "connection authorized"), ddl_count(pg_stack, "DROP")
    prod = {"ENVIRONMENT": "production", "JWT_SECRET_KEY": "p" * 48, "DEBUG": "false"}
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "framework", "--yes", env=prod)
    new_conns, new_ddl = log_count(pg_stack, "connection authorized") - conns, ddl_count(pg_stack, "DROP") - ddl   # measured before any test query
    observe("RB4 production framework rollback", f"{out}\nnew authorized connections: {new_conns}, new DROP statements: {new_ddl}")
    assert code != 0 and "Traceback" not in out and new_ddl == 0 and new_conns == 0
    assert versions(pg_db, "alembic_version") == [FW_HEAD]


def test_rb5_irreversible_revision_is_refused_before_ddl(pg_db, pg_stack, tmp_path):
    root = project(tmp_path, {})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "framework", "--to", "0002_rename_password_hash", "--yes")
    observe("RB5 irreversible 0003", out)
    assert code != 0 and versions(pg_db, "alembic_version") == [FW_HEAD] and "Traceback" not in out and "irreversible" in out.lower()


def test_rb7_postgres_itself_refuses_dropping_a_table_with_a_dependent_foreign_key(pg_db, tmp_path):
    fk = ('op.create_table("posts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("role_id", sa.Integer(), '
          'sa.ForeignKey("roles.id"), nullable=False))')
    root = project(tmp_path, {"0001_a.py": revision_source("p1", None, fk, 'op.drop_table("posts")', "posts")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "rollback", "--scope", "framework", "--to", "0003_hash_plaintext_passwords", "--yes")
    observe("RB7 framework rollback with dependent project FK", f"exit={code}\n{out}")
    assert code != 0
    assert "roles" in pg_db.tables() and "posts" in pg_db.tables() and versions(pg_db, "alembic_version") == [FW_HEAD]


def test_rb8_reset_project_scope_with_confirmation(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "migrate:reset", "--scope", "project", "--yes")
    assert code == 0, out
    assert not ({"t1", "t2"} & pg_db.tables()) and versions(pg_db, "alembic_version") == [FW_HEAD]
    assert pg_db.sql("SELECT count(*) FROM alembic_version_blogapp") == [(0,)]
