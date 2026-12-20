"""Runtime for scheduler CLI commands: the application's own providers and container.

Like the queue commands, these boot the application through ``create_application``
(same providers, settings and task definitions as the web process) and shut it down
cleanly. They never run migrations and never start a web server.
"""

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

if TYPE_CHECKING:  # the scheduler package is imported lazily, only when a scheduler command runs
    from fastapi_modular_framework.scheduler.scheduler import Scheduler


class SchedulerCLIError(CLIError):
    """A scheduler command cannot run (disabled, missing dependency, backend down)."""


@dataclass
class SchedulerRuntime:
    scheduler: "Scheduler"
    container: Container
    settings: Settings


@contextmanager
def open_runtime(
    settings: Settings,
    *,
    quiet: bool = True,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> Iterator[SchedulerRuntime]:
    """Boot the application, yield the scheduler, shut everything down."""
    from fastapi_modular_framework.scheduler.exceptions import SchedulerException
    from fastapi_modular_framework.scheduler.scheduler import Scheduler

    if not settings.SCHEDULER_ENABLED:
        raise SchedulerCLIError("The scheduler is disabled. Set SCHEDULER_ENABLED=true to use it.")
    if quiet:
        logging.disable(logging.INFO)  # keep command output free of boot logs
    try:
        try:
            app = create_application(settings, provider_classes=provider_classes)
        except SchedulerException as exc:
            raise SchedulerCLIError(exc.message) from exc
    finally:
        if quiet:
            logging.disable(logging.NOTSET)
    container: Container = app.state.container
    try:
        yield SchedulerRuntime(container.resolve(Scheduler), container, settings)
    except SchedulerException as exc:
        raise SchedulerCLIError(exc.message) from exc
    finally:
        app.state.providers.shutdown_all()
        container.close()
