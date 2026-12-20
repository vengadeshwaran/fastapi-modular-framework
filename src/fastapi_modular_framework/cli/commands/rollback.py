"""rollback - downgrade migrations of ONE scope (one step by default), with confirmation and production protection."""

import typer

from fastapi_modular_framework.cli.commands.runner import ask_confirmation, exit_on_error, scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migration_plan import confirm_rollback
from fastapi_modular_framework.cli.services.migrations import execute_rollback, prepare_rollback
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.cli.utils.paths import find_manage_root

SCOPE_HELP = (
    "framework or project (never 'all'). Default: the project scope when project migrations are configured, else the framework. "
    "Rolling back the framework scope is blocked completely in production."
)


def rollback(
    scope: str | None = scope_option(None, SCOPE_HELP),
    steps: int | None = typer.Option(None, "--steps", min=1, help="Number of migrations to roll back (default 1)."),
    to: str | None = typer.Option(None, "--to", help="Roll back to this earlier revision of the chosen scope (or 'base' for the project)."),
    confirm_revision: str | None = typer.Option(
        None, "--confirm-revision", help="The target revision, typed again. In production a project rollback requires it together with --yes."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Roll back the latest migration(s) of one scope with ``alembic downgrade``.

    Downgrades can drop tables/columns and the data in them, and some
    migrations are irreversible. Always back up first.
    """
    with exit_on_error():
        prepared = prepare_rollback(find_manage_root(), scope, steps=steps, to=to)
        plan = prepared.plan
        console.info(f"Scope: {plan.scope}")
        console.info(f"Current revision: {', '.join(plan.current)}")
        console.info(f"Target revision: {plan.target}")
        console.info(f"Rolling back {len(plan.undo)} migration(s) to: {plan.target}")
        for info in plan.undo:
            console.info(f"  ← {info.revision}  {info.message}")
        console.warning("Rolling back can permanently delete data stored by those migrations.")

        def ask_typed(target: str) -> str:
            try:
                return typer.prompt(f"Production: type the target revision ({target}) to confirm", default="", show_default=False)
            except typer.Abort:
                return ""

        proceed = confirm_rollback(
            production=prepared.production,
            scope=plan.scope,
            target=plan.target,
            yes=yes,
            confirm_revision=confirm_revision,
            ask_yes=lambda: ask_confirmation("Proceed with rollback?"),
            ask_typed=ask_typed,
        )
        if not proceed:
            console.info("Aborted. Nothing was changed.")
            raise typer.Exit(EXIT_FAILURE)
        final = execute_rollback(prepared)
    console.success("Rollback completed successfully!")
    console.info(f"Current revision: {', '.join(final) or 'base'}")


SPEC = CommandSpec(
    name="rollback",
    callback=rollback,
    help="Roll back the last migration of one scope (asks for confirmation).",
)
