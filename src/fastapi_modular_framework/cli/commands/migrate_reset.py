"""migrate:reset - downgrade every migration to base (DESTRUCTIVE).

This is deliberately *not* a database reset. It never drops the database,
schema or tables itself and never deletes migration files: it only runs each
migration's own ``downgrade()`` in reverse order through Alembic, which drops
whatever those migrations created (and the data inside). Irreversible
migrations stop the process.
"""

import typer

from fastapi_modular_framework.cli.commands.runner import ask_confirmation, exit_on_error, scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.database import backend_label
from fastapi_modular_framework.cli.services.migrations import execute_reset, prepare_reset
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.cli.utils.paths import find_manage_root
from fastapi_modular_framework.core.config import get_settings

CONFIRM_WORD = "reset"

WARNING = """\
DANGER: this downgrades ALL migrations back to an empty schema.

  * Every table created by the migrations (and ALL DATA in them) is dropped.
  * It is NOT the same as 'rollback': rollback undoes the last step; reset undoes everything.
  * It is NOT a database drop: the database itself and migration files are kept,
    and migrations marked irreversible will stop the process.
  * Back up your data first. This cannot be undone."""


def migrate_reset(
    scope: str | None = scope_option(
        None, "project, framework or all. Default: the project scope when project migrations are configured, else the framework. Disabled in production."
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Confirm non-interactively. Required without a terminal."
    ),
) -> None:
    """Downgrade all migrations to base. DESTRUCTIVE: drops migrated tables and data."""
    with exit_on_error():
        settings = get_settings()
        prepared = prepare_reset(find_manage_root(), scope)  # production block and irreversible/requirement pre-flight
        if not any(s.current for s in prepared.scopes):
            console.info("Nothing to reset: the database has no applied migrations.")
            return

        console.warning(WARNING)
        for item in prepared.scopes:
            console.info(f"Database: {backend_label(settings)}  |  Scope: {item.name}  |  Current revision: {', '.join(item.current) or 'base'}")
        if not yes and not _typed_confirmation():
            console.info("Aborted. Nothing was changed.")
            raise typer.Exit(EXIT_FAILURE)

        final = execute_reset(prepared)
    console.success("All migrations rolled back.")
    for name, revisions in final.items():
        console.info(f"{name.capitalize()} current revision: {', '.join(revisions) or 'base'}")


def _typed_confirmation() -> bool:
    """Require typing the word 'reset'; no terminal means 'no'."""
    if not ask_confirmation("This is destructive. Do you want to continue?"):
        return False
    try:
        answer = typer.prompt(f"Type '{CONFIRM_WORD}' to confirm", default="", show_default=False)
    except typer.Abort:
        return False
    return answer.strip() == CONFIRM_WORD


SPEC = CommandSpec(
    name="migrate:reset",
    callback=migrate_reset,
    help="DANGEROUS: roll back ALL migrations (drops migrated tables and data).",
)
