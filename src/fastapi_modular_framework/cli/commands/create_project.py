"""create:project - generate a new project (``python manage.py create:project BlogAPI``).

Module selection: interactive menu (a terminal, no ``--no-interaction``), ``--modules`` or, when nothing is
chosen and no one can be asked, core only (the safe default). Dependencies are resolved by the framework's
module registry before anything is written.
"""

from collections.abc import Callable
from pathlib import Path
import sys

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators.module_selection import (
    ModuleSelection,
    ModuleSelectionError,
    SelectionCancelled,
    menu_lines,
    parse_choice,
    parse_module_list,
    resolve_selection,
    selection_summary,
)
from fastapi_modular_framework.cli.generators.project import ProjectGenerator, resolve_destination
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, CLIError
from fastapi_modular_framework.cli.utils.project_names import parse_project_name


def is_interactive_terminal() -> bool:
    """True when both stdin and stdout are terminals (a seam the tests replace)."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def create_project(
    name: str = typer.Argument(..., metavar="PROJECT_NAME", help="Project name, e.g. BlogAPI, blog-api or blog_api."),
    path: str = typer.Option(
        None,
        "--path",
        "-p",
        help="Directory to create the project in (default: the current directory). '~' is expanded; '..' is refused.",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="Allow generating into an existing EMPTY directory. Never overwrites or deletes anything.",
    ),
    modules: str = typer.Option(
        None,
        "--modules",
        "-m",
        help=(
            "Comma-separated framework modules, e.g. database,auth,cache. Required dependencies are added "
            "automatically; optional integrations never are. 'core' or '' means core only. "
            "Without it, a terminal gets an interactive menu. "
            "Examples: --modules database,auth | --modules scheduler --no-interaction --yes"
        ),
    ),
    no_interaction: bool = typer.Option(
        False, "--no-interaction", "-n", help="Never prompt. Without --modules the project is core only."
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Accept the automatically resolved required dependencies without asking."
    ),
) -> None:
    """Create a new project directory (kebab-case) with a minimal, working application.

    Examples:

      python manage.py create:project BlogAPI

      python manage.py create:project BlogAPI --modules database,auth

      python manage.py create:project BlogAPI --modules scheduler --no-interaction --yes
    """
    run_create_project(name, path, force, modules=modules, no_interaction=no_interaction, yes=yes)


def _show(lines: tuple[str, ...]) -> None:
    for line in lines:
        console.info(line)


def _ask_yes(question: str) -> bool:
    try:
        return typer.confirm(question, default=True)
    except typer.Abort:
        raise SelectionCancelled from None


def _prompt_choice() -> str:
    try:
        return typer.prompt("Modules", default="", show_default=False)
    except (typer.Abort, KeyboardInterrupt, EOFError):
        raise SelectionCancelled from None


def choose_modules(
    modules: str | None,
    *,
    interactive: bool,
    yes: bool,
    prompt: Callable[[], str] = _prompt_choice,
    ask: Callable[[str], bool] = _ask_yes,
) -> ModuleSelection:
    """Decide the final module set (raises :class:`SelectionCancelled` or :class:`ModuleSelectionError`)."""
    requested = parse_module_list(modules) if modules is not None else None
    if requested is not None:
        selection = resolve_selection(requested)
        if _confirm_for(selection, interactive=interactive, yes=yes, ask=ask, show=True):
            return selection
        # a rejected resolution in an interactive session returns to the menu below
    elif not interactive:
        return resolve_selection(())  # safe default: core only

    while True:
        _show(menu_lines())
        console.info()
        try:
            selection = resolve_selection(parse_choice(prompt()))
        except ModuleSelectionError as exc:
            console.error(str(exc))
            console.info("Please try again.")
            console.info()
            continue
        console.info()
        if _confirm_for(selection, interactive=True, yes=yes, ask=ask, show=True):
            return selection


def _confirm_for(
    selection: ModuleSelection, *, interactive: bool, yes: bool, ask: Callable[[str], bool], show: bool
) -> bool:
    """Show the final selection and get the dependency confirmation (``--yes`` or the user's answer)."""
    if not selection.added:
        if interactive and show:
            _show(selection_summary(selection))
            console.info()
        return True
    if not yes and not interactive:
        raise ModuleSelectionError(
            f"The selected modules need these required modules as well: {', '.join(selection.added)}.\n"
            f"Add them to --modules, or pass --yes to accept them automatically."
        )
    if interactive and show:
        _show(selection_summary(selection))
        console.info()
    return True if yes else ask("Continue with this configuration?")


def run_create_project(
    name: str,
    path: str | None,
    force: bool,
    *,
    cwd: Path | None = None,
    modules: str | None = None,
    no_interaction: bool = False,
    yes: bool = False,
    interactive: bool | None = None,
    prompt: Callable[[], str] = _prompt_choice,
    ask: Callable[[str], bool] = _ask_yes,
) -> None:
    try:
        destination = resolve_destination(path, cwd=cwd)
        # Fail on a bad name or an existing target before asking any question.
        ProjectGenerator(destination).check_target(destination / parse_project_name(name).slug, force=force)

        if interactive is None:
            interactive = not no_interaction and is_interactive_terminal()
        elif no_interaction:
            interactive = False
        try:
            selection = choose_modules(modules, interactive=interactive, yes=yes, prompt=prompt, ask=ask)
        except (SelectionCancelled, KeyboardInterrupt):  # 'q', Ctrl+C or end of input
            console.info()
            console.warning("Cancelled. No project was created.")
            raise typer.Exit(EXIT_FAILURE) from None
        result = ProjectGenerator(destination, modules=selection.modules).generate(name, force=force)
    except CLIError as exc:
        console.error(str(exc))
        raise typer.Exit(exc.exit_code) from exc

    console.success(f"Project '{result.names.title}' created.")
    console.info()
    console.info(f"Location: {result.target}")
    console.info(f"Modules: {', '.join(result.modules)}")
    if selection.added:
        console.info(f"  (added automatically: {', '.join(selection.added)})")
    console.info("Files:")
    for relative in result.files:
        console.info(f"  {result.names.slug}/{relative}")
    console.info()
    console.info("Next steps:")
    console.info(f"  cd {result.target}")
    console.info("  python -m venv venv && source venv/bin/activate")
    console.info("  pip install -r requirements.txt   # installs the framework from its package index")
    console.info("  cp .env.example .env")
    console.info(f"  uvicorn {result.names.package}.main:app --reload")


SPEC = CommandSpec(
    name="create:project",
    callback=create_project,
    help="Create a new project.",
)
