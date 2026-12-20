"""Build a :class:`QueueManager` from application settings."""

from typing import Any

from sqlalchemy.orm import sessionmaker

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Resolver
from fastapi_modular_framework.queue.drivers import create_driver
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.retry import RetryPolicy


def create_queue_manager(settings: Settings, resolver: Resolver | None = None) -> QueueManager:
    """Create a manager with its own driver; nothing connects yet."""
    session_factory: Any = None
    if settings.QUEUE_DRIVER == "database":
        if resolver is None:
            raise ValueError("The database queue driver needs the application's container.")
        session_factory = resolver.resolve(sessionmaker)
    return QueueManager(
        create_driver(settings, session_factory),
        default_queue=settings.QUEUE_DEFAULT,
        retry=RetryPolicy(settings.QUEUE_MAX_ATTEMPTS, settings.QUEUE_RETRY_AFTER),
        default_timeout=settings.QUEUE_JOB_TIMEOUT,
    )
