"""Shared error handling for database/migration commands."""

from collections.abc import Iterator
from contextlib import contextmanager

import typer

from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import CLIError


def ask_confirmation(question: str) -> bool:
    """Ask on the terminal; no input available counts as 'no'."""
    try:
        return typer.confirm(question, default=False)
    except typer.Abort:
        console.info()
        return False


@contextmanager
def exit_on_error() -> Iterator[None]:
    """Print a CLIError safely and exit with its code (nothing is swallowed:
    unexpected exceptions still propagate)."""
    try:
        yield
    except CLIError as exc:
        console.error(str(exc))
        raise typer.Exit(exc.exit_code) from exc


def scope_option(default: str | None, help: str) -> "typer.models.OptionInfo":  # noqa: A002
    """The one definition of ``--scope`` shared by every migration command (validation: ``migration_plan.parse_scope``)."""
    return typer.Option(default, "--scope", help=help)
