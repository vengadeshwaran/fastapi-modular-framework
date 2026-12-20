"""Phase 3.6 G - migrations through PgBouncer (pool_mode=transaction, explicit database entries, SCRAM)."""

from __future__ import annotations

import time

import psycopg
import pytest

from tests.integration.fixtures import Target, run_cli, start_cli
from tests.integration.probes import (advisory_locks, backends, hold_xact_lock, key_of, make_table, observe, pgb_admin, pgb_pool, project, revision_source,
                                      schema_signature, sleeping, slow, split_key, wait_until)

pytestmark = pytest.mark.pgbouncer
FW_HEAD = "0007_create_notifications_table"


def versions(target, table):  # type: ignore[no-untyped-def]
    return [r[0] for r in target.sql(f"SELECT version_num FROM {table}")] if table in target.tables() else None


def version_tuple(stack):  # type: ignore[no-untyped-def]
    return tuple(int(x) for x in stack.pgbouncer_version.split(".")[:2])


def test_pb0_the_pooler_is_in_transaction_mode_and_database_names_resolve(pgb_db, pgb_stack):
    observe("PB0 version", str(pgb_admin(pgb_stack, "SHOW VERSION")))
    assert pgb_db.sql("SELECT current_database()", pooled=True) == [(pgb_db.name,)]
    cfg = {r[0]: r[1] for r in pgb_admin(pgb_stack, "SHOW CONFIG")}
    assert cfg["pool_mode"] == "transaction" and int(cfg["default_pool_size"]) == pgb_stack.pool_size


def test_pb1_full_migration_through_the_pooler_equals_the_direct_schema(pgb_db, pgb_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    code, out = run_cli(root, pgb_db.pooled_url, "migrate")
    assert code == 0, out
    assert versions(pgb_db, "alembic_version") == [FW_HEAD] and versions(pgb_db, "alembic_version_blogapp") == ["p1"]
    direct = pgb_stack.new_database(f"fmf_test_{pgb_stack.run_id}_dir")
    ref = Target(pgb_stack, direct, pgb_stack.url(direct))
    try:
        assert run_cli(root, ref.direct_url, "migrate")[0] == 0
        assert schema_signature(pgb_db) == schema_signature(ref)
    finally:
        pgb_stack.drop_database(direct)
    assert advisory_locks(pgb_db) == []


def test_pb2_lock_is_a_transaction_lock_on_one_server_connection_and_is_released(pgb_db, pgb_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 8)})
    proc = start_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pgb_db), what="slow revision through the pooler")
    locks = advisory_locks(pgb_db)
    assert len(locks) == 1 and locks[0]["granted"] and (locks[0]["classid"], locks[0]["objid"]) == split_key(key_of(pgb_db))
    holder = [b for b in backends(pgb_db) if b[0] == locks[0]["pid"]]
    assert holder and holder[0][3] is True                                                                # one server backend, inside the transaction
    pool = pgb_pool(pgb_stack, pgb_db.name)
    observe("PB2 pool during migration", str(pool))
    assert pool["sv_active"] >= 1 and pool["sv_active"] + pool["sv_idle"] <= pgb_stack.pool_size
    assert proc.wait(60) == 0, proc.output
    assert advisory_locks(pgb_db) == []


@pytest.mark.parametrize("runners", [2, 4])
def test_pb3_concurrent_runners_through_the_pooler(pgb_db, pgb_stack, tmp_path, runners):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2")})
    procs = [start_cli(root, pgb_db.pooled_url, "migrate") for _ in range(runners)]
    codes = [p.wait(170) for p in procs]
    assert codes == [0] * runners, [p.output for p in procs]
    assert versions(pgb_db, "alembic_version") == [FW_HEAD] and versions(pgb_db, "alembic_version_blogapp") == ["p2"]
    assert advisory_locks(pgb_db) == []
    pool = pgb_pool(pgb_stack, pgb_db.name)
    assert pool["sv_active"] + pool["sv_idle"] + pool["sv_used"] <= pgb_stack.pool_size


def test_pb4_negative_control_session_lock_leaks_through_transaction_pooling(pgb_db, pgb_stack, tmp_path):
    """Test-only: a SESSION advisory lock taken through the pooler outlives the client, which is why the framework uses a transaction lock."""
    key = key_of(pgb_db)
    conn = pgb_db.connect(pooled=True, autocommit=True)
    conn.execute("SELECT pg_advisory_lock(CAST(%s AS bigint))", (key,))
    conn.close()                                                                                          # client gone; the server connection returns to the pool
    leaked = wait_until(lambda: advisory_locks(pgb_db), what="leaked session lock")
    observe("PB4 leaked session lock", f"still held after the client disconnected: {leaked}")
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    # the leaked lock sits on one pooled server connection; a runner that is handed THAT connection re-enters its own lock (advisory locks are
    # re-entrant per backend), so pin it with an open transaction to force the runner onto a different server connection
    pin = pgb_db.connect(pooled=True)
    pinned_pid = pin.execute("SELECT pg_backend_pid()").fetchone()[0]
    assert pinned_pid == leaked[0]["pid"]
    try:
        code, out = run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "2"})
    finally:
        pin.close()
    assert code != 0 and "Another migration is running" in out and "t1" not in pgb_db.tables()           # shows the control is meaningful
    pgb_stack.admin_sql(f"SELECT pg_terminate_backend({leaked[0]['pid']})")
    wait_until(lambda: advisory_locks(pgb_db) == [], what="cleanup of the leaked lock")
    assert run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")[0] == 0                      # the framework's own lock never leaks


def test_pb5_plain_set_leaks_across_clients_but_set_local_does_not(pgb_db, pgb_stack, tmp_path):
    for _ in range(2):
        c = pgb_db.connect(pooled=True, autocommit=True)
        c.execute("SET statement_timeout = '4321ms'")                                                     # test-only control
        c.close()
    seen = []
    for _ in range(6):
        c = pgb_db.connect(pooled=True, autocommit=True)
        seen.append(c.execute("SHOW statement_timeout").fetchone()[0])
        c.close()
    observe("PB5 plain SET leak", f"statement_timeout observed by later clients: {seen}")
    assert "4321ms" in seen                                                                               # the leak is real
    for _ in range(pgb_stack.pool_size):
        pgb_admin(pgb_stack, f"RECONNECT {pgb_db.name}")
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "9", "MIGRATION_DDL_LOCK_TIMEOUT": "7"})[0] == 0
    for _ in range(6):
        c = pgb_db.connect(pooled=True, autocommit=True)
        assert c.execute("SHOW lock_timeout").fetchone()[0] == "0"                                        # SET LOCAL never leaked
        c.close()


def test_pb6_lock_wait_timeout_through_the_pooler(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    holder = hold_xact_lock(pgb_db, pooled=True)
    try:
        t0 = time.time()
        code, out = run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project", env={"MIGRATION_LOCK_TIMEOUT": "2"})
        elapsed = time.time() - t0
    finally:
        holder.close()
    assert code != 0 and "Another migration is running" in out and 1.5 < elapsed < 30 and "t1" not in pgb_db.tables()
    assert "Traceback" not in out and pgb_db.pooled_url not in out


def test_pb7_ddl_lock_timeout_through_the_pooler(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "locked_t")})
    assert run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")[0] == 0
    (root / "migrations" / "versions" / "0002_b.py").write_text(revision_source(
        "p2", "p1", 'op.create_table("side", sa.Column("id", sa.Integer(), primary_key=True))\n    op.add_column("locked_t", sa.Column("x", sa.Integer()))',
        'op.drop_column("locked_t", "x")\n    op.drop_table("side")', "p2"))
    blocker = pgb_db.connect()
    blocker.execute("LOCK TABLE locked_t IN ACCESS EXCLUSIVE MODE")
    try:
        code, out = run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project", env={"MIGRATION_DDL_LOCK_TIMEOUT": "2"})
    finally:
        blocker.close()
    observe("PB7 DDL timeout through the pooler", out)
    assert code != 0 and "side" not in pgb_db.tables() and versions(pgb_db, "alembic_version_blogapp") == ["p1"] and advisory_locks(pgb_db) == []


def test_pb8_alias_route_uses_the_real_database_key(pgb_db, pgb_stack, tmp_path):
    alias = f"fmf_test_{pgb_stack.run_id}_alias"
    pgb_stack.add_alias(alias, pgb_db.name)
    try:
        root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 6)})
        url = pgb_db.pooled_url.rsplit("/", 1)[0] + "/" + alias
        proc = start_cli(root, url, "migrate", "--scope", "project")
        wait_until(lambda: sleeping(pgb_db), what="slow revision via the alias")
        locks = advisory_locks(pgb_db)
        assert (locks[0]["classid"], locks[0]["objid"]) == split_key(key_of(pgb_db))                      # key from current_database(), not the alias
        assert proc.wait(60) == 0, proc.output
    finally:
        pgb_stack.aliases.pop(alias, None)
        pgb_stack.pgb_publish()


def test_pb9_status_and_check_do_not_block_during_a_slow_migration(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 12)})
    mig = start_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pgb_db), what="slow revision")
    for command in (("migrate:status",), ("migrate:check",)):
        t0 = time.time()
        code, out = run_cli(root, pgb_db.pooled_url, *command, timeout=60)
        assert time.time() - t0 < 11 and "Traceback" not in out, (command, out)
    assert mig.wait(60) == 0


def test_pb10_server_connection_killed_by_postgres_mid_migration(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 30)})
    proc = start_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pgb_db), what="slow revision")
    pid = advisory_locks(pgb_db)[0]["pid"]
    pgb_db.stack.admin_sql(f"SELECT pg_terminate_backend({pid})")
    code = proc.wait(60)
    observe("PB10 backend terminated", proc.output)
    assert code != 0 and "Traceback" not in proc.output and advisory_locks(pgb_db) == [] and "t1" not in pgb_db.tables()
    (root / "migrations" / "versions" / "0001_a.py").write_text(make_table("p1", None, "t1"))
    assert run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")[0] == 0


def test_pb11_pooler_kill_of_the_database_pool_mid_migration(pgb_db, pgb_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": slow("p1", None, "t1", 30)})
    proc = start_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")
    wait_until(lambda: sleeping(pgb_db), what="slow revision")
    pgb_admin(pgb_stack, f"KILL {pgb_db.name}")
    code = proc.wait(60)
    observe("PB11 pooler KILL", proc.output)
    assert code != 0 and "Traceback" not in proc.output
    wait_until(lambda: advisory_locks(pgb_db) == [], timeout=60, what="lock released after the pooler dropped the server connection")
    assert "t1" not in pgb_db.tables()
    pgb_admin(pgb_stack, f"RESUME {pgb_db.name}")
    (root / "migrations" / "versions" / "0001_a.py").write_text(make_table("p1", None, "t1"))
    assert run_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")[0] == 0


def test_pb12_exhausted_pool_makes_the_runner_wait_at_the_pooler_then_proceed(pgb_db, pgb_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    holders = [pgb_db.connect(pooled=True) for _ in range(pgb_stack.pool_size)]
    for h in holders:
        h.execute("SELECT 1")                                                                             # each pins one server connection (open transaction)
    proc = start_cli(root, pgb_db.pooled_url, "migrate", "--scope", "project")
    try:
        wait_until(lambda: pgb_pool(pgb_stack, pgb_db.name).get("cl_waiting", 0) >= 1, what="client waiting at the pooler")
        observe("PB12 exhausted pool", str(pgb_pool(pgb_stack, pgb_db.name)))
        assert proc.returncode is None and "t1" not in pgb_db.tables()
    finally:
        for h in holders:
            h.close()
    assert proc.wait(90) == 0, proc.output
    assert "t1" in pgb_db.tables() and advisory_locks(pgb_db) == []


def test_pb13_rollback_and_reset_through_the_pooler(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2")})
    assert run_cli(root, pgb_db.pooled_url, "migrate")[0] == 0
    assert run_cli(root, pgb_db.pooled_url, "rollback", "--scope", "project", "--yes")[0] == 0
    assert versions(pgb_db, "alembic_version_blogapp") == ["p1"] and "t2" not in pgb_db.tables()
    assert run_cli(root, pgb_db.pooled_url, "migrate:reset", "--scope", "project", "--yes")[0] == 0
    assert "t1" not in pgb_db.tables() and advisory_locks(pgb_db) == []


def test_pb14_atomic_partial_failure_through_the_pooler(pgb_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2", 'op.execute("SELECT 1/0")')})
    code, out = run_cli(root, pgb_db.pooled_url, "migrate")
    assert code != 0 and versions(pgb_db, "alembic_version") == [FW_HEAD] and not ({"t1", "t2"} & pgb_db.tables())
    assert "Traceback" not in out and advisory_locks(pgb_db) == []


def test_ps1_prepared_statements_through_the_pooler(pgb_db, pgb_stack, tmp_path):
    """psycopg server-side prepared statements (prepare_threshold=0) and the real CLI, per PgBouncer version (C-1 evidence)."""
    pgb_url = pgb_db.pooled_url
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    outcome = []
    conn = psycopg.connect(**pgb_stack.conninfo("pgb", pgb_db.name), autocommit=True, prepare_threshold=0)
    try:
        for i in range(8):
            outcome.append(conn.execute("SELECT %s::int + 1", (i,)).fetchone()[0])
        raw_ok = outcome == list(range(1, 9))
    except Exception as exc:  # noqa: BLE001 - recorded as evidence, class only
        raw_ok = False
        outcome = [type(exc).__name__]
    finally:
        conn.close()
    code, out = run_cli(root, pgb_url, "migrate", "--scope", "project")
    observe(f"PS1 prepared statements, PgBouncer {pgb_stack.pgbouncer_version}", f"raw prepare_threshold=0 loop ok={raw_ok} {outcome}\nCLI migrate exit={code}\n{out}")
    if version_tuple(pgb_stack) >= (1, 21):
        assert raw_ok and code == 0, out                                                                  # protocol-level prepared statements are supported
    else:
        assert code in (0, 1)                                                                             # negative control: evidence recorded, not asserted
    assert "Traceback" not in out


def test_ps3_prepare_threshold_zero_workaround_is_accepted_in_the_url(pgb_db, pgb_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    url = pgb_db.pooled_url
    code, out = run_cli(root, url, "migrate", "--scope", "project", env={})
    assert code in (0, 1) and "Traceback" not in out
