"""STEP 9 Phase 3.4 - rollback and migrate:reset (fresh SQLite databases; no PostgreSQL, PgBouncer or Docker)."""

from __future__ import annotations

from pathlib import Path

import pytest

from fastapi_modular_framework.cli.services import migration_preflight as pf
from fastapi_modular_framework.cli.services import migrations
from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.migrations import names, runtime

from tests.phase34_helpers import (  # noqa: F401
    FRAMEWORK_HEAD, Recorder, applied_project, create_table_revision, database_bytes, framework_row, integrity_ok, invoke, isolate,
    project_row, requires, revision_source, set_production, sqlite_tables, use_database,
)

THREE = {
    "0001_posts.py": create_table_revision("p0001", None, "posts"),
    "0002_notes.py": create_table_revision("p0002", "p0001", "notes"),
    "0003_tags.py": create_table_revision("p0003", "p0002", "tags"),
}


# ---- project-scope rollback ---------------------------------------------------------------------------------------------


def test_rb1_default_scope_is_the_project_when_configured(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    done = invoke(root, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 0, done.output
    assert project_row(url) == ["p0001"] and framework_row(url) == [FRAMEWORK_HEAD] and "notes" not in sqlite_tables(url)
    assert "Scope: project" in done.output


def test_rb2_steps_are_counted_on_the_project_chain_only(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, THREE)
    assert invoke(root, monkeypatch, "rollback", "--scope", "project", "--steps", "2", "--yes").exit_code == 0
    assert project_row(url) == ["p0001"] and framework_row(url) == [FRAMEWORK_HEAD]
    assert invoke(root, monkeypatch, "rollback", "--steps", "1", "--yes").exit_code == 0
    assert project_row(url) == []


def test_rb3_more_steps_than_the_chain_is_refused_and_changes_nothing(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--steps", "5", "--yes")
    assert done.exit_code == 1 and "only 2" in done.output and database_bytes(url) == before


def test_rb4_target_revision_rollback(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, THREE)
    done = invoke(root, monkeypatch, "rollback", "--to", "p0001", "--yes")
    assert done.exit_code == 0, done.output
    assert project_row(url) == ["p0001"] and {"posts"} <= sqlite_tables(url) and not ({"notes", "tags"} & sqlite_tables(url))
    assert "Target revision: p0001" in done.output


@pytest.mark.parametrize(
    "target, message",
    [("nope", "not a revision"), ("p0002", "already"), ("0007_create_notifications_table", "not a revision")],
)
def test_rb5_target_validation(tmp_path, monkeypatch, target: str, message: str) -> None:
    root, url = applied_project(tmp_path, monkeypatch)  # database at p0002
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--to", target, "--yes")
    assert done.exit_code == 1 and message in done.output and database_bytes(url) == before


def test_rb5_a_descendant_of_the_current_revision_is_not_a_target(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, THREE)
    assert invoke(root, monkeypatch, "rollback", "--to", "p0001", "--yes").exit_code == 0
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--to", "p0003", "--yes")
    assert done.exit_code == 1 and "not an earlier" in done.output and database_bytes(url) == before


def test_rb5_base_is_valid_for_the_project_and_options_are_exclusive(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    both = invoke(root, monkeypatch, "rollback", "--to", "p0001", "--steps", "1", "--yes")
    assert both.exit_code == 2
    done = invoke(root, monkeypatch, "rollback", "--to", "base", "--yes")
    assert done.exit_code == 0 and project_row(url) == []


def test_rb6_without_project_configuration_the_framework_is_the_default(tmp_path, monkeypatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    (tmp_path / "manage.py").write_text("")
    migrations.run_migrate(tmp_path, "all")
    done = invoke(tmp_path, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 0, done.output
    assert framework_row(url) == ["0006_create_scheduler_tables"]
    assert "Rolling back 1 migration(s) to: 0006_create_scheduler_tables" in done.output and "Current revision:" in done.output


def test_rb7_framework_rollback_outside_production(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    done = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes")
    assert done.exit_code == 0, done.output
    assert framework_row(url) == ["0006_create_scheduler_tables"] and project_row(url) == ["p0002"]


# ---- production -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra, answer",
    [
        (["--yes"], None),
        (["--yes", "--confirm-revision", "0006_create_scheduler_tables"], None),
        ([], "y\n"),
        ([], "0006_create_scheduler_tables\n"),
    ],
)
def test_rb8_framework_rollback_is_blocked_in_production_whatever_the_flags(tmp_path, monkeypatch, extra, answer) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    set_production(monkeypatch)
    touched: list[str] = []
    real = MigrationService.current_revisions
    monkeypatch.setattr(MigrationService, "current_revisions", lambda self: (touched.append("db"), real(self))[1])
    done = invoke(root, monkeypatch, "rollback", "--scope", "framework", *extra, input=answer)
    assert done.exit_code == 1 and "production" in done.output.lower() and "backup" in done.output.lower()
    assert touched == [] and database_bytes(url) == before


def test_rb8_the_block_also_covers_a_layout_that_owns_an_alembic_ini(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    (root / "alembic.ini").write_text("[alembic]\nscript_location = alembic\n")
    set_production(monkeypatch)
    done = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes")
    assert done.exit_code == 1 and "production" in done.output.lower()


def test_rb9_rb10_production_project_rollback_needs_the_target(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    set_production(monkeypatch)
    before = database_bytes(url)
    bare = invoke(root, monkeypatch, "rollback", "--yes")
    assert bare.exit_code == 1 and "p0001" in bare.output and "confirm" in bare.output.lower()
    wrong = invoke(root, monkeypatch, "rollback", "--yes", "--confirm-revision", "p0002")
    assert wrong.exit_code == 1
    typed_wrong = invoke(root, monkeypatch, "rollback", input="p0002\n")
    assert typed_wrong.exit_code == 1 and database_bytes(url) == before


def test_rb11_production_project_rollback_with_the_confirmed_target(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, THREE)
    set_production(monkeypatch)
    flag = invoke(root, monkeypatch, "rollback", "--yes", "--confirm-revision", "p0002")
    assert flag.exit_code == 0, flag.output
    typed = invoke(root, monkeypatch, "rollback", input="p0001\n")
    assert typed.exit_code == 0, typed.output
    assert project_row(url) == ["p0001"]


def test_rb12_production_without_a_terminal_counts_as_no(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    set_production(monkeypatch)
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", input="")
    assert done.exit_code == 1 and "Nothing was changed" in done.output and database_bytes(url) == before


def test_rb13_a_given_confirmation_must_match_even_outside_production(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--yes", "--confirm-revision", "wrong")
    assert done.exit_code == 1 and database_bytes(url) == before


def test_rb14_scope_current_target_and_warning_come_before_the_prompt(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    done = invoke(root, monkeypatch, "rollback", input="n\n")
    text = done.output
    for label in ("Scope: project", "Current revision: p0002", "Target revision: p0001", "p0002", "permanently delete data"):
        assert label in text, label
    assert text.index("Target revision") < text.index("Proceed with rollback?") and text.index("permanently delete") < text.index("Proceed")
    assert done.exit_code == 1 and project_row(url) == ["p0002"]


def test_rb25_rollback_never_accepts_scope_all(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--scope", "all", "--yes")
    assert done.exit_code == 2 and "one scope" in done.output and database_bytes(url) == before


# ---- irreversible and requirement checks before any DDL ----------------------------------------------------------------


def test_rb15_an_irreversible_framework_range_is_refused_before_any_ddl(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    for args in (["--steps", "5"], ["--to", "0002_rename_password_hash"]):
        with Recorder() as rec:
            done = invoke(root, monkeypatch, "rollback", "--scope", "framework", *args, "--yes")
        assert done.exit_code == 1 and "Irreversible" in done.output and "0003_hash_plaintext_passwords" in done.output
        assert rec.writes == [] and database_bytes(url) == before


def test_rb16_the_last_reversible_step_is_allowed_then_the_next_is_refused(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    MigrationService.for_scope(root, "framework").upgrade("0004_rbac_refresh_tokens")
    assert invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes").exit_code == 0
    assert framework_row(url) == ["0003_hash_plaintext_passwords"]
    again = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes")
    assert again.exit_code == 1 and "Irreversible" in again.output and framework_row(url) == ["0003_hash_plaintext_passwords"]


def test_rb17_the_irreversible_list_matches_the_packaged_revisions() -> None:
    framework = MigrationService.for_scope(Path("."), "framework")
    found = {rev.revision for rev in framework.script.walk_revisions("base", "heads") if pf.downgrade_is_irreversible(Path(rev.path))}
    assert found == set(names.IRREVERSIBLE_FRAMEWORK_REVISIONS) == {"0003_hash_plaintext_passwords"}


def test_rb18_rb19_an_applied_project_requirement_blocks_the_framework_rollback(tmp_path, monkeypatch) -> None:
    source = requires(create_table_revision("p0001", None, "posts"), "0004_rbac_refresh_tokens")
    root, url = applied_project(tmp_path, monkeypatch, {"0001_posts.py": source})
    before = database_bytes(url)
    with Recorder() as rec:
        done = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--steps", "4", "--yes")
    assert done.exit_code == 1 and "p0001" in done.output and "0004_rbac_refresh_tokens" in done.output
    assert rec.writes == [] and database_bytes(url) == before
    # a requirement older than the undone range does not block
    older = requires(create_table_revision("p0001", None, "posts"), "0002_rename_password_hash")
    (root / "migrations" / "versions" / "0001_posts.py").write_text(older)
    allowed = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--steps", "4", "--yes")
    assert allowed.exit_code == 0, allowed.output
    assert framework_row(url) == ["0003_hash_plaintext_passwords"]


def test_rb20_an_applied_project_revision_without_its_file_fails_closed(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    (root / "migrations" / "versions" / "0002_notes.py").unlink()
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--scope", "framework", "--yes")
    assert done.exit_code == 1 and "p0002" in done.output and database_bytes(url) == before


def test_rb21_an_irreversible_project_revision_is_refused_but_the_ones_above_it_are_not(tmp_path, monkeypatch) -> None:
    revisions = {
        "0001_posts.py": create_table_revision("p0001", None, "posts"),
        "0002_notes.py": revision_source("p0002", "p0001", 'op.create_table("notes", sa.Column("id", sa.Integer(), primary_key=True))', 'raise NotImplementedError("no way back")'),
        "0003_tags.py": create_table_revision("p0003", "p0002", "tags"),
    }
    root, url = applied_project(tmp_path, monkeypatch, revisions)
    assert invoke(root, monkeypatch, "rollback", "--yes").exit_code == 0 and project_row(url) == ["p0002"]
    before = database_bytes(url)
    with Recorder() as rec:
        refused = invoke(root, monkeypatch, "rollback", "--yes")
    assert refused.exit_code == 1 and "Irreversible" in refused.output and rec.writes == [] and database_bytes(url) == before


def test_rb22_a_failing_downgrade_is_reported_redacted_with_the_reread_state(tmp_path, monkeypatch) -> None:
    revisions = {
        "0001_posts.py": create_table_revision("p0001", None, "posts"),
        "0002_bad.py": revision_source("p0002", "p0001", "pass", 'raise RuntimeError("down boom password=hunter2")'),
    }
    root, url = applied_project(tmp_path, monkeypatch, revisions)
    done = invoke(root, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 1 and "Rollback failed" in done.output and "hunter2" not in done.output and str(tmp_path) not in done.output
    assert "Current revision: p0002" in done.output and project_row(url) == ["p0002"]


def test_rb23_nothing_to_roll_back(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    MigrationService.for_scope(root, "framework").upgrade("head")
    before = database_bytes(url)
    done = invoke(root, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 1 and "Nothing to roll back" in done.output and database_bytes(url) == before


# ---- expected-current guard (D-4) -----------------------------------------------------------------------------------


def test_rb26_a_head_that_changes_while_waiting_for_the_lock_aborts_the_rollback(tmp_path, monkeypatch) -> None:
    import sqlite3

    root, url = applied_project(tmp_path, monkeypatch, THREE)
    real = runtime.acquire_migration_lock

    def racing(connection, **kwargs):  # another runner advances the project head while this one waits for the lock
        with sqlite3.connect(url.removeprefix("sqlite:///")) as other:
            other.execute("UPDATE alembic_version_blogapp SET version_num = 'p0002'")
        return real(connection, **kwargs)

    monkeypatch.setattr(runtime, "acquire_migration_lock", racing)
    done = invoke(root, monkeypatch, "rollback", "--yes")
    assert done.exit_code == 1 and "changed while waiting" in done.output and "Nothing was changed" in done.output
    assert project_row(url) == ["p0002"] and "tags" in sqlite_tables(url)  # p0003 was NOT undone relative to the new head


def test_rb27_the_guard_matches_mismatches_and_is_optional() -> None:
    runtime.verify_expected_current(("p0002",), None)  # absent: legacy behaviour
    runtime.verify_expected_current(("b", "a"), ("a", "b"))
    with pytest.raises(runtime.MigrationRuntimeError, match="changed while waiting"):
        runtime.verify_expected_current(("p0001",), ("p0002",))


# ---- migrate:reset -----------------------------------------------------------------------------------------------------


def test_rb28_reset_defaults_to_the_project_scope(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    done = invoke(root, monkeypatch, "migrate:reset", "--yes")
    assert done.exit_code == 0, done.output
    assert project_row(url) == [] and framework_row(url) == [FRAMEWORK_HEAD] and not ({"posts", "notes"} & sqlite_tables(url))


def test_rb28_the_typed_word_is_still_required_interactively(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    wrong = invoke(root, monkeypatch, "migrate:reset", input="y\nnope\n")
    assert wrong.exit_code == 1 and project_row(url) == ["p0002"]
    right = invoke(root, monkeypatch, "migrate:reset", input="y\nreset\n")
    assert right.exit_code == 0 and project_row(url) == []


def test_rb29_a_reset_that_cannot_finish_changes_nothing(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    for scope in ("all", "framework"):
        with Recorder() as rec:
            done = invoke(root, monkeypatch, "migrate:reset", "--scope", scope, "--yes")
        assert done.exit_code == 1 and "Irreversible" in done.output and rec.writes == []
        assert database_bytes(url) == before and project_row(url) == ["p0002"]


def test_rb30_a_reversible_framework_range_can_be_reset(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    MigrationService.for_scope(root, "framework").upgrade("0002_rename_password_hash")
    done = invoke(root, monkeypatch, "migrate:reset", "--scope", "framework", "--yes")
    assert done.exit_code == 0, done.output
    assert framework_row(url) == []


def test_rb31_reset_is_blocked_in_production_for_every_scope(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    set_production(monkeypatch)
    before = database_bytes(url)
    for scope in ("project", "framework", "all"):
        done = invoke(root, monkeypatch, "migrate:reset", "--scope", scope, "--yes")
        assert done.exit_code == 1 and "disabled" in done.output
    assert database_bytes(url) == before


def test_rb32_declined_reset_changes_nothing(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch)
    before = database_bytes(url)
    assert invoke(root, monkeypatch, "migrate:reset", input="n\n").exit_code == 1
    assert invoke(root, monkeypatch, "migrate:reset", input="").exit_code == 1
    assert database_bytes(url) == before


def test_reset_with_nothing_applied_does_nothing(tmp_path, monkeypatch) -> None:
    root, url = applied_project(tmp_path, monkeypatch, apply=False)
    done = invoke(root, monkeypatch, "migrate:reset", "--yes")
    assert done.exit_code == 0 and "Nothing to reset" in done.output
