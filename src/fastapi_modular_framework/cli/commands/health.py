"""health - read-only framework health check."""

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.health import HealthChecker, Status
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.cli.utils.paths import find_project_layout


_COLORS = {
    Status.OK: typer.colors.GREEN,
    Status.WARN: typer.colors.YELLOW,
    Status.FAIL: typer.colors.RED,
    Status.SKIP: typer.colors.BRIGHT_BLACK,
}


def health() -> None:
    """Check Python, configuration, structure, database and migrations.

    Read-only: never runs migrations or changes the database.
    """
    with exit_on_error():
        report = HealthChecker(find_project_layout()).run()

    console.info("Framework Health Check")
    console.info()
    for result in report.results:
        line = f"[{result.status.value}] {result.name}"
        if result.detail and result.status is not Status.OK:
            line += f" - {result.detail}"
        elif result.detail:
            line += f" ({result.detail})"
        typer.secho(line, fg=_COLORS[result.status])
    console.info()
    console.info(f"Overall Status: {report.overall}")
    if not report.healthy:
        raise typer.Exit(EXIT_FAILURE)


SPEC = CommandSpec(
    name="health",
    callback=health,
    help="Run a read-only framework health check.",
)
