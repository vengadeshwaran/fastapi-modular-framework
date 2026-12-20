"""STEP 9 Phase 3.4 - migrate execution, partial failure, multi-application isolation, locking integration (fresh SQLite)."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import subprocess
import sys
import os

import pytest

from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.cli.utils.errors import MigrationError
from fastapi_modular_framework.migrations import runtime

from tests.phase34_helpers import (  # noqa: F401
    FRAMEWORK_HEAD, Recorder, applied_project, create_table_revision, database_bytes, framework_row, framework_with_0008, integrity_ok, invoke,
    isolate, project_row, project_with, requires, revision_source, sqlite_rows, sqlite_tables, use_database, SENTINEL,
)
from tests.phase32_helpers import write_project


def new_db(tmp_path, monkeypatch, name="db.sqlite") -> str:
    url = f"sqlite:///{tmp_path / name}"
    use_database(monkeypatch, url)
    return url


def test_x1_framework_only(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    outcome = migrations.run_migrate(root, "framework")
    assert [r.scope for r in outcome.runs] == ["framework"]
    assert framework_row(url) == [FRAMEWORK_HEAD] and "alembic_version_blogapp" not in sqlite_tables(url) and "posts" not in sqlite_tables(url)


def test_x2_project_only_leaves_the_framework_row_alone(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")
    row = framework_row(url)
    migrations.run_migrate(root, "project")
    assert project_row(url) == ["p0001"] and framework_row(url) == row


def test_x3_a_missing_framework_requirement_is_refused_before_ddl(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": requires(create_table_revision("p0001", None, "posts"), "0004_rbac_refresh_tokens")})
    with Recorder() as rec, pytest.raises(MigrationError, match="migrate --scope framework"):
        migrations.run_migrate(root, "project")
    assert rec.writes == [] and sqlite_tables(url) == set()


def test_x4_x5_framework_ddl_precedes_project_ddl(tmp_path, monkeypatch) -> None:
    new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    with Recorder() as rec:
        migrations.run_migrate(root, "all")
    creates = [s.split('"')[1] if '"' in s else s.split()[2] for s in rec.statements if s.lstrip().upper().startswith("CREATE TABLE")]
    assert creates.index("users") < creates.index("notifications") < creates.index("posts")
    assert creates.index("alembic_version") < creates.index("alembic_version_blogapp")


def test_x6_x7_version_tables_and_chains_are_independent(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": requires(create_table_revision("p0001", None, "posts"), "0001_create_users")})
    migrations.run_migrate(root, "all")
    assert framework_row(url) == [FRAMEWORK_HEAD] and project_row(url) == ["p0001"]
    project = MigrationService.for_scope(root, "project")
    framework_ids = {r.revision for r in MigrationService.for_scope(root, "framework").script.walk_revisions("base", "heads")}
    for rev in project.script.walk_revisions("base", "heads"):
        assert not ({rev.down_revision, *(rev.dependencies or ())} & framework_ids)  # type: ignore[arg-type]
    assert project.heads() == ("p0001",)


def test_x8_rerunning_is_safe(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "all")
    before = database_bytes(url)
    with Recorder() as rec:
        again = migrations.run_migrate(root, "all")
    assert all(not r.pending for r in again.runs) and rec.writes == [] and database_bytes(url) == before


def test_x9_a_failed_project_step_resumes_after_the_fix(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    good = create_table_revision("p0001", None, "posts")
    bad = revision_source("p0002", "p0001", 'raise RuntimeError("boom")', "pass")
    root = project_with(tmp_path, {"0001_posts.py": good, "0002_bad.py": bad})
    with pytest.raises(MigrationError):
        migrations.run_migrate(root, "all")
    assert framework_row(url) == [FRAMEWORK_HEAD]
    (root / "migrations" / "versions" / "0002_bad.py").write_text(create_table_revision("p0002", "p0001", "notes"))
    outcome = migrations.run_migrate(root, "all")
    assert [len(r.pending) for r in outcome.runs][0] == 0 and project_row(url) == ["p0002"]


def test_x10_partial_failure_report(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    bad = revision_source("p0001", None, 'raise RuntimeError("boom password=hunter2")', "pass")
    root = project_with(tmp_path, {"0001_bad.py": bad})
    with pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "all")
    text = str(caught.value)
    assert "Framework" in text and "applied" in text and "FAILED" in text and "migrate --scope project" in text
    assert FRAMEWORK_HEAD in text and "hunter2" not in text and str(tmp_path) not in text and framework_row(url) == [FRAMEWORK_HEAD]


def test_x11_a_failing_framework_step_means_the_project_is_not_run(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    framework = framework_with_0008(tmp_path, body='raise RuntimeError("fw boom")')
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")
    with pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "all", framework=framework)
    assert "Not run" in str(caught.value) and "project" in str(caught.value).lower()
    assert "alembic_version_blogapp" not in sqlite_tables(url) and "posts" not in sqlite_tables(url)


def test_x12_the_reported_state_equals_the_reread_state(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    revisions = {
        "0001_a.py": create_table_revision("p0001", None, "posts"),
        "0002_b.py": revision_source("p0002", "p0001", 'op.create_table("notes", sa.Column("id", sa.Integer(), primary_key=True))\n    raise RuntimeError("mid")', "pass"),
    }
    root = project_with(tmp_path, revisions)
    with pytest.raises(MigrationError) as caught:
        migrations.run_migrate(root, "all")
    actual = project_row(url)  # whatever this backend left behind: characterised, not assumed
    assert (f"current: {actual[0]}" if actual else "current: base") in str(caught.value)
    assert "transactional" in str(caught.value).lower()


def test_x13_x14_existing_databases_upgrade_in_place(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    MigrationService.for_scope(root, "framework").upgrade("0003_hash_plaintext_passwords")
    outcome = migrations.run_migrate(root, "all")
    assert [len(r.pending) for r in outcome.runs] == [4, 1]
    assert framework_row(url) == [FRAMEWORK_HEAD] and project_row(url) == ["p0001"]


def test_x15_x16_invalid_scopes_are_usage_errors(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    with Recorder() as rec:
        bad = invoke(root, monkeypatch, "migrate", "--scope", "everything")
    assert bad.exit_code == 2 and "all" in bad.output and "framework" in bad.output and "project" in bad.output and rec.statements == []
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "manage.py").write_text("")
    missing = invoke(tmp_path / "plain", monkeypatch, "migrate", "--scope", "project")
    assert missing.exit_code == 2 and "project migrations" in missing.output


@pytest.mark.parametrize(
    "kwargs",
    [{"marker": None}, {"env_source": "print(1)\n"}, {"versions": False}, {"models_module": "does_not_exist_anywhere"}],
)
@pytest.mark.parametrize("command", [["migrate"], ["rollback", "--yes"], ["migrate:reset", "--yes"], ["migrate:status"], ["migrate:history"]])
def test_x17_a_broken_project_setup_fails_every_command(tmp_path, monkeypatch, kwargs, command) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = write_project(tmp_path / "proj", **kwargs)
    done = invoke(root, monkeypatch, *command)
    assert done.exit_code != 0 and "Traceback" not in done.output
    assert not Path(url.removeprefix("sqlite:///")).exists() or sqlite_tables(url) == set()


def test_x18_two_applications_share_a_database_but_not_version_tables(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    blog = write_project(tmp_path / "blog", package="blogapp", version_table="alembic_version_blogapp")
    shop = write_project(tmp_path / "shop", package="shopapp", version_table="alembic_version_shopapp")
    (blog / "migrations" / "versions" / "0001_posts.py").write_text(create_table_revision("b0001", None, "posts"))
    (shop / "migrations" / "versions" / "0001_orders.py").write_text(create_table_revision("s0001", None, "orders"))
    migrations.run_migrate(blog, "all")
    migrations.run_migrate(shop, "all")
    assert sqlite_rows(url, "alembic_version_blogapp") == ["b0001"] and sqlite_rows(url, "alembic_version_shopapp") == ["s0001"]
    before = sqlite_rows(url, "alembic_version_shopapp")
    done = invoke(blog, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 0 and sqlite_rows(url, "alembic_version_shopapp") == before and "orders" in sqlite_tables(url)
    status = invoke(blog, monkeypatch, "migrate:status", "--scope", "project")
    assert status.exit_code == 0 and "orders" not in status.output and "s0001" not in status.output


def test_x19_a_second_application_creating_the_same_table_is_refused_before_ddl(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    blog = write_project(tmp_path / "blog", package="blogapp", version_table="alembic_version_blogapp")
    shop = write_project(tmp_path / "shop", package="shopapp", version_table="alembic_version_shopapp")
    (blog / "migrations" / "versions" / "0001_x.py").write_text(create_table_revision("b0001", None, "items"))
    (shop / "migrations" / "versions" / "0001_x.py").write_text(create_table_revision("s0001", None, "items"))
    migrations.run_migrate(blog, "all")
    before = database_bytes(url)
    with Recorder() as rec, pytest.raises(MigrationError, match="items") as caught:
        migrations.run_migrate(shop, "project")
    assert "s0001" in str(caught.value) and rec.writes == [] and database_bytes(url) == before


# ---- locking integration (SQLite characterisation + statement-recording stubs; PostgreSQL/PgBouncer: Phase 3.6) -------------


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
@pytest.mark.parametrize("scope", ["framework", "project"])
def test_lk1_every_direction_and_scope_goes_through_the_lock(tmp_path, monkeypatch, direction, scope) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")
    calls: list[dict] = []
    real = runtime.acquire_migration_lock
    monkeypatch.setattr(runtime, "acquire_migration_lock", lambda connection, **kw: (calls.append(kw), real(connection, **kw))[1])
    service = MigrationService.for_scope(root, scope)
    if direction == "upgrade":
        service.upgrade("head")
    else:
        migrations.run_migrate(root, "project")
        calls.clear()
        service.downgrade("base" if scope == "project" else "0006_create_scheduler_tables")
    assert len(calls) == 1 and calls[0]["lock_timeout"] == 60 and calls[0]["ddl_timeout"] == 10


def test_lk5_the_timeouts_come_from_the_settings(tmp_path, monkeypatch) -> None:
    new_db(tmp_path, monkeypatch)
    monkeypatch.setenv("MIGRATION_LOCK_TIMEOUT", "7")
    monkeypatch.setenv("MIGRATION_DDL_LOCK_TIMEOUT", "3")
    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    seen: list[dict] = []
    real = runtime.acquire_migration_lock
    monkeypatch.setattr(runtime, "acquire_migration_lock", lambda connection, **kw: (seen.append(kw), real(connection, **kw))[1])
    (tmp_path / "manage.py").write_text("")
    migrations.run_migrate(tmp_path, "framework")
    assert seen == [{"lock_timeout": 7, "ddl_timeout": 3}]


def test_lk6_a_lock_timeout_is_reported_without_driver_text(tmp_path, monkeypatch) -> None:
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    migrations.run_migrate(root, "framework")

    def timeout(connection, **kwargs):
        raise runtime.MigrationLockTimeoutError("Another migration is running against this database and did not finish within 1 seconds (MIGRATION_LOCK_TIMEOUT). Nothing was changed.")

    monkeypatch.setattr(runtime, "acquire_migration_lock", timeout)
    done = invoke(root, monkeypatch, "migrate")
    assert done.exit_code == 1 and "MIGRATION_LOCK_TIMEOUT" in done.output and "Nothing was changed" in done.output
    assert "Framework" in done.output and "Project" in done.output
    rolled = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes")
    assert rolled.exit_code == 1 and "MIGRATION_LOCK_TIMEOUT" in rolled.output and framework_row(url) == [FRAMEWORK_HEAD]


def test_lk3_no_session_level_advisory_locks_in_the_sources() -> None:
    import re

    root = Path(__file__).resolve().parents[1] / "src"
    pattern = re.compile(r"pg_(try_)?advisory_(unlock|lock)\b(?!_xact)")
    hits = [str(p) for p in root.rglob("*.py") if pattern.search(p.read_text())]
    assert hits == []


def test_lk4_no_lock_statements_on_sqlite(tmp_path, monkeypatch) -> None:
    new_db(tmp_path, monkeypatch)
    (tmp_path / "manage.py").write_text("")
    with Recorder() as rec:
        migrations.run_migrate(tmp_path, "framework")
    assert not [s for s in rec.statements if "advisory" in s.lower() or "lock_timeout" in s.lower()]


def code_for_parallel(root: Path, command: str) -> list[str]:
    return [sys.executable, "-c", f"from fastapi_modular_framework.cli.main import main; main()", *command.split()]


def test_lk8_lk9_concurrent_sqlite_runs_stay_consistent(tmp_path, monkeypatch) -> None:
    """Characterisation only: SQLite concurrency is best effort (no serialisation is claimed), but nothing may be corrupted."""
    url = new_db(tmp_path, monkeypatch)
    root = project_with(tmp_path, {"0001_posts.py": create_table_revision("p0001", None, "posts")})
    env = {**os.environ, "DATABASE_URL": url, "ENVIRONMENT": "development", "JWT_SECRET_KEY": "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"}
    procs = [subprocess.Popen(code_for_parallel(root, "migrate"), cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(2)]
    results = [(p.wait(timeout=120), p.stdout.read()) for p in procs]
    assert integrity_ok(url)
    for code, text in results:
        assert code in (0, 1) and "Traceback" not in text
    final = migrations.run_migrate(root, "all")  # whatever happened, one more run reaches the head
    assert framework_row(url) == [FRAMEWORK_HEAD] and project_row(url) == ["p0001"] and all(not r.pending for r in final.runs)
