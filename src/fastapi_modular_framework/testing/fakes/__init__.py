"""Test doubles that follow the production contracts (no Redis, SMTP, S3 or workers needed)."""

from fastapi_modular_framework.testing.fakes.cache import FakeCache
from fastapi_modular_framework.testing.fakes.events import FakeEventDispatcher
from fastapi_modular_framework.testing.fakes.notifications import FakeNotificationManager
from fastapi_modular_framework.testing.fakes.queue import FakeQueue, FakeQueueDriver
from fastapi_modular_framework.testing.fakes.rate_limiter import FakeRateLimiter, use_rate_limiter
from fastapi_modular_framework.testing.fakes.scheduler import FakeScheduler
from fastapi_modular_framework.testing.fakes.storage import FakeStorage

__all__ = [
    "FakeCache",
    "FakeEventDispatcher",
    "FakeNotificationManager",
    "FakeQueue",
    "FakeQueueDriver",
    "FakeRateLimiter",
    "FakeScheduler",
    "FakeStorage",
    "use_rate_limiter",
]
