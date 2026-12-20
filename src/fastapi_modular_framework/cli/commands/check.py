"""check - deployment readiness checks."""

import json

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.deploy_check import FAIL, PASS, WARN, run_deploy_checks
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE, EXIT_USAGE

_COLORS = {PASS: typer.colors.GREEN, WARN: typer.colors.YELLOW, FAIL: typer.colors.RED}


def check(
    deploy: bool = typer.Option(False, "--deploy", help="Run the deployment readiness checks."),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable output (for CI)."),
) -> None:
    """Check whether the current configuration is safe to deploy.

    Exits 1 when a deployment-blocking check fails. Read-only; never prints secrets.
    """
    if not deploy:
        console.error("Nothing to check. Use `check --deploy` for the deployment readiness checks.")
        raise typer.Exit(EXIT_USAGE)
    report = run_deploy_checks()
    if json_output:
        typer.echo(json.dumps(report.as_dict(), indent=2))
    else:
        console.info(f"Deployment check ({report.environment})")
        console.info()
        for item in report.checks:
            typer.secho(f"[{item.status}] {item.id} - {item.message}", fg=_COLORS[item.status])
            if item.hint and item.status != PASS:
                console.info(f"       hint: {item.hint}")
        s = report.summary
        console.info()
        console.info(f"{s['pass']} passed, {s['warn']} warnings, {s['fail']} failed")
    if not report.ok:
        raise typer.Exit(EXIT_FAILURE)


SPEC = CommandSpec(name="check", callback=check, help="Run deployment readiness checks (check --deploy).")
