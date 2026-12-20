"""Queue drivers. Driver modules are imported lazily by :func:`create_driver`,
so neither the Redis client nor the SQLAlchemy models load unless that driver
is configured."""

from collections.abc import Callable
from typing import Any

from fastapi_modular_framework.queue.contracts import QueueDriver
from fastapi_modular_framework.queue.exceptions import QueueConfigurationError

SUPPORTED_DRIVERS = ("database", "redis")


def create_driver(settings: Any, session_factory: Callable[[], Any] | None = None) -> QueueDriver:
    """Create the driver named by ``settings.QUEUE_DRIVER`` (never connects)."""
    name = settings.QUEUE_DRIVER
    if name == "database":
        if session_factory is None:
            raise QueueConfigurationError("The database queue driver needs a session factory.")
        from fastapi_modular_framework.queue.drivers.database import DatabaseQueueDriver

        return DatabaseQueueDriver(session_factory)
    if name == "redis":
        from fastapi_modular_framework.queue.drivers.redis import RedisQueueDriver

        return RedisQueueDriver(
            prefix=f"{settings.CACHE_PREFIX}_queue",
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            password=settings.REDIS_PASSWORD.get_secret_value() or None,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        )
    raise QueueConfigurationError(
        f"Unsupported QUEUE_DRIVER. Supported drivers: {', '.join(SUPPORTED_DRIVERS)}."
    )
