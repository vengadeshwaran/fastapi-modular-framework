"""make:listener - generate an event listener class."""

import typer

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import ListenerGenerator


def make_listener(
    name: str = name_argument(),
    event: str = typer.Option(
        None, "--event", "-e", help="Event class to listen for, e.g. UserRegistered."
    ),
    force: bool = force_option(),
) -> None:
    """Generate app/events/listeners/send_welcome_email_listener.py.

    With --event the listener is typed for that event and declares it for
    automatic discovery. Nothing is registered automatically.
    """

    class _BoundListenerGenerator(ListenerGenerator):
        pass

    _BoundListenerGenerator.event = event
    run_make(_BoundListenerGenerator, name, force)


SPEC = CommandSpec(
    name="make:listener",
    callback=make_listener,
    help="Create a new event listener.",
)
