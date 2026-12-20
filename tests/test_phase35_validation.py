"""Phase 3.5 - migrate:check validation service (offline/static stages and the read-only database stage)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from fastapi_modular_framework.cli.services import migration_validation as mv

from tests.phase35_helpers import (  # noqa: F401
    Recorder, applied_project, check, database_bytes, ids, isolate, of, project_with, requires, rev, table_rev,
    tree_snapshot, use_database, write_project,
)
from tests.phase33_helpers import sqlite_url

FW4 = "0004_rbac_refresh_tokens"
FW7 = "0007_create_notifications_table"


def clean(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    files = {"0001_a.py": table_rev("p1", None, "posts")}
    files.update(extra or {})
    return project_with(tmp_path, files)


def sev(report: mv.Report, severity: str) -> set[str]:
    return ids(report, severity)


# ------------------------------------------------------------------------------------------- configuration (V*)

def test_v1_clean_project_has_no_errors(tmp_path: Path) -> None:
    report = check(clean(tmp_path))
    assert report.ok and sev(report, "error") == set() and not [i for i in ids(report, "warning")]


def test_v2_project_not_configured_is_framework_only(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", configuration=False)
    report = check(root)
    assert report.ok and report.scopes == ["framework"]


@pytest.mark.parametrize("mutation", [
    {"marker": None}, {"marker": "{not json"}, {"marker": {"schema": 9, "package": "blogapp"}},
    {"env_source": "print(1)\n"},
])
def test_v3_to_v6_broken_project_configuration(tmp_path: Path, mutation: dict) -> None:
    root = write_project(tmp_path / "p", **mutation)
    report = check(root)
    assert "MC-CFG-1" in sev(report, "error") and not report.ok
    assert all(f.fix for f in report.findings if f.severity == "error")
    assert report.scopes == ["framework", "project"]


def test_v7_versions_directory_missing(tmp_path: Path) -> None:
    assert "MC-CFG-5" in sev(check(write_project(tmp_path / "p", versions=False)), "error")


@pytest.mark.parametrize("table", ["alembic_version", "Bad-Name", "users"])
def test_v8_v9_version_table_invalid(tmp_path: Path, table: str) -> None:
    assert "MC-CFG-2" in sev(check(write_project(tmp_path / "p", version_table=table)), "error")


def test_v10_stored_version_table_differs_from_generated_is_only_a_warning(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", version_table="alembic_version_oldname")
    report = check(root)
    assert "MC-CFG-3" in sev(report, "warning") and report.ok


def test_v11_missing_script_mako_warns(tmp_path: Path) -> None:
    root = clean(tmp_path)
    (root / "migrations" / "script.py.mako").unlink()
    assert "MC-CFG-4" in sev(check(root), "warning")


def test_v12_framework_checks_still_run_when_project_config_is_broken(tmp_path: Path) -> None:
    report = check(write_project(tmp_path / "p", marker=None))
    assert any(f.scope == "framework" and f.id.startswith("MC-CHN") for f in report.findings)
    assert any(f.severity == "skip" and f.scope == "project" for f in report.findings)


def test_v14_legacy_alembic_ini_is_info(tmp_path: Path) -> None:
    root = clean(tmp_path)
    (root / "alembic.ini").write_text("[alembic]\n")
    report = check(root)
    assert "MC-CFG-6" in sev(report, "info") and report.ok


# ------------------------------------------------------------------------------------------- chains

def test_chain_errors_per_scope_are_independent(tmp_path: Path) -> None:
    root = clean(tmp_path, {"0002_b.py": table_rev("p2", "p1", "x"), "0003_c.py": table_rev("p3", "p1", "y")})
    report = check(root)
    assert [f.scope for f in of(report, "MC-CHN-4")] == ["project"]
    assert not check(root, "framework").findings or "MC-CHN-4" not in ids(check(root, "framework"))


def test_chn6_framework_chain_intact_and_irreversible_info(tmp_path: Path) -> None:
    report = check(clean(tmp_path), "framework")
    assert report.ok and "MC-CHN-7" in sev(report, "info")
    assert "0003" in of(report, "MC-CHN-7")[0].message


def test_chn6_framework_chain_breakage_detected(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services import revision_graph as rg

    dirs = [d for d in rg.framework_directories() if "queue" not in str(d)]
    report = mv.validate(clean(tmp_path), "framework", offline=True, framework_dirs=dirs)
    assert "MC-CHN-6" in sev(report, "error")


# ------------------------------------------------------------------------------------------- cross scope (X*)

@pytest.mark.parametrize("edge", ["down_revision", "depends_on"])
def test_x1_x2_framework_revision_as_dependency_edge(tmp_path: Path, edge: str) -> None:
    src = table_rev("p2", "p1", "n").replace(f"{edge} = None" if edge == "depends_on" else "down_revision = 'p1'", f'{edge} = "{FW4}"')
    report = check(clean(tmp_path, {"0002_b.py": src}))
    assert "MC-X-1" in sev(report, "error") and "framework_requires" in of(report, "MC-X-1")[0].fix
    assert "MC-CHN-3" not in ids(report)


def test_x3_framework_requires_is_accepted(tmp_path: Path) -> None:
    report = check(clean(tmp_path, {"0002_b.py": requires(table_rev("p2", "p1", "n"), FW4)}))
    assert "MC-X-1" not in ids(report) and report.ok


@pytest.mark.parametrize("value", ['"0099_nope"', "4"])
def test_x4_framework_requires_invalid(tmp_path: Path, value: str) -> None:
    src = table_rev("p2", "p1", "n").replace("depends_on = None", f"depends_on = None\nframework_requires = {value}")
    assert "MC-X-2" in sev(check(clean(tmp_path, {"0002_b.py": src})), "error")


@pytest.mark.parametrize("table", ["users", "alembic_version", "alembic_version_blogapp"])
def test_x5_x6_project_creates_reserved_table(tmp_path: Path, table: str) -> None:
    assert "MC-X-3" in sev(check(clean(tmp_path, {"0002_b.py": table_rev("p2", "p1", table)})), "error")


@pytest.mark.parametrize("body", [
    'op.add_column("users", sa.Column("x", sa.Integer()))',
    'op.drop_table("roles")',
    'op.alter_column("users", "id", nullable=False)',
    'op.create_index("ix", "notifications", ["id"])',
    'op.rename_table("users", "people")',
    'op.drop_column("user_roles", "x")',
    'op.create_foreign_key("fk", "refresh_tokens", "posts", ["a"], ["id"])',
    'with op.batch_alter_table("notifications") as b:\n        b.add_column(sa.Column("x", sa.Integer()))',
])
def test_x8_x9_operation_on_framework_table(tmp_path: Path, body: str) -> None:
    report = check(clean(tmp_path, {"0002_b.py": rev("p2", "p1", body)}))
    assert "MC-X-4" in sev(report, "error"), body


def test_x10_operations_on_project_tables_only(tmp_path: Path) -> None:
    body = 'op.add_column("posts", sa.Column("x", sa.Integer()))\n    op.create_index("ix", "posts", ["id"])'
    assert check(clean(tmp_path, {"0002_b.py": rev("p2", "p1", body)})).ok


@pytest.mark.parametrize("line", [
    "import fastapi_modular_framework.models",
    "from fastapi_modular_framework.services import auth",
    "from fastapi_modular_framework.repositories.user import UserRepository",
])
def test_x11_forbidden_framework_imports(tmp_path: Path, line: str) -> None:
    src = table_rev("p2", "p1", "n").replace("import sqlalchemy as sa", f"import sqlalchemy as sa\n{line}")
    assert "MC-X-5" in sev(check(clean(tmp_path, {"0002_b.py": src})), "error")


def test_x12_unrelated_import_is_fine(tmp_path: Path) -> None:
    src = table_rev("p2", "p1", "n").replace("import sqlalchemy as sa", "import sqlalchemy as sa\nfrom fastapi_modular_framework.migrations import names")
    assert "MC-X-5" not in ids(check(clean(tmp_path, {"0002_b.py": src})))


def fk_rev(target: str, ondelete: str | None) -> str:
    extra = f', ondelete="{ondelete}"' if ondelete else ""
    return rev("p2", "p1", f'op.create_table("c", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("u", sa.Integer(), sa.ForeignKey("{target}"{extra})))')


def test_x13_to_x16_foreign_keys(tmp_path: Path) -> None:
    assert not (ids(check(clean(tmp_path / "a", {"0002_b.py": fk_rev("users.id", "CASCADE")}))) & {"MC-X-6"})
    warn = check(clean(tmp_path / "b", {"0002_b.py": fk_rev("users.id", None)}))
    assert "MC-X-6" in sev(warn, "warning") and warn.ok
    assert "MC-X-6" in sev(check(clean(tmp_path / "c", {"0002_b.py": fk_rev("queued_jobs.id", "CASCADE")})), "error")
    assert "MC-X-6" not in ids(check(clean(tmp_path / "d", {"0002_b.py": fk_rev("posts.id", None)})))


def test_x17_x18_x19_heuristics_are_not_errors(tmp_path: Path) -> None:
    files = {
        "0002_b.py": rev("p2", "p1", 'op.execute("DELETE FROM users")'),
        "0003_c.py": rev("p3", "p2", 'name = "t"\n    op.create_table(name, sa.Column("id", sa.Integer(), primary_key=True))'),
        "0004_d.py": rev("p4", "p3", 'op.drop_table("posts")'),
    }
    report = check(clean(tmp_path, files))
    assert report.ok and {"MC-X-7", "MC-X-8"} <= sev(report, "warning") and "MC-X-9" in sev(report, "info")


def test_x7_duplicate_ownership_framework_and_project_chain(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services import revision_graph as rg

    extra = tmp_path / "fwx"
    extra.mkdir()
    (extra / "0008_x.py").write_text(rev("0008_x", FW7, 'op.create_table("posts", sa.Column("id", sa.Integer(), primary_key=True))'))
    report = mv.validate(clean(tmp_path / "p"), "all", offline=True, framework_dirs=[*rg.framework_directories(), extra])
    assert "MC-X-3" in sev(report, "error")


def test_x21_all_problems_reported_in_one_run_and_deterministic(tmp_path: Path) -> None:
    src = table_rev("p2", "p1", "users").replace("down_revision = 'p1'", f'down_revision = "{FW4}"').replace("import sqlalchemy as sa", "import sqlalchemy as sa\nimport fastapi_modular_framework.models")
    root = clean(tmp_path, {"0002_b.py": src})
    first, second = check(root), check(root)
    assert {"MC-X-1", "MC-X-3", "MC-X-5"} <= sev(first, "error")
    assert [f.to_dict() for f in first.findings] == [f.to_dict() for f in second.findings]


# ------------------------------------------------------------------------------------------- safety (read-only, no execution)

def test_modules_and_functions_are_never_executed(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    bomb = rev("p2", "p1", f'open({str(marker)!r}, "w").write("up")', f'open({str(marker)!r}, "w").write("down")') + f'\nopen({str(tmp_path / "imported")!r}, "w").write("x")\n'
    root = clean(tmp_path / "proj", {"0002_b.py": bomb})
    use_database_free = check(root)
    assert not marker.exists() and not (tmp_path / "imported").exists() and use_database_free.ok


def test_check_never_writes_to_the_project_tree(tmp_path: Path) -> None:
    root = clean(tmp_path)
    before = tree_snapshot(root)
    check(root)
    assert tree_snapshot(root) == before


def test_no_import_of_alembic_or_sqlalchemy_when_offline(tmp_path: Path) -> None:
    root = clean(tmp_path)
    code = (
        "import sys\nfrom pathlib import Path\n"
        "from fastapi_modular_framework.cli.services import migration_validation as mv\n"
        f"r = mv.validate(Path({str(root)!r}), 'all', offline=True)\n"
        "bad = [m for m in ('alembic', 'sqlalchemy') if m in sys.modules]\n"
        "print('BAD', bad) if bad else print('CLEAN', r.ok)\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert "CLEAN True" in proc.stdout, proc.stdout + proc.stderr


# ------------------------------------------------------------------------------------------- database stage

def db_check(root: Path, scope: str = "all", **kw) -> mv.Report:  # type: ignore[no-untyped-def]
    return mv.validate(root, scope, offline=False, **kw)


def test_d1_database_at_head(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    root, url = applied_project(tmp_path, monkeypatch)
    report = db_check(root)
    assert report.ok and "MC-DB-5" in sev(report, "info")
    assert "0 pending" in " ".join(f.message for f in of(report, "MC-DB-5"))


def test_d2_fresh_database_reports_pending(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    report = db_check(root)
    assert report.ok
    assert any("7 pending" in f.message for f in of(report, "MC-DB-5"))


def test_d3_unknown_database_revision(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sqlite3

    root, url = applied_project(tmp_path, monkeypatch)
    with sqlite3.connect(url.removeprefix("sqlite:///")) as c:
        c.execute("UPDATE alembic_version_blogapp SET version_num = 'ghost'")
    report = db_check(root)
    assert "MC-DB-2" in sev(report, "error") and of(report, "MC-DB-2")[0].scope == "project"


def test_d4_multiple_rows_in_a_version_table(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sqlite3

    root, url = applied_project(tmp_path, monkeypatch)
    with sqlite3.connect(url.removeprefix("sqlite:///")) as c:
        c.execute("INSERT INTO alembic_version_blogapp VALUES ('p1')")
    assert "MC-DB-2" in sev(db_check(root), "error")


def req_project(tmp_path: Path, level: str) -> Path:
    return project_with(tmp_path, {"0001_a.py": requires(table_rev("p1", None, "posts"), level)})


def test_d5_applied_project_requirement_unmet_is_error(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sqlite3

    root, url = applied_project(tmp_path, monkeypatch, {"0001_a.py": table_rev("p1", None, "posts")})
    with sqlite3.connect(url.removeprefix("sqlite:///")) as c:
        c.execute("UPDATE alembic_version SET version_num = '0003_hash_plaintext_passwords'")
    (root / "migrations" / "versions" / "0001_a.py").write_text(requires(table_rev("p1", None, "posts"), FW4))
    assert "MC-DB-3" in sev(db_check(root), "error")


def test_q10_pending_requirement_scope_rules(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    use_database(monkeypatch, sqlite_url(tmp_path))
    root = req_project(tmp_path / "p", FW4)
    all_scope = db_check(root, "all")
    assert "MC-DB-3" in sev(all_scope, "warning") and all_scope.ok  # the same run applies the framework revision
    project_scope = db_check(root, "project")
    assert "MC-DB-3" in sev(project_scope, "error") and not project_scope.ok  # framework is not part of the run
    unknown = db_check(req_project(tmp_path / "q", "0099_nope"), "all")
    assert not unknown.ok


def test_d7_d8_collisions_with_existing_tables(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sqlite3

    url = sqlite_url(tmp_path)
    use_database(monkeypatch, url)
    with sqlite3.connect(url.removeprefix("sqlite:///")) as c:
        c.execute("CREATE TABLE posts (id INTEGER)")
        c.execute("CREATE TABLE notifications (id INTEGER)")
    root = clean(tmp_path / "p")
    report = db_check(root)
    messages = " ".join(f.message for f in of(report, "MC-DB-4"))
    assert "posts" in messages and "notifications" in messages and not report.ok


def test_d11_unreachable_database_is_an_error_without_secrets(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    use_database(monkeypatch, "postgresql+psycopg://appuser:S3cretPw@127.0.0.1:1/appdb")
    report = db_check(clean(tmp_path))
    text = json.dumps(report.to_dict())
    assert "MC-DB-1" in sev(report, "error") and not report.ok
    assert "S3cretPw" not in text and "appuser" not in text and "127.0.0.1" not in text and "--offline" in text


def test_d12_offline_skips_database_stage(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    use_database(monkeypatch, "postgresql+psycopg://appuser:S3cretPw@127.0.0.1:1/appdb")
    report = check(clean(tmp_path))
    assert report.ok and any(f.severity == "skip" and f.id == "MC-DB-1" for f in report.findings) and report.offline


def test_d14_d15_database_stage_is_read_only(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    with Recorder() as recorder:
        db_check(root)
        db_check(root, "framework")
        db_check(root, "project")
    assert recorder.statements and recorder.writes == []
    assert database_bytes(url) == before


def test_d16_upgrade_and_downgrade_are_never_called(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    use_database(monkeypatch, sqlite_url(tmp_path))
    marker = tmp_path / "ran"
    src = rev("p1", None, f'open({str(marker)!r}, "w").write("x")', f'open({str(marker)!r}, "w").write("x")')
    db_check(project_with(tmp_path / "p", {"0001_a.py": src}))
    assert not marker.exists()


def test_d18_works_in_production(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from tests.phase34_helpers import set_production

    root, url = applied_project(tmp_path, monkeypatch)
    set_production(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", url)
    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    assert db_check(root).ok


def test_no_session_level_advisory_lock_or_alembic_execution_in_new_modules() -> None:
    import re
    from fastapi_modular_framework.cli.services import migration_validation, revision_graph

    for module in (migration_validation, revision_graph):
        text = Path(module.__file__).read_text()
        for needle in ("pg_advisory_lock(", "pg_try_advisory_lock", "ScriptDirectory", "command.upgrade", "command.downgrade", "command.stamp", "command.revision", "create_all", "importlib.import_module(", "exec("):
            assert needle not in text, (module.__name__, needle)
        top = text.split("\ndef ", 1)[0].split("\nclass ", 1)[0]
        assert "import sqlalchemy" not in top and "from sqlalchemy" not in top and "alembic" not in top.replace("# ", "")


def test_lock_key_diagnostic_is_stub_tested_only() -> None:
    from fastapi_modular_framework.migrations.runtime import advisory_lock_key

    finding = mv.lock_key_finding("postgresql", "appdb")
    assert finding.severity == "info" and str(advisory_lock_key("appdb")) in finding.message and "appdb" in finding.message
    assert mv.lock_key_finding("sqlite", None).severity == "skip"
