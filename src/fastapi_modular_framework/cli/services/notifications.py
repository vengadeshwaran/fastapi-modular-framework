"""Runtime for notification CLI commands: the application's own providers and container."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING

from fastapi_modular_framework.cli.utils.errors import CLIError
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.provider import ServiceProvider

if TYPE_CHECKING:  # the notifications package is imported lazily
    from fastapi_modular_framework.notifications.manager import NotificationManager


class NotificationCLIError(CLIError):
    """A notification command cannot run (disabled, missing dependency, bad config)."""


@dataclass
class NotificationRuntime:
    manager: "NotificationManager"
    container: Container
    settings: Settings


@contextmanager
def open_runtime(
    settings: Settings,
    *,
    quiet: bool = True,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> Iterator[NotificationRuntime]:
    """Boot the application, yield the notification manager, shut everything down."""
    from fastapi_modular_framework.notifications.exceptions import NotificationException
    from fastapi_modular_framework.notifications.manager import NotificationManager

    if not settings.NOTIFICATIONS_ENABLED:
        raise NotificationCLIError("Notifications are disabled. Set NOTIFICATIONS_ENABLED=true to use them.")
    if quiet:
        logging.disable(logging.INFO)
    try:
        try:
            app = create_application(settings, provider_classes=provider_classes)
        except NotificationException as exc:
            raise NotificationCLIError(exc.message) from exc
    finally:
        if quiet:
            logging.disable(logging.NOTSET)
    container: Container = app.state.container
    try:
        yield NotificationRuntime(container.resolve(NotificationManager), container, settings)
    except NotificationException as exc:
        raise NotificationCLIError(exc.message) from exc
    finally:
        app.state.providers.shutdown_all()
        container.close()
