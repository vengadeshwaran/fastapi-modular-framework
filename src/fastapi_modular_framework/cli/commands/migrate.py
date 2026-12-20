"""migrate - apply pending Alembic migrations (framework first, then the project's own)."""

from fastapi_modular_framework.cli.commands.runner import exit_on_error, scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migration_plan import parse_scope
from fastapi_modular_framework.cli.services.migration_scopes import load_project_scope
from fastapi_modular_framework.cli.services.migrations import MigrationStatus, run_migrate
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.paths import find_manage_root

SCOPE_HELP = "Which migrations to run: all (framework, then project), framework or project."


def migrate(scope: str = scope_option("all", SCOPE_HELP)) -> None:
    """Run all pending migrations (``alembic upgrade head``).

    ``--sql`` (offline SQL output) is intentionally not offered: migration
    0003 hashes existing passwords and refuses offline mode.
    """
    with exit_on_error():
        scope = parse_scope(scope)
        root = find_manage_root()
        sectioned = load_project_scope(root) is not None and scope in ("all", "project")

        def announce(name: str, status: MigrationStatus) -> None:
            if sectioned:
                console.info(f"{name.capitalize()} migrations:")
            console.info(f"Running {len(status.pending)} pending migration(s):")
            for info in status.pending:
                console.info(f"  → {info.revision}  {info.message}")

        outcome = run_migrate(root, scope, announce=announce)

    for warning in outcome.warnings:
        console.warning(warning)
    if sectioned:
        for run in outcome.runs:
            if not run.pending:
                console.info(f"{run.scope.capitalize()} migrations: nothing to migrate (current revision: {', '.join(run.after) or 'base'}).")
    if not any(run.pending for run in outcome.runs):
        console.info("Nothing to migrate. The database is up to date.")
        if not sectioned:
            console.info(f"Current revision: {', '.join(outcome.runs[0].after) or 'base'}")
        return
    console.success("Migrations completed successfully!")
    for run in outcome.runs:
        label = f"{run.scope.capitalize()} current revision" if sectioned else "Current revision"
        console.info(f"{label}: {', '.join(run.after) or 'base'}")


SPEC = CommandSpec(
    name="migrate",
    callback=migrate,
    help="Run pending database migrations.",
)
