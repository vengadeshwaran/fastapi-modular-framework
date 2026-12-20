"""Docker CLI harness for the PostgreSQL / PgBouncer gates (STEP 9 Phase 3.6; owner decision Q-1).

Only the ``docker`` CLI is used (``subprocess``); nothing is installed. Every object is created with the ``fmf_test_`` name prefix and
the labels below, with no bind mounts, no volumes (PostgreSQL data on tmpfs), no host/privileged networking, ports published on
127.0.0.1 only with a Docker-chosen host port, and removed **by id** after verifying our label. The pure functions
(:func:`container_args`, :func:`select_reapable`, :func:`parse_published_port`, :func:`preflight`) are unit-tested without Docker.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any

from tests.integration.guards import LABEL, PREFIX, Redactor, generate_secret, new_run_id

TTL_SECONDS = 2 * 3600
Runner = Callable[..., "subprocess.CompletedProcess[str]"]
DOCKER_DIR = Path(__file__).parent / "docker"
IMAGES_LOCK = DOCKER_DIR / "images.lock"


class GateError(RuntimeError):
    """The integration gate cannot run (Docker/image/health problem). Message is safe to print."""


def default_runner(args: list[str], *, timeout: float = 60, input: str | None = None) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=input, check=False)


class DockerCLI:
    def __init__(self, runner: Runner = default_runner, binary: str = "docker") -> None:
        self._runner, self.binary = runner, binary

    def run(self, *args: str, timeout: float = 60, input: str | None = None, check: bool = True) -> "subprocess.CompletedProcess[str]":
        proc = self._runner([self.binary, *args], timeout=timeout, input=input)
        if check and proc.returncode != 0:
            raise GateError(f"docker {' '.join(args[:2])} failed: {(proc.stderr or proc.stdout).strip()[:300]}")
        return proc


# ------------------------------------------------------------------------------------------------ images.lock


def read_images_lock(path: Path = IMAGES_LOCK) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def lock_problems(lock: dict[str, str]) -> list[str]:
    problems = []
    for key in ("POSTGRES_IMAGE", "PGBOUNCER_VERSION", "PGBOUNCER_SHA256", "PGBOUNCER_BASE_IMAGE"):
        value = lock.get(key, "")
        if not value or value.startswith("UNSET"):
            problems.append(f"images.lock: {key} is not pinned yet")
    return problems


# ------------------------------------------------------------------------------------------------ preflight


def preflight(cli: DockerCLI, *, env: dict[str, str] | None = None, which: Callable[[str], str | None] = shutil.which) -> list[str]:
    """Problems that stop the gate, each with its remedy. Empty means Docker is usable and local."""
    env = os.environ if env is None else env
    if which(cli.binary) is None:
        return ["The 'docker' CLI was not found on PATH. Install Docker and make sure the current user can run it."]
    host = env.get("DOCKER_HOST", "")
    if host and not host.startswith("unix://"):
        return [f"DOCKER_HOST points at a non-local endpoint; the gate only uses the local unix socket (unset DOCKER_HOST)."]
    context = cli.run("context", "show", check=False)
    if context.returncode == 0 and context.stdout.strip() not in ("default", "desktop-linux"):
        return [f"Docker context '{context.stdout.strip()}' is not the local default context; run 'docker context use default'."]
    server = cli.run("version", "--format", "{{.Server.Version}}", check=False)
    if server.returncode != 0:
        text = (server.stderr + server.stdout).lower()
        if "permission denied" in text:
            return ["Permission denied talking to the Docker daemon. Give the current user access to the Docker socket "
                    "(for example add it to the 'docker' group and log in again), or run the gate from a user that has it."]
        return ["The Docker daemon is not reachable. Start Docker, then run the gate again."]
    return []


# ------------------------------------------------------------------------------------------------ pure builders


def labels(run_id: str, *, pid: int | None = None, created: float | None = None) -> dict[str, str]:
    return {LABEL: "1", "fmf_test_run": run_id, "fmf_test_owner_pid": str(os.getpid() if pid is None else pid), "fmf_test_created": str(int(time.time() if created is None else created))}


def container_args(*, name: str, run_id: str, network: str, image: str, container_port: int, env_file: str | None, command: list[str] = (),  # type: ignore[assignment]
                   tmpfs: list[str] = (), add_caps: list[str] = (), memory: str = "1g", pids: int = 512, pid: int | None = None, created: float | None = None) -> list[str]:  # type: ignore[assignment]
    """``docker run`` arguments for one test container. No mounts, no volumes, no privileged, never host networking."""
    args = ["run", "-d", "--name", name, "--network", network, "--publish", f"127.0.0.1::{container_port}",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", memory, "--pids-limit", str(pids), "--init"]
    for cap in add_caps:
        args += ["--cap-add", cap]
    for entry in tmpfs:
        args += ["--tmpfs", entry]
    for key, value in labels(run_id, pid=pid, created=created).items():
        args += ["--label", f"{key}={value}"]
    if env_file:
        args += ["--env-file", env_file]
    return args + [image, *command]


def parse_published_port(output: str) -> int:
    """The host port from ``docker port <id> <port>/tcp`` (``127.0.0.1:49153``; IPv6 lines ignored)."""
    for line in output.splitlines():
        host, _, port = line.strip().rpartition(":")
        if host == "127.0.0.1" and port.isdigit():
            return int(port)
    raise GateError("could not determine the published 127.0.0.1 port of a test container")


def select_reapable(inspected: list[dict[str, Any]], *, now: float, pid_alive: Callable[[int], bool], ttl: float = TTL_SECONDS, only_run: str | None = None,
                    everything: bool = False) -> tuple[list[str], list[str]]:
    """``(ids to remove, notes)``. An object is touched only if it has BOTH our label and the ``fmf_test_`` name prefix."""
    remove: list[str] = []
    notes: list[str] = []
    for item in inspected:
        name = str(item.get("Name", "")).lstrip("/")
        meta = (item.get("Config") or {}).get("Labels") or item.get("Labels") or {}
        ident = str(item.get("Id", ""))
        if meta.get(LABEL) != "1" or not name.startswith(PREFIX):
            notes.append(f"left alone (not ours): {name or ident[:12]}")
            continue
        if only_run is not None:
            if meta.get("fmf_test_run") == only_run:
                remove.append(ident)
            continue
        try:
            owner, created = int(meta.get("fmf_test_owner_pid", "0")), float(meta.get("fmf_test_created", "0"))
        except ValueError:
            owner, created = 0, 0.0
        if everything or not pid_alive(owner) or now - created > ttl:
            remove.append(ident)
        else:
            notes.append(f"kept (owner alive, within TTL): {name}")
    return remove, notes


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def reap(cli: DockerCLI, *, only_run: str | None = None, everything: bool = False, now: float | None = None) -> list[str]:
    """Remove stale (or this run's) labelled objects **by id**; never prune, never touch unlabelled objects."""
    removed: list[str] = []
    for kind, listing, inspect_args in (("container", ["ps", "-a"], ["inspect"]), ("network", ["network", "ls"], ["network", "inspect"])):
        ids = cli.run(*listing, "--filter", f"label={LABEL}=1", "--format", "{{.ID}}", check=False).stdout.split()
        if not ids:
            continue
        data = json.loads(cli.run(*inspect_args, *ids, check=False).stdout or "[]")
        doomed, _ = select_reapable(data, now=time.time() if now is None else now, pid_alive=pid_alive, only_run=only_run, everything=everything)
        for ident in doomed:
            cmd = ["rm", "-f", "-v", ident] if kind == "container" else ["network", "rm", ident]
            if cli.run(*cmd, check=False).returncode == 0:
                removed.append(f"{kind} {ident[:12]}")
    return removed


def leftovers(cli: DockerCLI, run_id: str) -> list[str]:
    """Objects of ``run_id`` still present (must be empty after teardown)."""
    found = []
    for listing in (["ps", "-a"], ["network", "ls"], ["volume", "ls"]):
        out = cli.run(*listing, "--filter", f"label=fmf_test_run={run_id}", "--format", "{{.ID}}", check=False).stdout.split()
        found += out
    return found


# ------------------------------------------------------------------------------------------------ the stack


class DockerStack:
    """One disposable PostgreSQL (and optionally PgBouncer) of a single run."""

    def __init__(self, cli: DockerCLI | None = None, *, postgres_image: str | None = None, with_pgbouncer: bool = False, pgbouncer_version: str | None = None,
                 pool_size: int | None = None) -> None:
        self.cli = cli or DockerCLI()
        self.run_id = new_run_id()
        self.network = f"{PREFIX}{self.run_id}_net"
        self.admin_user = f"{PREFIX}admin"
        self.password = generate_secret()
        self.pgb_admin_password = generate_secret()
        self.redact = Redactor([self.password, self.pgb_admin_password, self.admin_user])
        self.lock = read_images_lock()
        self.postgres_image = postgres_image or self.lock.get("POSTGRES_IMAGE", "")
        self.with_pgbouncer = with_pgbouncer
        self.pgbouncer_version = pgbouncer_version or self.lock.get("PGBOUNCER_VERSION", "")
        self.aliases: dict[str, str] = {}  # PgBouncer database name -> real database (route-equivalence tests)
        self.pool_size = pool_size or int(self.lock.get("PGBOUNCER_POOL_SIZE", "2"))
        self.ids: dict[str, str] = {}
        self.ports: dict[str, int] = {}
        self.databases: set[str] = set()

    @property
    def owned_ports(self) -> frozenset[int]:
        return frozenset(self.ports.values())

    def _env_file(self, values: dict[str, str]) -> str:
        fd, path = tempfile.mkstemp(prefix="fmf_test_env_")
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write("".join(f"{k}={v}\n" for k, v in values.items()))
        return path

    def _start(self, key: str, **kwargs: Any) -> None:
        env_values = kwargs.pop("env_values", None)
        env_file = self._env_file(env_values) if env_values else None
        try:
            name = f"{PREFIX}{self.run_id}_{key}"
            proc = self.cli.run(*container_args(name=name, run_id=self.run_id, network=self.network, env_file=env_file, **kwargs))
            self.ids[key] = proc.stdout.strip()
        finally:
            if env_file:
                with contextlib.suppress(OSError):
                    os.unlink(env_file)
        self.ports[key] = parse_published_port(self.cli.run("port", self.ids[key], f"{kwargs['container_port']}/tcp").stdout)

    def create(self) -> "DockerStack":
        problems = preflight(self.cli) + lock_problems(self.lock)
        if problems:
            raise GateError("\n".join(problems))
        reap(self.cli)  # stale objects of dead runs only
        self.cli.run("network", "create", "--label", f"{LABEL}=1", "--label", f"fmf_test_run={self.run_id}", self.network)
        try:
            self._start("pg", image=self.postgres_image, container_port=5432, tmpfs=[f"{path}:rw,size=1g,mode=1777" for path in self.image_volumes(self.postgres_image)],
                        add_caps=["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE", "FOWNER"],
                        env_values={"POSTGRES_USER": self.admin_user, "POSTGRES_DB": f"{PREFIX}admin", "POSTGRES_PASSWORD": self.password,
                                    "POSTGRES_INITDB_ARGS": "--auth-host=scram-sha-256"},
                        command=["-c", "password_encryption=scram-sha-256", "-c", "max_connections=200", "-c", "log_connections=on", "-c", "log_lock_waits=on"])
            self.assert_profile("pg")
            self.wait_postgres()
            self.admin_sql("ALTER SYSTEM SET log_statement = 'ddl'")  # after role creation, so no password is logged
            self.admin_sql("SELECT pg_reload_conf()")
            if self.with_pgbouncer:
                self._start_pgbouncer()
        except BaseException:
            self.destroy()
            raise
        return self

    def image_volumes(self, image: str) -> list[str]:
        """Paths the image declares as VOLUME: each is mounted as tmpfs so Docker never creates an anonymous volume."""
        out = self.cli.run("image", "inspect", "--format", "{{json .Config.Volumes}}", image).stdout.strip()
        return sorted((json.loads(out) or {}).keys()) if out and out != "null" else []

    def assert_profile(self, key: str) -> None:
        """Verify with ``docker inspect`` that the running container really has the safe profile (fails the gate otherwise)."""
        data = json.loads(self.cli.run("inspect", self.ids[key]).stdout)[0]
        host = data["HostConfig"]
        problems = []
        if host.get("Privileged"):
            problems.append("privileged")
        if host.get("NetworkMode") in ("host", "default", "bridge") or not str(host.get("NetworkMode", "")).startswith(PREFIX):
            problems.append(f"network {host.get('NetworkMode')}")
        if host.get("Binds"):
            problems.append("bind mounts")
        bad = [m.get("Type") for m in data.get("Mounts", []) if m.get("Type") != "tmpfs"]
        if bad:
            problems.append(f"non-tmpfs mounts {bad}")
        for bindings in (host.get("PortBindings") or {}).values():
            for b in bindings:
                if b.get("HostIp") != "127.0.0.1" or b.get("HostPort") not in ("", None, "0"):
                    problems.append("port binding not loopback/random")
        if self.ports.get(key) in (5432,):
            problems.append("published port 5432")
        if problems:
            raise GateError(f"container {key} violates the safety profile: {', '.join(problems)}")

    # --- connections (always through the guard)
    def conninfo(self, key: str = "pg", database: str | None = None, user: str | None = None, password: str | None = None) -> dict[str, Any]:
        from tests.integration.guards import assert_disposable_target

        info = {"host": "127.0.0.1", "port": self.ports[key], "dbname": database or f"{PREFIX}admin", "user": user or self.admin_user, "password": password or self.password}
        assert_disposable_target(info["host"], info["port"], info["dbname"], info["user"], owned_ports=self.owned_ports)
        return info

    def url(self, database: str, key: str = "pg") -> str:
        c = self.conninfo(key, database)
        return f"postgresql+psycopg://{c['user']}:{c['password']}@{c['host']}:{c['port']}/{c['dbname']}"

    def admin_sql(self, sql: str, database: str | None = None, key: str = "pg", autocommit: bool = True) -> list[tuple]:
        import psycopg

        with psycopg.connect(**self.conninfo(key, database), autocommit=autocommit, connect_timeout=10) as conn:
            cur = conn.execute(sql)
            return cur.fetchall() if cur.description else []

    def wait_postgres(self, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            try:
                if self.admin_sql("SELECT 1") == [(1,)]:
                    return
            except Exception as exc:  # noqa: BLE001 - redacted below
                last = type(exc).__name__
            time.sleep(0.5)
        raise GateError(f"PostgreSQL did not become healthy within {timeout:.0f}s ({last}). Logs:\n" + self.logs("pg"))

    def new_database(self, name: str) -> str:
        assert name.startswith(PREFIX)
        self.admin_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        self.databases.add(name)
        if self.with_pgbouncer:
            self.pgb_publish()
        return name

    def add_alias(self, alias: str, real: str) -> None:
        assert alias.startswith(PREFIX) and real in self.databases
        self.aliases[alias] = real
        self.pgb_publish()

    def drop_database(self, name: str) -> None:
        self.admin_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        self.databases.discard(name)

    # --- PgBouncer (explicit database entries, no wildcard: Q-5)
    def pgb_ini(self) -> str:
        entries = "\n".join(f"{d} = host={PREFIX}{self.run_id}_pg port=5432 dbname={d}" for d in sorted(self.databases))
        entries += "".join(f"\n{a} = host={PREFIX}{self.run_id}_pg port=5432 dbname={real}" for a, real in sorted(self.aliases.items()))
        return ("[databases]\n" + entries + "\n\n[pgbouncer]\nlisten_addr = 0.0.0.0\nlisten_port = 6432\nauth_type = scram-sha-256\nauth_file = /tmp/userlist.txt\n"
                f"admin_users = {PREFIX}pgbadmin\npool_mode = transaction\ndefault_pool_size = {self.pool_size}\nmax_client_conn = 200\n"
                f"{self._prepared_line()}ignore_startup_parameters = extra_float_digits\nlog_connections = 1\n")

    def _prepared_line(self) -> str:
        major_minor = tuple(int(x) for x in self.pgbouncer_version.split(".")[:2])
        return f"max_prepared_statements = {self.lock.get('PGBOUNCER_MAX_PREPARED', '100')}\n" if major_minor >= (1, 21) else ""

    def _start_pgbouncer(self) -> None:
        env = {"FMF_PGB_USERLIST_B64": base64.b64encode(f'"{self.admin_user}" "{self.password}"\n"{PREFIX}pgbadmin" "{self.pgb_admin_password}"\n'.encode()).decode(),
               "FMF_PGB_INI_B64": base64.b64encode(self.pgb_ini().encode()).decode()}
        self._start("pgb", image=f"{PREFIX}pgbouncer:{self.pgbouncer_version}", container_port=6432, env_values=env, memory="256m", pids=128)

    def pgb_publish(self) -> None:
        """Push the current explicit database list to PgBouncer and RELOAD (the ini holds no secrets)."""
        if "pgb" not in self.ids:
            return
        self.cli.run("exec", "-i", self.ids["pgb"], "sh", "-c", "cat > /tmp/pgbouncer.ini", input=self.pgb_ini())
        import psycopg

        c = {"host": "127.0.0.1", "port": self.ports["pgb"], "dbname": "pgbouncer", "user": f"{PREFIX}pgbadmin", "password": self.pgb_admin_password}
        from tests.integration.guards import assert_disposable_target

        assert_disposable_target(c["host"], c["port"], c["dbname"], c["user"], owned_ports=self.owned_ports, admin_console=True)
        with psycopg.connect(**c, autocommit=True, connect_timeout=10) as conn:
            conn.execute("RELOAD")

    def logs(self, key: str = "pg", tail: int = 40) -> str:
        if key not in self.ids:
            return ""
        proc = self.cli.run("logs", "--tail", str(tail), self.ids[key], check=False)
        return self.redact(proc.stdout + proc.stderr)

    # --- teardown
    def destroy(self) -> None:
        for ident in list(self.ids.values()):
            self.cli.run("rm", "-f", "-v", ident, check=False)
        self.ids.clear()
        self.cli.run("network", "rm", self.network, check=False)
        self.ports.clear()
