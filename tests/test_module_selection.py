"""STEP 8 Phase 5: module selection and dependency resolution for ``create:project``."""

from pathlib import Path
import random

import pytest
from typer.testing import CliRunner

import fastapi_modular_framework.cli.commands.create_project as create_project
from fastapi_modular_framework.cli.generators.module_selection import (
    MODULE_LABELS,
    ModuleSelectionError,
    SelectionCancelled,
    menu_lines,
    new_registry,
    parse_choice,
    parse_module_list,
    resolve_selection,
    selectable_modules,
)
from fastapi_modular_framework.cli.main import create_cli

runner = CliRunner()
RUNTIME = ("database", "auth", "cache", "events", "queue", "scheduler", "notifications", "storage", "rate_limiting")


def invoke(*args: str, input: str | None = None):
    return runner.invoke(create_cli(), ["create:project", *args], input=input)


@pytest.fixture
def tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(create_project, "is_interactive_terminal", lambda: True)


def modules_of(project: Path) -> list[str]:
    import json

    for line in (project / ".env.example").read_text().splitlines():
        if line.startswith("FRAMEWORK_MODULES="):
            return json.loads(line.partition("=")[2])
    raise AssertionError("FRAMEWORK_MODULES missing")


# ------------------------------------------------------------------ B. dependency resolution
def test_core_only_selection() -> None:
    selection = resolve_selection(())
    assert selection.modules == ("core",) and selection.added == () and selection.requested == ()


def test_auth_adds_database() -> None:
    selection = resolve_selection(["auth"])
    assert selection.modules == ("core", "database", "auth")
    assert selection.added == ("database",) and selection.requested == ("auth",)
    assert selection.selected == ("core", "auth")


def test_scheduler_adds_database_and_queue() -> None:
    selection = resolve_selection(["scheduler"])
    assert selection.modules == ("core", "database", "queue", "scheduler")
    assert selection.added == ("database", "queue")


def test_notifications_adds_database_only() -> None:
    assert resolve_selection(["notifications"]).modules == ("core", "database", "notifications")


def test_storage_adds_nothing() -> None:
    selection = resolve_selection(["storage"])
    assert selection.modules == ("core", "storage") and selection.added == ()


@pytest.mark.parametrize(
    ("module", "optional"),
    [("queue", {"events", "database"}), ("notifications", {"queue", "auth"}), ("storage", {"queue"}),
     ("rate_limiting", {"cache"}), ("events", {"queue"}), ("scheduler", {"events"})],
)
def test_optional_integrations_are_never_enabled(module: str, optional: set[str]) -> None:
    modules = set(resolve_selection([module]).modules)
    assert not optional & (modules - set(new_registry().get(module).requires) - {module})


def test_the_registry_is_the_only_resolver() -> None:
    registry = new_registry()
    for module in RUNTIME:
        assert resolve_selection([module]).modules == registry.resolve([module], include_dependencies=True)


def test_topological_order_is_preserved_whatever_the_input_order() -> None:
    expected = resolve_selection(list(RUNTIME)).modules
    registry = new_registry()
    position = {name: index for index, name in enumerate(expected)}
    for module in expected:
        assert all(position[dep] < position[module] for dep in registry.get(module).requires)
    for seed in range(20):
        shuffled = list(RUNTIME)
        random.Random(seed).shuffle(shuffled)
        assert resolve_selection(shuffled).modules == expected


def test_duplicates_and_case_are_harmless() -> None:
    assert resolve_selection(["Auth", "auth", "database", "AUTH"]).modules == ("core", "database", "auth")
    assert resolve_selection(["rate-limiting"]).modules == ("core", "rate_limiting")


def test_unknown_module_suggests_a_name() -> None:
    with pytest.raises(ModuleSelectionError, match=r"Unknown module 'authh'\. Did you mean 'auth'\?.*Available modules"):
        resolve_selection(["authh"])
    with pytest.raises(ModuleSelectionError, match="Did you mean 'database'"):
        resolve_selection(["databse"])


def test_testing_is_not_a_runtime_module() -> None:
    with pytest.raises(ModuleSelectionError, match="development and tests only"):
        resolve_selection(["testing"])
    assert "testing" not in selectable_modules()
    assert "core" not in selectable_modules()


def test_resolution_does_not_mutate_anything() -> None:
    registry = new_registry()
    before = registry.names()
    resolve_selection(["scheduler"], registry)
    assert registry.names() == before
    assert resolve_selection(["scheduler"]).modules == resolve_selection(["scheduler"]).modules


# ------------------------------------------------------------------------ menu and parsing
def test_the_menu_matches_the_specification() -> None:
    text = "\n".join(menu_lines())
    assert "FASTAPI PROJECT CONFIGURATION" in text and "=" * 50 in text
    assert "  1. Core" in text and "(Required)" in text
    expected = ["Database", "Authentication", "Cache", "Events", "Queue", "Scheduler", "Notifications", "Storage", "Rate Limiting"]
    for number, title in enumerate(expected, start=2):
        assert f"{number:>3}. {title}" in text
    assert "Press ENTER for Core Only." in text and "Press Q to cancel." in text
    assert "Testing" not in text


def test_every_selectable_module_has_a_label() -> None:
    assert set(selectable_modules()) <= set(MODULE_LABELS)
    assert tuple(selectable_modules()) == RUNTIME


def test_parse_choice() -> None:
    assert parse_choice("") == () and parse_choice("   ") == ()
    assert parse_choice("1") == ()  # core is always on
    assert parse_choice("2,3") == ("database", "auth")
    assert parse_choice("3 2") == ("auth", "database")
    assert parse_choice("2,2, 2") == ("database",)
    assert parse_choice("2,database,auth") == ("database", "auth")
    assert parse_choice("10") == ("rate_limiting",)


@pytest.mark.parametrize("text", ["q", "Q", " quit "])
def test_parse_choice_cancel(text: str) -> None:
    with pytest.raises(SelectionCancelled):
        parse_choice(text)


@pytest.mark.parametrize("text", ["0", "11", "-1", "99", "2,11", "foo", "testing", "2.5"])
def test_parse_choice_rejects_invalid_answers(text: str) -> None:
    with pytest.raises(ModuleSelectionError):
        parse_choice(text)


def test_parse_module_list() -> None:
    assert parse_module_list("") == () and parse_module_list("  ") == ()
    assert parse_module_list("database, Auth") == ("database", "auth")
    for bad in ("database,,auth", "database,", ",auth"):
        with pytest.raises(ModuleSelectionError, match="empty module name"):
            parse_module_list(bad)


# ---------------------------------------------------------------------- A. interactive flow
def test_interactive_blank_input_is_core_only(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="\n")
    assert result.exit_code == 0, result.output
    assert "FASTAPI PROJECT CONFIGURATION" in result.output and "Modules: core" in result.output
    assert modules_of(tmp_path / "blog-api") == ["core"]


def test_interactive_single_module_without_dependencies(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="4\n")
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "cache"]
    assert "Continue with this configuration?" not in result.output


def test_interactive_multiple_modules(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="4,5,9\n")
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "cache", "storage", "events"]  # registry order, not input order


def test_interactive_dependency_confirmation(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="3\ny\n")
    assert result.exit_code == 0, result.output
    for text in ("Selected modules:", "✓ core", "✓ auth", "Automatically added dependencies:", "+ database",
                 "Continue with this configuration? [Y/n]"):
        assert text in result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "auth"]


def test_interactive_default_answer_accepts_the_dependencies(tmp_path: Path, tty: None) -> None:
    assert invoke("BlogAPI", "--path", str(tmp_path), input="3\n\n").exit_code == 0
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "auth"]


def test_rejecting_the_dependencies_returns_to_the_menu(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="3\nn\n4\n")
    assert result.exit_code == 0, result.output
    assert result.output.count("FASTAPI PROJECT CONFIGURATION") == 2
    assert modules_of(tmp_path / "blog-api") == ["core", "cache"]


def test_invalid_input_shows_an_error_and_allows_a_retry(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="99\nauthh\n0\n4\n")
    assert result.exit_code == 0, result.output
    assert "'99' is not a valid choice" in result.output
    assert "Did you mean 'auth'?" in result.output
    assert result.output.count("Please try again.") == 3
    assert modules_of(tmp_path / "blog-api") == ["core", "cache"]


def test_interactive_duplicates_and_names(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input="2,2,database,1,4\n")
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "cache"]


@pytest.mark.parametrize("answer", ["q\n", "Q\n", "  q  \n", ""])  # "" = end of input (Ctrl+D)
def test_cancel_creates_nothing(tmp_path: Path, tty: None, answer: str) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), input=answer)
    assert result.exit_code == 1
    assert "Cancelled. No project was created." in result.output
    assert list(tmp_path.iterdir()) == []


def test_ctrl_c_creates_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import typer

    def interrupted() -> str:
        raise KeyboardInterrupt

    with pytest.raises(typer.Exit) as raised:
        create_project.run_create_project("BlogAPI", str(tmp_path), False, interactive=True, prompt=interrupted)
    assert raised.value.exit_code == 1 and list(tmp_path.iterdir()) == []

    # through the real prompt: Ctrl+C becomes a cancellation too
    monkeypatch.setattr(typer, "prompt", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(SelectionCancelled):
        create_project._prompt_choice()


def test_ctrl_c_during_the_confirmation_creates_nothing(tmp_path: Path, tty: None, monkeypatch: pytest.MonkeyPatch) -> None:
    import typer

    def abort(*_a, **_k):
        raise typer.Abort()

    monkeypatch.setattr(typer, "confirm", abort)
    result = invoke("BlogAPI", "--path", str(tmp_path), input="3\n")
    assert result.exit_code == 1 and "Cancelled" in result.output and list(tmp_path.iterdir()) == []


def test_a_bad_project_name_fails_before_any_question(tmp_path: Path, tty: None) -> None:
    result = invoke("1bad", "--path", str(tmp_path), input="3\n")
    assert result.exit_code == 2 and "FASTAPI PROJECT CONFIGURATION" not in result.output


def test_an_existing_target_fails_before_any_question(tmp_path: Path, tty: None) -> None:
    (tmp_path / "blog-api").mkdir()
    (tmp_path / "blog-api" / "keep.txt").write_text("x")
    result = invoke("BlogAPI", "--path", str(tmp_path), input="3\n")
    assert result.exit_code == 1 and "FASTAPI PROJECT CONFIGURATION" not in result.output
    assert (tmp_path / "blog-api" / "keep.txt").read_text() == "x"


# ----------------------------------------------------------------------------- C. CLI options
def test_modules_option(tmp_path: Path) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "database,auth,cache")
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "auth", "cache"]
    assert "Modules: core, database, auth, cache" in result.output


@pytest.mark.parametrize("value", ["core", ""])
def test_modules_core_only(tmp_path: Path, value: str) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", value)
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core"]


def test_modules_never_prompts_when_nothing_is_missing(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "database,auth")
    assert result.exit_code == 0 and "FASTAPI PROJECT CONFIGURATION" not in result.output


def test_modules_with_missing_dependencies_asks_in_a_terminal(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "auth", input="y\n")
    assert result.exit_code == 0, result.output
    assert "+ database" in result.output and modules_of(tmp_path / "blog-api") == ["core", "database", "auth"]


def test_no_interaction_with_yes(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "auth", "--no-interaction", "--yes")
    assert result.exit_code == 0, result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "auth"]
    assert "added automatically: database" in result.output


def test_no_interaction_without_yes_fails_safely(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "scheduler", "--no-interaction")
    assert result.exit_code == 2
    assert "database, queue" in result.output and "--yes" in result.output and "--modules" in result.output
    assert list(tmp_path.iterdir()) == []


def test_no_interaction_without_modules_is_core_only_and_never_prompts(tmp_path: Path, tty: None, monkeypatch: pytest.MonkeyPatch) -> None:
    import typer

    def forbidden(*_a, **_k):
        raise AssertionError("prompted")

    monkeypatch.setattr(typer, "prompt", forbidden)
    monkeypatch.setattr(typer, "confirm", forbidden)
    result = invoke("BlogAPI", "--path", str(tmp_path), "--no-interaction")
    assert result.exit_code == 0 and modules_of(tmp_path / "blog-api") == ["core"]
    result = invoke("OtherAPI", "--path", str(tmp_path), "--no-interaction", "--modules", "storage")
    assert result.exit_code == 0 and modules_of(tmp_path / "other-api") == ["core", "storage"]


def test_yes_alone_still_shows_the_menu_in_a_terminal(tmp_path: Path, tty: None) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--yes", input="3\n")
    assert result.exit_code == 0, result.output
    assert "Continue with this configuration?" not in result.output
    assert modules_of(tmp_path / "blog-api") == ["core", "database", "auth"]


def test_without_a_terminal_the_command_is_backward_compatible(tmp_path: Path) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path))  # no tty: no prompt, core only (as before Phase 5)
    assert result.exit_code == 0, result.output
    assert "FASTAPI PROJECT CONFIGURATION" not in result.output
    assert modules_of(tmp_path / "blog-api") == ["core"]


@pytest.mark.parametrize(
    ("modules", "message"),
    [("authh", "Did you mean 'auth'"), ("testing", "development and tests only"),
     ("database,,auth", "empty module name"), ("nope", "Available modules: core, database")],
)
def test_invalid_modules_are_rejected_with_help(tmp_path: Path, modules: str, message: str) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path), "--modules", modules)
    assert result.exit_code == 2 and message in result.output
    assert list(tmp_path.iterdir()) == []


def test_path_and_force_keep_their_behavior(tmp_path: Path) -> None:
    (tmp_path / "blog-api").mkdir()
    refused = invoke("BlogAPI", "--path", str(tmp_path), "--modules", "cache")
    assert refused.exit_code == 1 and "--force" in refused.output
    assert invoke("BlogAPI", "--path", str(tmp_path), "--modules", "cache", "--force").exit_code == 0
    assert modules_of(tmp_path / "blog-api") == ["core", "cache"]
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "f.txt").write_text("keep")
    assert invoke("Full", "--path", str(tmp_path), "--modules", "cache", "--force").exit_code == 1
    assert (tmp_path / "full" / "f.txt").read_text() == "keep"
    assert invoke("X", "--path", "../x", "--modules", "cache").exit_code == 2


def test_help_documents_the_new_options() -> None:
    result = invoke("--help")
    assert result.exit_code == 0
    flat = " ".join(result.output.split())
    for text in ("--modules", "--no-interaction", "--yes", "--modules database,auth",
                 "--modules scheduler --no-interaction --yes", "never are"):
        assert text in flat
