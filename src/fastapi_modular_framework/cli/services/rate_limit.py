"""Runtime for rate limit CLI commands: the application's own providers and container."""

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

if TYPE_CHECKING:  # the rate limiting package is imported lazily
    from fastapi_modular_framework.rate_limiting.manager import RateLimitManager


class RateLimitCLIError(CLIError):
    """A notification command cannot run (disabled, missing dependency, bad config)."""


@dataclass
class RateLimitRuntime:
    manager: "RateLimitManager"
    container: Container
    settings: Settings


@contextmanager
def open_runtime(
    settings: Settings,
    *,
    quiet: bool = True,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> Iterator[RateLimitRuntime]:
    """Boot the application, yield the rate limit manager, shut everything down."""
    from fastapi_modular_framework.rate_limiting.exceptions import RateLimitException
    from fastapi_modular_framework.rate_limiting.manager import RateLimitManager

    if not settings.RATE_LIMIT_ENABLED:
        raise RateLimitCLIError("RateLimits are disabled. Set RATE_LIMIT_ENABLED=true to use it.")
    if quiet:
        logging.disable(logging.INFO)
    try:
        try:
            app = create_application(settings, provider_classes=provider_classes)
        except RateLimitException as exc:
            raise RateLimitCLIError(exc.message) from exc
    finally:
        if quiet:
            logging.disable(logging.NOTSET)
    container: Container = app.state.container
    try:
        yield RateLimitRuntime(container.resolve(RateLimitManager), container, settings)
    except RateLimitException as exc:
        raise RateLimitCLIError(exc.message) from exc
    finally:
        app.state.providers.shutdown_all()
        container.close()
