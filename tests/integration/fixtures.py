"""Fixtures of the PostgreSQL / PgBouncer gate: one disposable stack per session, one disposable database per test."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any

import pytest

from tests.integration import docker_env as de
from tests.integration.guards import PREFIX, scrubbed_environment

JWT = "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"
CLI_CODE = "from fastapi_modular_framework.cli.main import main; main()"


@dataclass
class Target:
    stack: de.DockerStack
    name: str
    direct_url: str = field(repr=False)
    pooled_url: str | None = field(default=None, repr=False)

    def sql(self, sql: str, *params: Any, pooled: bool = False) -> list[tuple]:
        import psycopg

        key = "pgb" if pooled else "pg"
        with psycopg.connect(**self.stack.conninfo(key, self.name), autocommit=True, connect_timeout=15) as conn:
            cur = conn.execute(sql, params or None)
            return cur.fetchall() if cur.description else []

    def tables(self) -> set[str]:
        return {r[0] for r in self.sql("SELECT tablename FROM pg_tables WHERE schemaname='public'")}

    def connect(self, pooled: bool = False, autocommit: bool = False):  # type: ignore[no-untyped-def]
        import psycopg

        key = "pgb" if pooled else "pg"
        return psycopg.connect(**self.stack.conninfo(key, self.name), autocommit=autocommit, connect_timeout=15)


def _report(request: pytest.FixtureRequest, stack: de.DockerStack, extra: dict[str, Any]) -> None:
    directory = request.config.getoption("--fmf-report-dir")
    if not directory:
        return
    info = {"run_id": stack.run_id, "postgres_image": stack.postgres_image, "postgres_version": stack.admin_sql("SELECT version()")[0][0],
            "docker": stack.cli.run("version", "--format", "{{.Server.Version}}").stdout.strip(), **extra}
    Path(directory).mkdir(parents=True, exist_ok=True)
    Path(directory, f"stack_{stack.run_id}.json").write_text(json.dumps(info, indent=2))


@pytest.fixture(scope="session")
def pg_stack(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    stack = de.DockerStack(postgres_image=request.config.getoption("--fmf-pg-image") or None).create()
    _report(request, stack, {})
    try:
        yield stack
    finally:
        stack.destroy()
        left = de.leftovers(stack.cli, stack.run_id)
        assert not left, f"leftover docker objects of run {stack.run_id}: {left}"


@pytest.fixture(scope="session")
def pgb_stack(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    version = request.config.getoption("--fmf-pgb-version") or None
    stack = de.DockerStack(postgres_image=request.config.getoption("--fmf-pg-image") or None, with_pgbouncer=True, pgbouncer_version=version).create()
    import psycopg

    with psycopg.connect(host="127.0.0.1", port=stack.ports["pgb"], dbname="pgbouncer", user=f"{PREFIX}pgbadmin", password=stack.pgb_admin_password, autocommit=True) as conn:
        pgb_version = conn.execute("SHOW VERSION").fetchone()[0]
    _report(request, stack, {"pgbouncer": pgb_version, "pgbouncer_image": f"{PREFIX}pgbouncer:{stack.pgbouncer_version}"})
    try:
        yield stack
    finally:
        stack.destroy()
        left = de.leftovers(stack.cli, stack.run_id)
        assert not left, f"leftover docker objects of run {stack.run_id}: {left}"


@pytest.fixture(autouse=True)
def _gate_environment(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """Gate tests never see the developer's database settings."""
    for key in list(os.environ):
        if key not in scrubbed_environment():
            monkeypatch.delenv(key, raising=False)
    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    yield
    app_config.get_settings.cache_clear()


_counter = {"n": 0}


def _new_target(stack: de.DockerStack, pooled: bool) -> Target:
    _counter["n"] += 1
    name = stack.new_database(f"{PREFIX}{stack.run_id}_{_counter['n']}")
    return Target(stack, name, stack.url(name), stack.url(name, "pgb") if pooled else None)


@pytest.fixture()
def pg_db(pg_stack):  # type: ignore[no-untyped-def]
    target = _new_target(pg_stack, False)
    yield target
    pg_stack.drop_database(target.name)


@pytest.fixture()
def pgb_db(pgb_stack):  # type: ignore[no-untyped-def]
    target = _new_target(pgb_stack, True)
    yield target
    pgb_stack.drop_database(target.name)


# ------------------------------------------------------------------------------------------------ CLI subprocesses


class Proc:
    def __init__(self, popen: subprocess.Popen, out: Path) -> None:
        self.popen, self._out = popen, out

    def wait(self, timeout: float = 120) -> int:
        try:
            return self.popen.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.kill()
            raise

    def kill(self, sig: int = signal.SIGKILL) -> None:
        try:
            os.killpg(self.popen.pid, sig)
        except ProcessLookupError:
            pass
        self.popen.wait()

    @property
    def returncode(self) -> int | None:
        return self.popen.poll()

    @property
    def output(self) -> str:
        return self._out.read_text(errors="replace") if self._out.exists() else ""


def start_cli(root: Path, url: str, *args: str, env: dict[str, str] | None = None, tag: str = "p") -> Proc:
    """A CLI command as a separate OS process (own process group); only the generated URL reaches it."""
    full = scrubbed_environment()
    full.update({"DATABASE_URL": url, "ENVIRONMENT": "development", "JWT_SECRET_KEY": JWT, "PYTHONDONTWRITEBYTECODE": "1", "SCHEDULER_LOCK_DRIVER": "memory"})
    full.update(env or {})
    out = root / f"{tag}_{time.time_ns()}.out"
    handle = open(out, "w")
    popen = subprocess.Popen([sys.executable, "-c", CLI_CODE, *args], cwd=root, env=full, stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)
    handle.close()
    return Proc(popen, out)


def run_cli(root: Path, url: str, *args: str, env: dict[str, str] | None = None, timeout: float = 180) -> tuple[int, str]:
    proc = start_cli(root, url, *args, env=env)
    code = proc.wait(timeout)
    return code, proc.output
