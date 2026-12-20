"""make:migration - create an Alembic revision (a project revision in the project's own ``migrations/`` directory)."""

from pathlib import Path

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.migrations import create_project_migration
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.paths import find_manage_root


def make_migration(
    message: str = typer.Argument(..., metavar="MESSAGE", help="e.g. create_products_table"),
    empty: bool = typer.Option(
        False,
        "--empty",
        help="Create an empty revision instead of autogenerating from the models "
        "(does not need a database connection).",
    ),
) -> None:
    """Create a new migration with ``alembic revision`` (autogenerate by default)."""
    with exit_on_error():
        root = find_manage_root().resolve()
        script, created = create_project_migration(root, message, empty=empty)
    path = Path(script.path).resolve()
    display = path.relative_to(root) if path.is_relative_to(root) else path
    if created is not None:
        console.info("Project migrations were initialised (first migration of this project):")
        for name in created.created:
            console.info(f"  {name}")
        console.info()
    console.success("Migration created successfully!")
    console.info()
    console.info(f"Revision: {script.revision}")
    console.info("File:")
    console.info(display.as_posix())
    if not empty:
        console.info()
        console.warning("Review the generated migration before applying it; autogenerate cannot detect everything (renames, data changes).")


SPEC = CommandSpec(
    name="make:migration",
    callback=make_migration,
    help="Create a new Alembic migration.",
)
