"""make - interactive generator menu (or ``make TYPE NAME`` for scripts)."""

import sys

import typer
from rich.console import Console
from rich.table import Table

from fastapi_modular_framework.cli.commands.make_targets import MAKE_TARGETS, MakeTarget, find_target
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_USAGE

MAX_ATTEMPTS = 3
EXIT_INTERRUPTED = 130  # conventional exit status for Ctrl+C


def stdin_is_interactive() -> bool:
    """True when a person can answer prompts (separate function so tests can patch it)."""
    return sys.stdin.isatty()


def print_menu() -> None:
    """Show the numbered list of generators."""
    table = Table(title="What would you like to generate?", show_lines=False)
    table.add_column("#", justify="right")
    table.add_column("Type")
    table.add_column("Command", style="dim")
    for number, target in enumerate(MAKE_TARGETS, start=1):
        table.add_row(str(number), target.label, f"manage.py {target.command}")
    Console().print(table)


def _ask_target() -> MakeTarget:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        answer = typer.prompt("Select an option", default="", show_default=False)
        target = find_target(answer)
        if target is not None:
            return target
        console.warning(
            f"Invalid selection '{answer.strip()[:30]}'. "
            f"Enter a number 1-{len(MAKE_TARGETS)} or a name like 'crud'."
        )
    console.error("Too many invalid selections.")
    raise typer.Exit(EXIT_USAGE)


def make_menu(
    kind: str = typer.Argument(None, metavar="[TYPE]", help="e.g. crud, model, controller."),
    name: str = typer.Argument(None, metavar="[NAME]", help="Name to generate."),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing files."),
) -> None:
    """Pick what to generate from a menu (interactive terminals only).

    Non-interactive use: ``manage.py make crud Product``.
    """
    try:
        if kind is not None:
            target = find_target(kind)
            if target is None:
                console.error(f"Unknown type '{kind[:30]}'. Run 'manage.py make' to see the options.")
                raise typer.Exit(EXIT_USAGE)
            if name is None and not stdin_is_interactive():
                console.error(f"A name is required: manage.py make {target.key} NAME")
                raise typer.Exit(EXIT_USAGE)
            target.run(name or typer.prompt(f"{target.label} name"), force)
            return

        if not stdin_is_interactive():
            console.error(
                "The interactive menu needs a terminal. "
                "Use 'manage.py make TYPE NAME' or a make:* command instead."
            )
            print_menu()
            raise typer.Exit(EXIT_USAGE)

        print_menu()
        target = _ask_target()
        chosen = name or typer.prompt(f"{target.label} name")
        target.run(chosen, force)
    except (KeyboardInterrupt, typer.Abort):
        console.info()
        console.info("Cancelled. Nothing was generated.")
        raise typer.Exit(EXIT_INTERRUPTED) from None


SPEC = CommandSpec(
    name="make",
    callback=make_menu,
    help="Interactive menu to generate code.",
)
