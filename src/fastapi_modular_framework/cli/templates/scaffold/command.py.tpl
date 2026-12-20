"""{{ command_name }} - {{ human }} command.

Not registered automatically. To enable it add to the CLI command registry (``cli/registry.py`` of the framework)::

    from {{ app_package }}.cli.commands import {{ snake }}

    COMMANDS = (..., {{ snake }}.SPEC)

Then run: ``python manage.py {{ command_name }} --help``
"""

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.utils import console


def {{ snake }}(
    target: str = typer.Argument(..., help="What this command works on."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would happen."),
) -> None:
    """Describe what the {{ human }} command does."""
    if dry_run:
        console.info(f"[dry run] would run {{ command_name }} for {target}")
        return
    # TODO: implement the command. Keep it thin: call a service for real work.
    console.success(f"{{ command_name }} finished for {target}")


SPEC = CommandSpec(
    name="{{ command_name }}",
    callback={{ snake }},
    help="{{ name }} (edit this description).",
)
