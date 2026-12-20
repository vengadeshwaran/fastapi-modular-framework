"""Runtime for storage CLI commands: the application's own providers and container."""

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

if TYPE_CHECKING:  # the storage package is imported lazily
    from fastapi_modular_framework.storage.manager import StorageManager


class StorageCLIError(CLIError):
    """A notification command cannot run (disabled, missing dependency, bad config)."""


@dataclass
class StorageRuntime:
    manager: "StorageManager"
    container: Container
    settings: Settings


@contextmanager
def open_runtime(
    settings: Settings,
    *,
    quiet: bool = True,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> Iterator[StorageRuntime]:
    """Boot the application, yield the storage manager, shut everything down."""
    from fastapi_modular_framework.storage.exceptions import StorageException
    from fastapi_modular_framework.storage.manager import StorageManager

    if not settings.STORAGE_ENABLED:
        raise StorageCLIError("Storage is disabled. Set STORAGE_ENABLED=true to use them.")
    if quiet:
        logging.disable(logging.INFO)
    try:
        try:
            app = create_application(settings, provider_classes=provider_classes)
        except StorageException as exc:
            raise StorageCLIError(exc.message) from exc
    finally:
        if quiet:
            logging.disable(logging.NOTSET)
    container: Container = app.state.container
    try:
        yield StorageRuntime(container.resolve(StorageManager), container, settings)
    except StorageException as exc:
        raise StorageCLIError(exc.message) from exc
    finally:
        app.state.providers.shutdown_all()
        container.close()
