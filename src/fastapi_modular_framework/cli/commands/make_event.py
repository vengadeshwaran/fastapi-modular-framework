"""make:event - generate an event class."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import EventGenerator


def make_event(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/events/user_registered.py from a name like UserRegistered.

    Existing files are never overwritten unless --force is given.
    """
    run_make(EventGenerator, name, force)


SPEC = CommandSpec(
    name="make:event",
    callback=make_event,
    help="Create a new event class.",
)
