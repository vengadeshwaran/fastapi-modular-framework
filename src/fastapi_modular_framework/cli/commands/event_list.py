"""event:list - show the configured event listeners (read-only)."""

import logging

import typer

from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import get_settings
from fastapi_modular_framework.events.dispatcher import EventDispatcher
from fastapi_modular_framework.events.exceptions import EventException


def event_list() -> None:
    """List registered listeners in execution order (read-only).

    Builds the application (without starting it) and reads its dispatcher.
    """
    try:
        settings = get_settings()
        logging.disable(logging.INFO)  # keep the output free of boot logs
        try:
            app = create_application(settings)
        finally:
            logging.disable(logging.NOTSET)
        dispatcher = app.state.container.resolve(EventDispatcher)
    except EventException as exc:
        console.error(exc.message)
        raise typer.Exit(EXIT_FAILURE) from exc
    console.info("Event System")
    console.info()
    console.info(f"Enabled: {'yes' if settings.EVENTS_ENABLED else 'no'}")
    console.info(f"Auto-discovery: {'on' if settings.EVENT_AUTO_DISCOVERY else 'off'}")
    console.info(f"Failure policy: {settings.EVENT_LISTENER_FAILURE_POLICY}")
    console.info()
    registered = dispatcher.registered()
    if not registered:
        console.info("No listeners registered.")
        return
    console.info("Listeners (execution order):")
    for info in registered:
        console.info(f"  [{info.kind}] {info.subscription} -> {info.listener} (priority {info.priority})")


SPEC = CommandSpec(
    name="event:list",
    callback=event_list,
    help="List registered event listeners.",
)
