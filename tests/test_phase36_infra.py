"""Phase 3.6 Stage 1/2 - Docker-free tests of the gate's safety logic (guards, redaction, container profile, reaper selection, preflight).

No Docker daemon, container or database is used: Docker output is faked. These run in the normal suite.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.integration import docker_env as de
from tests.integration import guards as g


def fake(responses: dict[str, tuple[int, str, str]]):  # type: ignore[no-untyped-def]
    calls: list[list[str]] = []

    def runner(args: list[str], *, timeout: float = 60, input: str | None = None):  # type: ignore[no-untyped-def]
        calls.append(args)
        key = " ".join(args[1:3])
        for prefix, (rc, out, err) in responses.items():
            if key.startswith(prefix):
                return subprocess.CompletedProcess(args, rc, out, err)
        return subprocess.CompletedProcess(args, 0, "", "")

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


# ---- I1 guards
@pytest.mark.parametrize("host,port,db,user", [
    ("localhost", 5432, "fastapi_learning", "postgres"),   # the developer default
    ("10.0.0.5", 40000, "fmf_test_a", "fmf_test_u"),
    ("0.0.0.0", 40000, "fmf_test_a", "fmf_test_u"),
    ("127.0.0.1", 5432, "fmf_test_a", "fmf_test_u"),        # forbidden even if "ours"
    ("127.0.0.1", 40001, "fmf_test_a", "fmf_test_u"),       # not a port of this run
    ("127.0.0.1", 40000, "fastapi_learning", "fmf_test_u"),
    ("127.0.0.1", 40000, "fmf_test_a", "postgres"),
])
def test_i1_guard_refuses(host: str, port: int, db: str, user: str) -> None:
    with pytest.raises(g.UnsafeTargetError):
        g.assert_disposable_target(host, port, db, user, owned_ports={40000, 5432})


def test_i1_guard_accepts_only_run_owned_targets() -> None:
    g.assert_disposable_target("127.0.0.1", 40000, "fmf_test_a", "fmf_test_u", owned_ports={40000})
    g.assert_disposable_target("localhost", 40000, "pgbouncer", "fmf_test_pgbadmin", owned_ports={40000}, admin_console=True)
    with pytest.raises(g.UnsafeTargetError):
        g.assert_disposable_target("127.0.0.1", 40000, "pgbouncer", "fmf_test_pgbadmin", owned_ports={40000})


def test_i1_stack_connection_factory_cannot_reach_default_port() -> None:
    stack = de.DockerStack(cli=de.DockerCLI(fake({})))
    stack.ports = {"pg": 5432}
    with pytest.raises(g.UnsafeTargetError):
        stack.conninfo()
    stack.ports = {"pg": 40000}
    assert stack.conninfo()["port"] == 40000
    with pytest.raises(g.UnsafeTargetError):
        stack.conninfo(database="fastapi_learning")


# ---- I3 environment scrub
def test_i3_environment_scrub() -> None:
    base = {"DATABASE_URL": "x", "DATABASE_HOST": "h", "PGHOST": "h", "PGPASSWORD": "p", "TEST_POSTGRES_URL": "u", "POSTGRES_PASSWORD": "p", "PATH": "/bin", "HOME": "/h"}
    env = g.scrubbed_environment(base)
    assert env["PATH"] == "/bin" and env["HOME"] == "/h"
    assert not [k for k in env if k.startswith(("DATABASE_", "TEST_POSTGRES", "POSTGRES_")) or k in ("PGHOST", "PGPASSWORD")]
    assert env["PGPASSFILE"] == "/dev/null"


# ---- I4 redaction
def test_i4_redactor_removes_secrets_and_urls() -> None:
    redact = g.Redactor(["s3cretvalue", "fmf_test_admin"])
    text = "user fmf_test_admin pw s3cretvalue url postgresql+psycopg://fmf_test_admin:s3cretvalue@127.0.0.1:4000/db and http://x/y"
    out = redact(text)
    assert "s3cretvalue" not in out and "fmf_test_admin" not in out and "127.0.0.1" not in out and "://" not in out


def test_generated_credentials_are_random_and_long() -> None:
    a, b = g.generate_secret(), g.generate_secret()
    assert a != b and len(a) >= 32 and g.new_run_id() != g.new_run_id()


# ---- I5 container profile
def test_i5_container_profile_has_no_mounts_volumes_host_network_or_privileges() -> None:
    args = de.container_args(name="fmf_test_abc_pg", run_id="abc", network="fmf_test_abc_net", image="postgres:16", container_port=5432, env_file="/tmp/e",
                             tmpfs=["/var/lib/postgresql:rw,size=1g"], add_caps=["CHOWN"], pid=1, created=1)
    text = " ".join(args)
    for forbidden in ("--privileged", "--volume", " -v ", "--mount", "docker.sock", "--network host", "--net host", "--pid host", "--ipc host", "0.0.0.0"):
        assert forbidden not in text, forbidden
    assert "--publish 127.0.0.1::5432" in text and ":5432:" not in text.replace("127.0.0.1::5432", "")
    assert "--cap-drop ALL" in text and "no-new-privileges" in text and "--tmpfs /var/lib/postgresql" in text
    assert args[args.index("--name") + 1].startswith("fmf_test_") and args[args.index("--network") + 1].startswith("fmf_test_")
    assert "fmf_test=1" in text and "fmf_test_run=abc" in text and "-e " not in text and "PASSWORD" not in text  # secrets only via --env-file


def test_published_port_parsing() -> None:
    assert de.parse_published_port("127.0.0.1:49153\n") == 49153
    with pytest.raises(de.GateError):
        de.parse_published_port("0.0.0.0:49153\n")


# ---- I9 reaper selection
def test_i9_reaper_touches_only_labelled_prefixed_stale_objects() -> None:
    now = 10_000.0

    def item(name: str, labels: dict[str, str], ident: str) -> dict:
        return {"Id": ident, "Name": "/" + name, "Config": {"Labels": labels}}

    ours = {"fmf_test": "1", "fmf_test_run": "r1", "fmf_test_owner_pid": "111", "fmf_test_created": "9990"}
    items = [
        item("fmf_test_r1_pg", ours, "a"),                                                         # owner dead -> remove
        item("fmf_test_r2_pg", {**ours, "fmf_test_run": "r2", "fmf_test_owner_pid": "222"}, "b"),  # owner alive, fresh -> keep
        item("fmf_test_r3_pg", {**ours, "fmf_test_owner_pid": "222", "fmf_test_created": "1"}, "c"),  # alive but past TTL -> remove
        item("fmf_test_unlabelled", {}, "d"),                                                        # prefix only -> never
        item("other_pg", {"fmf_test": "1"}, "e"),                                                     # label only -> never
        item("postgres_dev", {}, "f"),
    ]
    remove, notes = de.select_reapable(items, now=now, pid_alive=lambda pid: pid == 222, ttl=100)
    assert remove == ["a", "c"]
    assert sum("not ours" in n for n in notes) == 3
    only, _ = de.select_reapable(items, now=now, pid_alive=lambda pid: True, only_run="r2")
    assert only == ["b"]
    everything, _ = de.select_reapable(items, now=now, pid_alive=lambda pid: True, everything=True)
    assert everything == ["a", "b", "c"]


def test_reap_uses_ids_filters_by_label_and_never_prunes() -> None:
    inspect = json.dumps([{"Id": "abc123456789", "Name": "/fmf_test_r_pg", "Config": {"Labels": {"fmf_test": "1", "fmf_test_run": "r", "fmf_test_owner_pid": "0", "fmf_test_created": "0"}}}])
    runner = fake({"ps -a": (0, "abc123456789\n", ""), "inspect abc123456789": (0, inspect, ""), "network ls": (0, "", ""), "rm -f": (0, "", "")})
    removed = de.reap(de.DockerCLI(runner))
    joined = [" ".join(c) for c in runner.calls]
    assert removed == ["container abc123456789"[:21]] or removed[0].startswith("container abc123456789")
    assert any("--filter label=fmf_test=1" in c for c in joined) and any(c.startswith("docker rm -f -v abc123456789") for c in joined)
    assert not any("prune" in c or "system" in c for c in joined)


# ---- I6/I7 gate failures are loud
def test_i6_missing_docker_binary() -> None:
    problems = de.preflight(de.DockerCLI(fake({})), env={}, which=lambda b: None)
    assert problems and "not found" in problems[0]


def test_i6_permission_denied_has_a_remedy() -> None:
    runner = fake({"context show": (0, "default\n", ""), "version --format": (1, "", "permission denied while trying to connect to the docker API at unix:///var/run/docker.sock")})
    problems = de.preflight(de.DockerCLI(runner), env={}, which=lambda b: "/usr/bin/docker")
    assert problems and "Permission denied" in problems[0] and "docker" in problems[0]


def test_i6_daemon_down_and_remote_context_refused() -> None:
    down = fake({"context show": (0, "default\n", ""), "version --format": (1, "", "Cannot connect to the Docker daemon")})
    assert "not reachable" in de.preflight(de.DockerCLI(down), env={}, which=lambda b: "/x")[0]
    assert "non-local" in de.preflight(de.DockerCLI(fake({})), env={"DOCKER_HOST": "tcp://10.0.0.1:2375"}, which=lambda b: "/x")[0]
    remote = fake({"context show": (0, "prod-remote\n", "")})
    assert "not the local default" in de.preflight(de.DockerCLI(remote), env={}, which=lambda b: "/x")[0]


def test_i6_healthy_docker_has_no_problems() -> None:
    ok = fake({"context show": (0, "default\n", ""), "version --format": (0, "29.10.0\n", "")})
    assert de.preflight(de.DockerCLI(ok), env={}, which=lambda b: "/x") == []


def test_unpinned_images_lock_is_reported() -> None:
    problems = de.lock_problems({"POSTGRES_IMAGE": "UNSET", "PGBOUNCER_VERSION": "1.24.1", "PGBOUNCER_SHA256": "", "PGBOUNCER_BASE_IMAGE": "debian@sha256:x"})
    assert len(problems) == 2


def test_gate_tool_exits_3_when_docker_is_unusable(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Real invocation of the tool with an empty PATH: it must fail loudly (exit 3), not skip or pass."""
    import sys
    from pathlib import Path

    tool = Path(__file__).resolve().parent.parent / "tools" / "run_integration_tests.py"
    proc = subprocess.run([sys.executable, str(tool), "--preflight"], capture_output=True, text=True, env={"PATH": str(tmp_path)}, timeout=60)
    assert proc.returncode == 3 and "docker" in proc.stdout.lower()


def test_session_without_gate_flag_shows_notice_and_does_not_skip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import sys
    from pathlib import Path

    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers =\n    postgres: x\n    pgbouncer: x\n    docker_infra: x\n")
    (tmp_path / "conftest.py").write_text((Path(__file__).parent / "conftest.py").read_text())
    (tmp_path / "test_x.py").write_text("import pytest\n\n@pytest.mark.postgres\ndef test_needs_pg():\n    raise AssertionError('must not run')\n\ndef test_plain():\n    pass\n")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"], cwd=tmp_path, capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0 and "1 passed" in proc.stdout and "skipped" not in proc.stdout
    assert "1 PostgreSQL/PgBouncer integration tests were NOT run" in proc.stdout
