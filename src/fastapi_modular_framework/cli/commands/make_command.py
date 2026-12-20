"""make:command - generate a custom CLI command."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import CommandGenerator


def make_command(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/cli/commands/send_report.py from a name like SendReport.

    Existing files are never overwritten unless --force is given. The result
    is not registered automatically.
    """
    run_make(CommandGenerator, name, force)


SPEC = CommandSpec(
    name="make:command",
    callback=make_command,
    help="Create a new custom CLI command.",
)
