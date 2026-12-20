"""db:check - verify the configured database is reachable."""

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.database import backend_label, check_connection
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, DatabaseConnectionError
from fastapi_modular_framework.core.config import get_settings


def database_check() -> None:
    """Connect with the application's database settings and run ``SELECT 1``."""
    settings = get_settings()
    console.info("Database Connection")
    try:
        backend = check_connection(settings)
    except DatabaseConnectionError as exc:
        console.info("Status: Failed")
        console.info(f"Database: {backend_label(settings)}")
        console.info("Connection: Unsuccessful")
        console.error(str(exc))
        raise typer.Exit(EXIT_FAILURE) from exc
    console.info("Status: Connected")
    console.info(f"Database: {backend}")
    console.info("Connection: Successful")


SPEC = CommandSpec(
    name="db:check",
    callback=database_check,
    help="Check the database connection.",
)
