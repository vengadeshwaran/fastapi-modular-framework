"""Observation helpers: advisory locks, backends, polling, test revisions (all read through guarded admin connections)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from fastapi_modular_framework.migrations.runtime import advisory_lock_key
from tests.integration.fixtures import Target
from tests.phase32_helpers import revision_source, write_project


def wait_until(predicate: Callable[[], object], timeout: float = 40, interval: float = 0.1, what: str = "condition") -> object:
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}")


def split_key(key: int) -> tuple[int, int]:
    unsigned = key & (2**64 - 1)
    return unsigned >> 32, unsigned & 0xFFFFFFFF


def advisory_locks(target: Target) -> list[dict]:
    """Advisory locks in the target database: ``granted``, ``pid``, ``classid``, ``objid``."""
    rows = target.stack.admin_sql(
        "SELECT l.granted, l.pid, l.classid, l.objid FROM pg_locks l WHERE l.locktype = 'advisory' "
        "AND l.database = (SELECT oid FROM pg_database WHERE datname = %s)".replace("%s", f"'{target.name}'"))
    return [{"granted": r[0], "pid": r[1], "classid": r[2], "objid": r[3]} for r in rows]


def backends(target: Target, like: str = "%") -> list[tuple]:
    return target.stack.admin_sql(
        f"SELECT pid, state, left(query, 80), xact_start IS NOT NULL FROM pg_stat_activity WHERE datname = '{target.name}' "
        f"AND pid <> pg_backend_pid() AND query LIKE '{like}'")


def sleeping(target: Target) -> bool:
    return bool(backends(target, "%pg_sleep%"))


def key_of(target: Target) -> int:
    return advisory_lock_key(target.name)


def hold_xact_lock(target: Target, pooled: bool = False):  # type: ignore[no-untyped-def]
    """An external transaction holding the migration advisory lock; close it to release."""
    conn = target.connect(pooled=pooled)
    conn.execute("SELECT pg_advisory_xact_lock(CAST(%s AS bigint))", (key_of(target),))
    return conn


def project(tmp_path: Path, revisions: dict[str, str]) -> Path:
    root = write_project(tmp_path / "proj")
    for name, source in revisions.items():
        (root / "migrations" / "versions" / name).write_text(source)
    return root


def make_table(rev: str, down: str | None, table: str, extra: str = "") -> str:
    body = f'op.create_table("{table}", sa.Column("id", sa.Integer(), primary_key=True))' + (("\n    " + extra) if extra else "")
    return revision_source(rev, down, body, f'op.drop_table("{table}")', table)


def slow(rev: str, down: str | None, table: str, seconds: int) -> str:
    return make_table(rev, down, table, f'op.execute("SELECT pg_sleep({seconds})")')


def revision_log(target: Target, table: str = "fmf_test_log") -> list[tuple]:
    return target.sql(f"SELECT * FROM {table} ORDER BY 1")


# ---- server log, roles, schema signature, observations
OBS = Path(__file__).resolve().parent.parent.parent / "docs" / "phase-3-6" / "final" / "observations.log"


def observe(name: str, text: str) -> None:
    OBS.parent.mkdir(parents=True, exist_ok=True)
    with OBS.open("a") as handle:
        handle.write(f"## {name}\n{text.strip()[:1500]}\n\n")


def server_log(stack) -> str:  # type: ignore[no-untyped-def]
    proc = stack.cli.run("logs", stack.ids["pg"], check=False)
    return proc.stdout + proc.stderr


def log_count(stack, needle: str) -> int:  # type: ignore[no-untyped-def]
    return server_log(stack).count(needle)


def ddl_count(stack, verb: str) -> int:  # type: ignore[no-untyped-def]
    """Number of logged statements that start with ``verb`` (Alembic emits them with a leading newline/tab)."""
    import re

    return len(re.findall(r"statement:\s+" + re.escape(verb).replace(r"\ ", r"\s+"), server_log(stack)))


def admin_script(stack, statements: list[str], database: str | None = None) -> None:  # type: ignore[no-untyped-def]
    """Several statements on one admin connection with statement logging off (so role passwords are never logged)."""
    import psycopg

    with psycopg.connect(**stack.conninfo("pg", database), autocommit=True, connect_timeout=15) as conn:
        conn.execute("SET log_statement = 'none'")
        for statement in statements:
            conn.execute(statement)


def make_role(stack, target: Target, name: str, *, read_only: bool) -> str:  # type: ignore[no-untyped-def]
    """A LOGIN role (generated password) limited as asked; returns its URL. The role is dropped with the database cluster."""
    from tests.integration.guards import generate_secret

    password = generate_secret()
    stack.redact.add(password)
    role = f"fmf_test_{name}_{stack.run_id[:6]}"
    admin_script(stack, [f'CREATE ROLE "{role}" LOGIN PASSWORD \'{password}\'', f'GRANT CONNECT ON DATABASE "{target.name}" TO "{role}"'])
    grants = [f'GRANT USAGE ON SCHEMA public TO "{role}"']
    if read_only:
        grants.append(f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"')
    admin_script(stack, grants, target.name)
    c = stack.conninfo("pg", target.name, role, password)
    return f"postgresql+psycopg://{c['user']}:{c['password']}@127.0.0.1:{c['port']}/{c['dbname']}"


def schema_signature(target: Target) -> list[tuple]:
    cols = target.sql("SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_schema='public' ORDER BY 1,2")
    idx = target.sql("SELECT tablename, indexname FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2")
    con = target.sql("SELECT conrelid::regclass::text, conname, contype FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1,2")
    return [("c", *r) for r in cols] + [("i", *r) for r in idx] + [("k", *r) for r in con]


def pgb_admin(stack, command: str) -> list[tuple]:  # type: ignore[no-untyped-def]
    """A PgBouncer admin-console command (SHOW POOLS, KILL ..., RECONNECT ...) through the guarded admin user."""
    import psycopg

    from tests.integration.guards import assert_disposable_target

    c = {"host": "127.0.0.1", "port": stack.ports["pgb"], "dbname": "pgbouncer", "user": "fmf_test_pgbadmin", "password": stack.pgb_admin_password}
    assert_disposable_target(c["host"], c["port"], c["dbname"], c["user"], owned_ports=stack.owned_ports, admin_console=True)
    with psycopg.connect(**c, autocommit=True, connect_timeout=10) as conn:
        cur = conn.execute(command)
        return cur.fetchall() if cur.description else []


def pgb_pool(stack, database: str) -> dict:  # type: ignore[no-untyped-def]
    import psycopg

    from tests.integration.guards import assert_disposable_target

    c = {"host": "127.0.0.1", "port": stack.ports["pgb"], "dbname": "pgbouncer", "user": "fmf_test_pgbadmin", "password": stack.pgb_admin_password}
    assert_disposable_target(c["host"], c["port"], c["dbname"], c["user"], owned_ports=stack.owned_ports, admin_console=True)
    with psycopg.connect(**c, autocommit=True, connect_timeout=10) as conn:
        cur = conn.execute("SHOW POOLS")
        names = [d.name for d in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    return next((r for r in rows if r["database"] == database), {})
