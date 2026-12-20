"""notification:check and notification:channels (read-only; secrets are never printed)."""

import asyncio

import typer

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.notifications import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.core.config import get_settings


def _configured(value: object) -> str:
    return "configured" if value else "not set"


def notification_channels() -> None:
    """List enabled channels, their drivers and the registered notifications."""
    settings = get_settings()
    if not settings.NOTIFICATIONS_ENABLED:
        console.info("Notifications are disabled (NOTIFICATIONS_ENABLED=false); no channels are active.")
        return
    with exit_on_error(), open_runtime(settings) as rt:
        drivers = {"database": "sqlalchemy", "mail": settings.MAIL_DRIVER, "sms": settings.SMS_DRIVER, "push": settings.PUSH_DRIVER}
        names = rt.manager.channels.names()
        console.info(f"Channels ({len(names)}):")
        for name in names:
            default = "  (default)" if name == settings.NOTIFICATION_DEFAULT_CHANNEL else ""
            console.info(f"  {name}  driver={drivers.get(name) or 'custom'}{default}")
        registered = rt.manager.registry.names()
        console.info(f"Registered notifications ({len(registered)}):")
        for name in registered:
            console.info(f"  {name}")
        mode = "queued by default" if settings.NOTIFICATION_QUEUE_ENABLED else "sent immediately by default"
        console.info(f"Delivery: {mode}")


def notification_check() -> None:
    """Check configuration and every enabled channel (read-only; may open one connection per channel)."""
    settings = get_settings()
    console.info("Notification Check")
    console.info()
    console.info(f"Enabled: {'yes' if settings.NOTIFICATIONS_ENABLED else 'no'}")
    console.info(f"Default channel: {settings.NOTIFICATION_DEFAULT_CHANNEL}")
    console.info(f"Queue: {'enabled' if settings.NOTIFICATION_QUEUE_ENABLED else 'disabled'}")
    console.info(f"Delivery timeout: {settings.NOTIFICATION_DELIVERY_TIMEOUT}s  Max payload: {settings.NOTIFICATION_MAX_PAYLOAD_SIZE} bytes")
    console.info(f"Mail: driver={settings.MAIL_DRIVER or 'off'}"
                 + (f" host={settings.MAIL_HOST}:{settings.MAIL_PORT} password={_configured(settings.MAIL_PASSWORD)}" if settings.MAIL_DRIVER else ""))
    console.info(f"SMS: driver={settings.SMS_DRIVER or 'off'}  Push: driver={settings.PUSH_DRIVER or 'off'}")
    if not settings.NOTIFICATIONS_ENABLED:
        console.info()
        console.info("Notifications are disabled; nothing else to check.")
        return
    problems = 0
    with exit_on_error(), open_runtime(settings) as rt:
        for channel, ok, message in asyncio.run(rt.manager.check()):
            if ok:
                console.info(f"Channel {channel}: OK")
            else:
                problems += 1
                console.error(f"Channel {channel}: Failed ({message})")
    console.info()
    if problems:
        console.error(f"{problems} problem(s) found.")
        raise typer.Exit(EXIT_FAILURE)
    console.success("All checks passed.")


CHECK_SPEC = CommandSpec(name="notification:check", callback=notification_check, help="Check notification configuration and channels.")
CHANNELS_SPEC = CommandSpec(name="notification:channels", callback=notification_channels, help="List enabled notification channels.")
