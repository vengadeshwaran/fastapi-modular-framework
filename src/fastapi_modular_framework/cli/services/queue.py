"""Runtime for queue CLI commands: the application's own providers and container.

Workers and queue commands build the application through the normal factory
(``create_application``), so they use exactly the same providers, settings and
trusted job list as the web process, and clean up through the same shutdown path.
Nothing runs a migration; no web server is started.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import logging

from fastapi_modular_framework.cli.utils.errors import CLIError
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.provider import ServiceProvider
from fastapi_modular_framework.queue.manager import QueueManager


class QueueCLIError(CLIError):
    """Queue command cannot run (disabled / unavailable)."""


@dataclass
class QueueRuntime:
    manager: QueueManager
    container: Container
    settings: Settings


@contextmanager
def open_runtime(
    settings: Settings,
    *,
    quiet: bool = True,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> Iterator[QueueRuntime]:
    """Boot the application, yield its queue manager, shut everything down."""
    if not settings.QUEUE_ENABLED:
        raise QueueCLIError("The queue is disabled. Set QUEUE_ENABLED=true to use it.")
    if quiet:
        logging.disable(logging.INFO)  # keep command output free of boot logs
    try:
        app = create_application(settings, provider_classes=provider_classes)
    finally:
        if quiet:
            logging.disable(logging.NOTSET)
    container: Container = app.state.container
    try:
        yield QueueRuntime(container.resolve(QueueManager), container, settings)
    finally:
        app.state.providers.shutdown_all()
        container.close()
