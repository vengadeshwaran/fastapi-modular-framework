"""CLI application factory and entry point."""

import typer

from typing import Any

from fastapi_modular_framework.cli.registry import get_command_specs, register_commands

APP_HELP = "Framework command line tool (inspired by Laravel Artisan)."


def create_cli(settings: Any = None) -> typer.Typer:
    """Build the Typer application with the commands of the modules loaded for ``settings``."""
    cli = typer.Typer(
        name="manage.py",
        help=APP_HELP,
        no_args_is_help=True,
        add_completion=False,
        rich_markup_mode=None,
        pretty_exceptions_enable=False,
    )
    register_commands(cli, get_command_specs(settings))
    return cli


def __getattr__(name: str) -> Any:
    """``cli`` (the Typer app) is built on first access, not at import: building it imports the
    command modules of the configured modules, which importing this module must not do."""
    if name == "cli":
        return create_cli()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    """Run the CLI."""
    from fastapi_modular_framework.framework.modules import ModuleError

    try:
        cli = create_cli()
    except ModuleError as exc:  # invalid FRAMEWORK_MODULES: a clear message, not a traceback
        typer.echo(f"Configuration error: {exc}", err=True)
        raise SystemExit(2) from None
    try:
        cli()
    except ModuleError as exc:  # e.g. the project's settings/provider factory cannot be loaded
        typer.echo(f"Configuration error: {exc}", err=True)
        raise SystemExit(2) from None
