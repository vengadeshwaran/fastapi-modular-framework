"""STEP 9 Phase 3.4 - CLI consistency, exit codes, JSON output, error hygiene (fresh SQLite)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.cli.services.migrations import MigrationService

from tests.phase34_helpers import (  # noqa: F401
    FRAMEWORK_HEAD, SENTINEL, applied_project, create_table_revision, database_bytes, invoke, isolate, project_row, revision_source, set_production,
    use_database,
)

COMMANDS = ("migrate", "rollback", "migrate:reset", "migrate:status", "migrate:history")
SRC = Path(__file__).resolve().parents[1] / "src" / "fastapi_modular_framework"


def test_cl1_cl2_commands_are_thin_and_share_one_scope_parser() -> None:
    for name in ("migrate", "rollback", "migrate_reset", "migration_status", "migration_history"):
        text = (SRC / "cli" / "commands" / f"{name}.py").read_text()
        assert "import alembic" not in text and "from alembic" not in text, name
        assert "command.upgrade" not in text and "command.downgrade" not in text, name
        assert 'if scope not in' not in text, name  # no hand-written validation: the shared parser owns it
        assert "scope_option" in text, name


@pytest.mark.parametrize("command", COMMANDS)
def test_cl3_an_unknown_scope_is_exit_2_for_every_command(tmp_path, monkeypatch, command) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    done = invoke(root, monkeypatch, command, "--scope", "everything", "--yes") if command in ("rollback", "migrate:reset") else invoke(root, monkeypatch, command, "--scope", "everything")
    assert done.exit_code == 2 and database_bytes(url) == before


def test_cl3_exit_code_table(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    assert invoke(root, monkeypatch, "migrate").exit_code == 0  # nothing to do
    assert invoke(root, monkeypatch, "rollback", "--scope", "all").exit_code == 2  # usage
    assert invoke(root, monkeypatch, "rollback", "--steps", "9", "--yes").exit_code == 1  # refused
    assert invoke(root, monkeypatch, "rollback", input="n\n").exit_code == 1  # declined
    assert invoke(root, monkeypatch, "rollback", "--steps", "1", "--to", "p0001").exit_code == 2  # exclusive options


def test_cl4_the_existing_lines_are_still_printed_without_a_project_scope(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    (tmp_path / "manage.py").write_text("")
    done = invoke(tmp_path, monkeypatch, "migrate")
    assert "Running 7 pending migration(s):" in done.output and "Migrations completed successfully!" in done.output and "Current revision: " in done.output
    assert "Framework migrations" not in done.output  # no sections without a project scope
    again = invoke(tmp_path, monkeypatch, "migrate")
    assert "Nothing to migrate. The database is up to date." in again.output
    status = invoke(tmp_path, monkeypatch, "migrate:status")
    assert "Database Migration Status" in status.output and "Status: Database is up to date." in status.output and "Framework migrations" not in status.output


def test_cl5_sections_with_a_project_scope(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    both = invoke(root, monkeypatch, "migrate:status")
    assert "Framework migrations" in both.output and "Project migrations" in both.output and "p0002" in both.output
    only = invoke(root, monkeypatch, "migrate:history", "--scope", "project")
    assert "Framework migrations" not in only.output and "p0001" in only.output and "0001_create_users" not in only.output


def test_cl7_json_for_status_and_history_only(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    status = invoke(root, monkeypatch, "migrate:status", "--json")
    data = json.loads(status.output)
    assert status.exit_code == 0 and [s["name"] for s in data["scopes"]] == ["framework", "project"]
    project = data["scopes"][1]
    assert set(project) == {"name", "current", "heads", "applied", "pending", "unknown"} and project["current"] == ["p0002"]
    assert [a["revision"] for a in project["applied"]] == ["p0001", "p0002"] and project["pending"] == []
    assert set(data["scopes"][0]) == set(project)
    history = json.loads(invoke(root, monkeypatch, "migrate:history", "--scope", "project", "--json").output)
    assert [s["name"] for s in history["scopes"]] == ["project"]
    assert [r["revision"] for r in history["scopes"][0]["revisions"]] == ["p0001", "p0002"]
    assert set(history["scopes"][0]["revisions"][0]) == {"order", "revision", "parents", "message", "is_head", "branch_labels"}
    for command in ("migrate", "rollback", "migrate:reset"):
        assert invoke(root, monkeypatch, command, "--json").exit_code == 2  # unknown option for mutating commands
    assert "Database Migration Status" in invoke(root, monkeypatch, "migrate:status").output  # human output unchanged without the flag


def test_cl7_json_without_a_project_scope_has_the_framework_only(tmp_path, monkeypatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    (tmp_path / "manage.py").write_text("")
    data = json.loads(invoke(tmp_path, monkeypatch, "migrate:status", "--json").output)
    assert [s["name"] for s in data["scopes"]] == ["framework"] and len(data["scopes"][0]["pending"]) == 7


def test_cl8_help_documents_the_new_options(tmp_path, monkeypatch) -> None:
    (tmp_path / "manage.py").write_text("")
    text = invoke(tmp_path, monkeypatch, "rollback", "--help").output
    for word in ("--scope", "--to", "--confirm-revision", "--steps", "production"):
        assert word in text, word
    assert "--scope" in invoke(tmp_path, monkeypatch, "migrate:reset", "--help").output


@pytest.mark.parametrize("command", [["migrate"], ["rollback", "--yes"], ["migrate:reset", "--yes"], ["migrate:status"]])
def test_cl9_secrets_urls_and_paths_never_appear(tmp_path, monkeypatch, command) -> None:
    from tests.phase32_helpers import write_project

    use_database(monkeypatch, f"postgresql+psycopg://appuser:{SENTINEL}@127.0.0.1:1/appdb")  # port 1: nothing listens
    root = write_project(tmp_path / "p")
    done = invoke(root, monkeypatch, *command)
    assert done.exit_code != 0
    for forbidden in (SENTINEL, "appuser", "127.0.0.1", str(tmp_path), "Traceback"):
        assert forbidden not in done.output, (command, forbidden)


def test_cl10_migrate_check_is_registered_since_phase_3_5(tmp_path, monkeypatch) -> None:
    (tmp_path / "manage.py").write_text("")
    assert "migrate:check" in invoke(tmp_path, monkeypatch, "list").output
