"""migrate:check - read-only validation of the framework and project migrations (STEP 9 Phase 3.5)."""

import json

import typer

from fastapi_modular_framework.cli.commands.runner import scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migration_plan import parse_scope
from fastapi_modular_framework.cli.services.migration_validation import validate
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import CLIError
from fastapi_modular_framework.cli.utils.migration_report import print_check
from fastapi_modular_framework.cli.utils.paths import find_manage_root


def migrate_check(
    scope: str = scope_option("all", "Which migrations to check: all, framework or project."),
    models: bool = typer.Option(False, "--models", help="Also import the project's models and compare them with the migrations."),
    offline: bool = typer.Option(False, "--offline", help="Skip the database checks (static checks only)."),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Validate migration files, ownership and (unless --offline) database state. Read-only; exit 1 on any error."""
    try:
        scope = parse_scope(scope)
        root = find_manage_root()
    except CLIError as exc:
        console.error(str(exc))
        raise typer.Exit(exc.exit_code) from exc
    report = validate(root, scope, models=models, offline=offline)
    if json_output:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        print_check(report)
    if not report.ok:
        raise typer.Exit(1)


SPEC = CommandSpec(
    name="migrate:check",
    callback=migrate_check,
    help="Validate migrations without running them.",
)
