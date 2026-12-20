"""make:notification - generate a notification class."""

from fastapi_modular_framework.cli.commands.make_common import force_option, name_argument, run_make
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.generators import NotificationGenerator


def make_notification(
    name: str = name_argument(),
    force: bool = force_option(),
) -> None:
    """Generate app/notification_types/welcome_notification.py from a name like Welcome.

    Existing files are never overwritten unless --force is given. The class is not
    registered automatically (add it to NotificationServiceProvider.NOTIFICATIONS).
    """
    run_make(NotificationGenerator, name, force)


SPEC = CommandSpec(
    name="make:notification",
    callback=make_notification,
    help="Create a new notification class.",
)
