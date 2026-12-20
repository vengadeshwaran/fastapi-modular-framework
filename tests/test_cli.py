"""Tests for the ``manage.py`` command line interface."""

from pathlib import Path
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli import __version__
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.registry import COMMANDS, get_command_specs, register_commands

REAL_ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


@pytest.fixture
def cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "manage.py").write_text("")
    (tmp_path / "app").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def invoke(*args: str):  # type: ignore[no-untyped-def]
    return runner.invoke(create_cli(), list(args))


# ---- general commands --------------------------------------------------------


def test_help_lists_all_commands() -> None:
    result = invoke("--help")
    assert result.exit_code == 0
    for name in ("list", "version", "make:controller", "make:model", "make:service", "make:repository"):
        assert name in result.output


def test_no_arguments_shows_help() -> None:
    assert "Usage" in invoke().output


def test_version_command() -> None:
    result = invoke("version")
    assert result.exit_code == 0
    assert f"Framework CLI {__version__}" in result.output


def test_list_command_shows_registry_contents() -> None:
    result = invoke("list")
    assert result.exit_code == 0
    for spec in get_command_specs():
        assert spec.name in result.output and spec.help in result.output


def test_unknown_command_exits_with_usage_error() -> None:
    result = invoke("make:nothing")
    assert result.exit_code == 2
    assert "No such command" in result.output


def test_subcommand_help() -> None:
    result = invoke("make:service", "--help")
    assert result.exit_code == 0 and "--force" in result.output


# ---- registry -----------------------------------------------------------------


def test_registry_names_are_unique() -> None:
    names = [s.display_name for s in COMMANDS]
    assert len(names) == len(set(names))


def test_registry_rejects_duplicates() -> None:
    import typer

    spec = CommandSpec("dup", lambda: None, "x")
    with pytest.raises(ValueError, match="Duplicate"):
        register_commands(typer.Typer(), (spec, spec))


def test_registry_supports_nested_commands() -> None:
    import typer

    app = typer.Typer(rich_markup_mode=None)
    register_commands(
        app,
        (
            CommandSpec("hello", lambda: typer.echo("hi"), "Say hi.", group="demo"),
            CommandSpec("bye", lambda: typer.echo("bye"), "Say bye.", group="demo"),
        ),
    )
    assert runner.invoke(app, ["demo", "hello"]).output.strip() == "hi"
    assert "bye" in runner.invoke(app, ["demo", "--help"]).output


# ---- make:* commands ---------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "name", "expected", "label"),
    [
        ("make:controller", "ProductController", "app/controllers/product_controller.py", "Controller"),
        ("make:model", "Product", "app/models/product.py", "Model"),
        ("make:service", "ProductService", "app/services/product_service.py", "Service"),
        ("make:repository", "ProductRepository", "app/repositories/product_repository.py", "Repository"),
    ],
)
def test_make_commands_create_files(cli_project: Path, command: str, name: str, expected: str, label: str) -> None:
    result = invoke(command, name)
    assert result.exit_code == 0, result.output
    assert f"✔ {label} created successfully!" in result.output
    assert f"File:\n{expected}" in result.output
    assert (cli_project / expected).is_file()


def test_make_duplicate_is_blocked_with_warning_and_exit_1(cli_project: Path) -> None:
    assert invoke("make:service", "ProductService").exit_code == 0
    target = cli_project / "app/services/product_service.py"
    target.write_text("# edited\n")
    result = invoke("make:service", "ProductService")
    assert result.exit_code == 1
    assert "already exists" in result.output and "--force" in result.output
    assert target.read_text() == "# edited\n"


@pytest.mark.parametrize("flag", ["--force", "-f"])
def test_make_force_overwrites(cli_project: Path, flag: str) -> None:
    invoke("make:service", "ProductService")
    target = cli_project / "app/services/product_service.py"
    target.write_text("# edited\n")
    result = invoke("make:service", "ProductService", flag)
    assert result.exit_code == 0 and "overwritten successfully" in result.output
    assert "class ProductService" in target.read_text()


@pytest.mark.parametrize("bad", ["../evil", "a/b", "1abc", "class", "", "Prod uct!"])
def test_make_invalid_names_exit_2_and_write_nothing(cli_project: Path, bad: str) -> None:
    result = invoke("make:model", bad)
    assert result.exit_code == 2
    assert "✖" in result.output
    assert not (cli_project / "app/models").exists()
    assert not (cli_project.parent / "evil.py").exists()


def test_make_outside_a_project_fails_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = invoke("make:model", "Product")
    assert result.exit_code == 1
    assert "Project root not found" in result.output
    assert not (tmp_path / "app").exists()


def test_make_works_from_a_subdirectory(cli_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sub = cli_project / "app"
    monkeypatch.chdir(sub)
    assert invoke("make:model", "Product").exit_code == 0
    assert (cli_project / "app/models/product.py").is_file()


def test_missing_name_argument_is_a_usage_error() -> None:
    assert invoke("make:model").exit_code == 2


# ---- real entry point -----------------------------------------------------------


def test_manage_py_runs_as_a_script() -> None:
    proc = subprocess.run(
        [sys.executable, "manage.py", "list"],
        cwd=REAL_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0
    assert "make:controller" in proc.stdout


def test_manage_py_unknown_command_exit_code() -> None:
    proc = subprocess.run(
        [sys.executable, "manage.py", "bogus"],
        cwd=REAL_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 2


def test_cli_tests_left_real_project_untouched() -> None:
    assert not (REAL_ROOT / "src/fastapi_modular_framework/models/product.py").exists()
