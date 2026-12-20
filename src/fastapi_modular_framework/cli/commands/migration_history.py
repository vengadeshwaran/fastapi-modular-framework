"""migrate:history - list migration scripts in order (no database access)."""

import json

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error, scope_option
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migration_plan import parse_scope, require_project_scope
from fastapi_modular_framework.cli.services.migration_preflight import ensure_project_files_valid
from fastapi_modular_framework.cli.services.migration_scopes import load_project_scope
from fastapi_modular_framework.cli.services.migrations import MigrationService, RevisionInfo
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.migration_report import history_dict, print_history
from fastapi_modular_framework.cli.utils.paths import find_manage_root

SCOPE_HELP = "Which migrations to show: all, framework or project."


def migration_history(
    scope: str = scope_option("all", SCOPE_HELP),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Show every migration: order, revision, parent(s) and message."""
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
        sections: list[tuple[str, list[RevisionInfo]]] = []
        if scope in ("all", "framework"):
            sections.append(("framework", framework.history()))
        if project is not None and scope in ("all", "project"):
            sections.append(("project", project.history()))

    if json_output:
        typer.echo(json.dumps({"scopes": [history_dict(name, history) for name, history in sections]}, indent=2))
        return
    for name, history in sections:
        if has_project:
            console.info(f"{name.capitalize()} migrations")
        print_history(history)


SPEC = CommandSpec(
    name="migrate:history",
    callback=migration_history,
    help="Show the migration history.",
)
