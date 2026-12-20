"""The contract every rate limiter backend implements.

Methods are synchronous and thread-safe; ``blocking = True`` tells the manager the backend does
network I/O so it is run off the event loop. Keys are complete, already-prefixed strings.
"""

import abc
from typing import ClassVar

from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy
from fastapi_modular_framework.rate_limiting.results import RateLimitResult


class RateLimiter(abc.ABC):
    driver: ClassVar[str] = "abstract"
    blocking: ClassVar[bool] = False

    @abc.abstractmethod
    def consume(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        """Atomically try to take ``cost`` (default ``policy.cost``) tokens from ``key``'s bucket."""

    @abc.abstractmethod
    def get_status(self, key: str, policy: RateLimitPolicy) -> RateLimitResult:
        """The bucket's state without consuming anything (``allowed`` = a request would pass now)."""

    @abc.abstractmethod
    def reset(self, key: str) -> bool:
        """Forget one key (it starts full again). ``False`` if it was not tracked."""

    @abc.abstractmethod
    def clear(self) -> int:
        """Forget every key owned by this limiter (its prefix only); returns how many."""

    @abc.abstractmethod
    def check(self) -> None:
        """Verify the backend works (raise :class:`RateLimitBackendError` otherwise). Changes no limits."""

    def close(self) -> None:
        """Release resources (idempotent)."""
