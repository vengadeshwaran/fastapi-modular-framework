"""Lock backends. Modules are imported lazily by :func:`create_lock_backend`, so the
Redis client and the SQLAlchemy models load only for the configured driver."""

from collections.abc import Callable
from typing import Any

from fastapi_modular_framework.scheduler.exceptions import SchedulerConfigurationError
from fastapi_modular_framework.scheduler.locks import LockBackend

SUPPORTED_LOCK_DRIVERS = ("database", "redis", "memory")


def create_lock_backend(settings: Any, session_factory: Callable[[], Any] | None = None) -> LockBackend:
    """Create the backend named by ``settings.SCHEDULER_LOCK_DRIVER`` (never connects)."""
    name = settings.SCHEDULER_LOCK_DRIVER
    if name == "memory":
        from fastapi_modular_framework.scheduler.drivers.memory import MemoryLockBackend

        return MemoryLockBackend()
    if name == "database":
        if session_factory is None:
            raise SchedulerConfigurationError("The database lock driver needs a session factory.")
        from fastapi_modular_framework.scheduler.drivers.database import DatabaseLockBackend

        return DatabaseLockBackend(session_factory)
    if name == "redis":
        from fastapi_modular_framework.scheduler.drivers.redis import RedisLockBackend

        return RedisLockBackend(
            prefix=f"{settings.CACHE_PREFIX}_schedule",
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            password=settings.REDIS_PASSWORD.get_secret_value() or None,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        )
    raise SchedulerConfigurationError(
        f"Unsupported SCHEDULER_LOCK_DRIVER. Supported drivers: {', '.join(SUPPORTED_LOCK_DRIVERS)}."
    )
