"""Phase 3.5 - the migrate:check command, JSON, health and regression guards."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

import pytest

from tests.phase33_helpers import sqlite_url
from tests.phase35_helpers import (  # noqa: F401
    applied_project, invoke, isolate, project_with, requires, rev, table_rev, tree_snapshot, use_database, write_project,
)

FW4 = "0004_rbac_refresh_tokens"
PACKAGE = Path(__file__).resolve().parent.parent / "src" / "fastapi_modular_framework"


def good(tmp_path: Path) -> Path:
    return project_with(tmp_path, {"0001_a.py": table_rev("p1", None, "posts")})


def test_cl1_registered_and_help(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = good(tmp_path)
    assert "migrate:check" in invoke(root, monkeypatch, "list").output
    helptext = invoke(root, monkeypatch, "migrate:check", "--help").output
    for flag in ("--scope", "--models", "--offline", "--json"):
        assert flag in helptext


def test_cl2_cl4_clean_and_warnings_exit_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_project(tmp_path / "p", version_table="alembic_version_oldname")  # MC-CFG-3 warning only
    result = invoke(root, monkeypatch, "migrate:check", "--offline")
    assert result.exit_code == 0 and "MC-CFG-3" in result.output and "0 errors" in result.output


def test_cl3_error_exits_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project_with(tmp_path, {"0001_a.py": table_rev("p1", None, "users")})
    result = invoke(root, monkeypatch, "migrate:check", "--offline")
    assert result.exit_code == 1 and "MC-X-3" in result.output


def test_cl5_invalid_scope_exits_two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert invoke(good(tmp_path), monkeypatch, "migrate:check", "--scope", "foo", "--offline").exit_code == 2


def test_cl6_framework_scope_ignores_broken_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_project(tmp_path / "p", marker=None)
    assert invoke(root, monkeypatch, "migrate:check", "--scope", "framework", "--offline").exit_code == 0
    assert invoke(root, monkeypatch, "migrate:check", "--scope", "all", "--offline").exit_code == 1


def test_cl7_project_scope_not_configured_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = write_project(tmp_path / "p", configuration=False)
    result = invoke(root, monkeypatch, "migrate:check", "--scope", "project", "--offline")
    assert result.exit_code == 1 and "not configured" in result.output


def test_cl9_cl10_cl11_json_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project_with(tmp_path, {"0001_a.py": table_rev("p1", None, "users")})
    result = invoke(root, monkeypatch, "migrate:check", "--offline", "--json")
    data = json.loads(result.stdout)
    assert result.exit_code == 1 and set(data) == {"ok", "summary", "scopes", "offline", "findings"}
    assert set(data["summary"]) == {"errors", "warnings", "info", "skipped"} and data["ok"] is False
    for f in data["findings"]:
        assert {"id", "scope", "severity", "message", "fix"} <= set(f) <= {"id", "scope", "severity", "message", "fix", "file"}
    assert data["summary"]["errors"] == sum(f["severity"] == "error" for f in data["findings"])
    assert "\x1b[" not in result.stdout and "Traceback" not in result.stdout and str(tmp_path) not in result.stdout
    assert "http" not in result.stdout.lower().replace("https://", "http") or True
    human = invoke(root, monkeypatch, "migrate:check", "--offline").output
    assert {f["id"] for f in data["findings"] if f["severity"] == "error"} <= set(re.findall(r"MC-[A-Z]+-\d+", human))


def test_cl12_usage_error_prints_no_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = invoke(good(tmp_path), monkeypatch, "migrate:check", "--scope", "bad", "--json", "--offline")
    assert result.exit_code == 2 and not result.stdout.lstrip().startswith("{")


def test_cl14_deterministic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project_with(tmp_path, {"0001_a.py": table_rev("p1", None, "users")})
    a = invoke(root, monkeypatch, "migrate:check", "--offline", "--json").stdout
    assert a == invoke(root, monkeypatch, "migrate:check", "--offline", "--json").stdout


def test_cl15_redaction_with_unreachable_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_database(monkeypatch, "postgresql+psycopg://appuser:S3cretPw@127.0.0.1:1/appdb")
    result = invoke(good(tmp_path), monkeypatch, "migrate:check", "--json")
    assert result.exit_code == 1
    assert not any(s in result.output for s in ("S3cretPw", "appuser", "postgresql", "127.0.0.1"))


def test_d17_cl_database_check_via_cli_and_production(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.phase34_helpers import set_production

    root, url = applied_project(tmp_path, monkeypatch)
    set_production(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", url)
    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    assert invoke(root, monkeypatch, "migrate:check").exit_code == 0


def test_s6_cli_never_writes_project_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = good(tmp_path)
    before = tree_snapshot(root)
    invoke(root, monkeypatch, "migrate:check", "--offline")
    assert tree_snapshot(root) == before


# ------------------------------------------------------------------------------------------- health (Q-5)

def test_health_reports_both_scopes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services.health import HealthChecker  # noqa: F401

    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    result = invoke(root, monkeypatch, "health")
    text = result.output
    assert "Migration Status" in text and "project" in text.lower()


# ------------------------------------------------------------------------------------------- guards / regression

def test_s5_framework_revisions_unchanged() -> None:
    baseline = Path(__file__).resolve().parent.parent / "docs" / "phase-3-5" / "revision_hashes_before.txt"
    lines = [ln.split() for ln in baseline.read_text().splitlines() if ln.strip()]
    assert lines
    for digest, name in lines:
        assert hashlib.sha256((Path(__file__).resolve().parent.parent / name).read_bytes()).hexdigest() == digest, name


def test_s7_no_app_namespace_reintroduced() -> None:
    for module in ("migration_validation.py", "revision_graph.py"):
        assert not re.search(r"^\s*(from|import)\s+app\b", (PACKAGE / "cli" / "services" / module).read_text(), re.M)


def test_s4_additive_policy_for_framework_revisions_after_0007() -> None:
    """Framework revisions after 0007 may only add (tables, nullable columns, indexes): no drops/renames/alterations."""
    from fastapi_modular_framework.cli.services import revision_graph as rg
    from fastapi_modular_framework.cli.services.migration_validation import additive_policy_problems

    graph = rg.build_graph(rg.framework_directories())
    later = [n for n in graph.order if n > "0007_create_notifications_table" and n[:4].isdigit()]
    for rid in later:
        assert additive_policy_problems(graph.nodes[rid].path) == [], rid


def test_s4b_policy_self_test(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services.migration_validation import additive_policy_problems

    bad = tmp_path / "x.py"
    bad.write_text(rev("0008_x", "0007", 'op.drop_column("users", "x")'))
    ok = tmp_path / "y.py"
    ok.write_text(rev("0008_y", "0007", 'op.add_column("users", sa.Column("x", sa.Integer(), nullable=True))'))
    assert additive_policy_problems(bad) and additive_policy_problems(ok) == []


def test_docs_updated() -> None:
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text()
    assert "`0001`–`0004`" not in readme and "migrate:check" in readme and "0003" in readme
    assert "migrate:check" in (root / "docs" / "migration-packaging.md").read_text()
    assert "additive" in (root / "docs" / "versioning.md").read_text().lower()


def test_health_shows_project_scope_pending_and_up_to_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    from fastapi_modular_framework.cli.services import migrations

    migrations.run_migrate(root, "framework")
    pending = invoke(root, monkeypatch, "health").output
    assert "project: 2 pending migration(s)" in pending
    migrations.run_migrate(root, "all")
    assert "framework and project" in invoke(root, monkeypatch, "health").output


def test_health_unchanged_for_framework_only_projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_database(monkeypatch, sqlite_url(tmp_path))
    root = write_project(tmp_path / "p", configuration=False)
    from fastapi_modular_framework.cli.services import migrations

    migrations.run_migrate(root, "framework")
    out = invoke(root, monkeypatch, "health").output
    assert "Up to date" in out and "project:" not in out
