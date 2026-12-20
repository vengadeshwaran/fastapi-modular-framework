"""Phase 3.6 B - advisory locking on real PostgreSQL (transaction-scoped lock, timeouts, kill and connection loss)."""

from __future__ import annotations

import json
import time

import pytest

from tests.integration.fixtures import run_cli, start_cli
from tests.integration.probes import (advisory_locks, backends, hold_xact_lock, key_of, make_table, observe, project, revision_source, sleeping, slow,
                                      split_key, wait_until)

pytestmark = pytest.mark.postgres
SECRETS = ("password", "postgresql://", "postgresql+psycopg://", "127.0.0.1")


def safe(out: str, stack) -> None:  # type: ignore[no-untyped-def]
    assert "Traceback" not in out and stack.password not in out and "postgresql+psycopg://" not in out and "postgresql://" not in out


def test_lk1_lk3_lock_is_one_granted_advisory_lock_inside_the_migration_transaction(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 8)})
    proc = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="the slow revision to run")
    locks = advisory_locks(pg_db)
    assert len(locks) == 1 and locks[0]["granted"] is True
    assert (locks[0]["classid"], locks[0]["objid"]) == split_key(key_of(pg_db))                      # database-specific key
    holder = [b for b in backends(pg_db) if b[0] == locks[0]["pid"]]
    assert holder and holder[0][3] is True                                                              # inside an open transaction
    assert proc.wait(60) == 0, proc.output
    assert advisory_locks(pg_db) == []                                                                  # released at commit


def test_lk2_lock_is_transaction_scoped_not_session_scoped(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    # test-only session probe: if the migration had left a session-level lock on a pooled/kept backend, this would fail
    ok = pg_db.sql(f"SELECT pg_try_advisory_lock({key_of(pg_db)})")[0][0]
    pg_db.sql(f"SELECT pg_advisory_unlock({key_of(pg_db)})")
    assert ok is True


def test_lk4_lock_wait_timeout(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    holder = hold_xact_lock(pg_db)
    try:
        started = time.time()
        code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "2"})
        elapsed = time.time() - started
    finally:
        holder.close()
    assert code != 0 and "Another migration is running" in out and 1.5 < elapsed < 30
    safe(out, pg_db.stack)
    assert "t1" not in pg_db.tables() and "alembic_version_blogapp" not in pg_db.tables() and advisory_locks(pg_db) == []


def test_lk5_ddl_lock_timeout_rolls_back_the_whole_scope(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "locked_t")})
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    (root / "migrations" / "versions" / "0002_b.py").write_text(revision_source(
        "p2", "p1", 'op.create_table("side", sa.Column("id", sa.Integer(), primary_key=True))\n    op.add_column("locked_t", sa.Column("x", sa.Integer()))',
        'op.drop_column("locked_t", "x")\n    op.drop_table("side")', "p2"))
    blocker = pg_db.connect()
    blocker.execute("LOCK TABLE locked_t IN ACCESS EXCLUSIVE MODE")
    try:
        started = time.time()
        code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project", env={"MIGRATION_DDL_LOCK_TIMEOUT": "2"})
        elapsed = time.time() - started
    finally:
        blocker.close()
    observe("LK5 DDL lock timeout message", out)
    assert code != 0 and elapsed < 40
    assert "side" not in pg_db.tables()                                                                  # earlier statement of the same upgrade rolled back
    assert [r[0] for r in pg_db.sql("SELECT version_num FROM alembic_version_blogapp")] == ["p1"]
    safe(out, pg_db.stack)
    assert advisory_locks(pg_db) == []


def test_lk6_ddl_timeout_replaces_the_wait_timeout_after_acquisition(pg_db, tmp_path):
    body = 'op.execute("CREATE TABLE seen AS SELECT current_setting(\'lock_timeout\') AS v")'
    root = project(tmp_path, {"0001_a.py": revision_source("p1", None, body, 'op.drop_table("seen")', "seen")})
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "7", "MIGRATION_DDL_LOCK_TIMEOUT": "3"})
    assert code == 0, out
    assert pg_db.sql("SELECT v FROM seen") == [("3s",)]
    assert pg_db.sql("SHOW lock_timeout") == [("0",)]                                                    # SET LOCAL did not leak to the session default


def test_lk7_same_key_for_both_scopes(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 8)})
    first = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="project migration holding the lock")
    second = start_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")
    waiting = wait_until(lambda: [l for l in advisory_locks(pg_db) if not l["granted"]], what="framework migration waiting for the lock")
    granted = [l for l in advisory_locks(pg_db) if l["granted"]]
    assert len(granted) == 1 and (waiting[0]["classid"], waiting[0]["objid"]) == (granted[0]["classid"], granted[0]["objid"])
    assert first.wait(60) == 0 and second.wait(60) == 0, first.output + second.output
    assert advisory_locks(pg_db) == []


def test_lk8_other_database_is_not_blocked(pg_db, pg_stack, tmp_path):
    from tests.integration.fixtures import Target

    other_name = pg_stack.new_database(f"fmf_test_{pg_stack.run_id}_other")
    other = Target(pg_stack, other_name, pg_stack.url(other_name))
    try:
        assert key_of(pg_db) != key_of(other)
        root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
        holder = hold_xact_lock(pg_db)
        try:
            started = time.time()
            code, out = run_cli(root, other.direct_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "3"})
        finally:
            holder.close()
        assert code == 0, out
        assert time.time() - started < 25 and "t1" in other.tables()
    finally:
        pg_stack.drop_database(other_name)


def test_lk9_rollback_of_the_transaction_releases_the_lock(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1", 'op.execute("SELECT 1/0")')})
    code, _ = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    assert code != 0 and advisory_locks(pg_db) == []
    (root / "migrations" / "versions" / "0001_a.py").write_text(make_table("p1", None, "t1"))
    started = time.time()
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    assert time.time() - started < 30


def test_lk10_sigkill_of_the_migrating_process(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 6)})
    proc = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="slow revision")
    t0 = time.time()
    proc.kill()
    wait_until(lambda: advisory_locks(pg_db) == [] and not backends(pg_db), timeout=60, what="lock release after SIGKILL")
    observe("LK10 SIGKILL", f"lock released {time.time() - t0:.1f}s after SIGKILL (revision sleeps 6s; client_connection_check_interval is the server default)")
    assert "t1" not in pg_db.tables() and "alembic_version_blogapp" not in pg_db.tables()               # transaction rolled back
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0                       # next runner proceeds
    assert "t1" in pg_db.tables()


def test_lk11_connection_loss_while_migrating(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 30)})
    proc = start_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="slow revision")
    pid = advisory_locks(pg_db)[0]["pid"]
    pg_db.stack.admin_sql(f"SELECT pg_terminate_backend({pid})")
    code = proc.wait(60)
    observe("LK11 connection loss", proc.output)
    assert code != 0
    safe(proc.output, pg_db.stack)
    assert advisory_locks(pg_db) == [] and "t1" not in pg_db.tables()
    (root / "migrations" / "versions" / "0001_a.py").write_text(make_table("p1", None, "t1"))
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0


def test_lk13_check_models_prints_name_and_the_key_that_pg_locks_shows(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "migrate:check", "--models", "--json")
    data = json.loads(out[out.index("{"):])
    finding = [f for f in data["findings"] if f["id"] == "MC-DB-8"][0]
    assert finding["severity"] == "info" and pg_db.name in finding["message"] and str(key_of(pg_db)) in finding["message"]
    assert "postgresql" not in finding["message"].lower().replace("postgresql", "", 0) or "://" not in finding["message"]


def test_lk14_key_is_independent_of_the_host_spelling(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 6)})
    proc = start_cli(root, pg_db.direct_url.replace("127.0.0.1", "localhost"), "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pg_db), what="slow revision via localhost")
    locks = advisory_locks(pg_db)
    assert (locks[0]["classid"], locks[0]["objid"]) == split_key(key_of(pg_db))
    assert proc.wait(60) == 0
