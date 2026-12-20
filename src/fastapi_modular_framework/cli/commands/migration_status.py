"""migrate:status - read-only comparison of database and migration scripts."""

import json

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error, scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migration_plan import parse_scope, require_project_scope
from fastapi_modular_framework.cli.services.migration_preflight import ensure_project_files_valid
from fastapi_modular_framework.cli.services.migration_scopes import load_project_scope
from fastapi_modular_framework.cli.services.migrations import MigrationService, MigrationStatus
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.migration_report import print_status, status_dict
from fastapi_modular_framework.cli.utils.paths import find_manage_root

SCOPE_HELP = "Which migrations to show: all, framework or project."


def migration_status(
    scope: str = scope_option("all", SCOPE_HELP),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Show current/latest revision plus applied and pending migrations."""
    with exit_on_error():
        scope = parse_scope(scope)
        root = find_manage_root()
        framework = MigrationService.for_project(root)  # rejects a configured-but-broken project setup
        has_project = load_project_scope(root) is not None
        if scope == "project":
            require_project_scope(has_project)
        project = MigrationService.for_scope(root, "project") if has_project else None
        if project is not None:
            ensure_project_files_valid(project, framework)
        sections: list[tuple[str, MigrationStatus]] = []
        if scope in ("all", "framework"):
            sections.append(("framework", framework.status()))
        if project is not None and scope in ("all", "project"):
            sections.append(("project", project.status()))

    if json_output:
        typer.echo(json.dumps({"scopes": [status_dict(name, status) for name, status in sections]}, indent=2))
        return
    console.info("Database Migration Status")
    for name, status in sections:
        if has_project:
            console.info()
            console.info(f"{name.capitalize()} migrations")
        print_status(status)


SPEC = CommandSpec(
    name="migrate:status",
    callback=migration_status,
    help="Show the database migration status.",
)
