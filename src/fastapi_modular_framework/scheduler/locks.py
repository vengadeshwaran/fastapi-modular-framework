"""Distributed locks: the backend contract and the async lock manager.

A lock is **atomic** (one winner among concurrent callers), **owned** (only the
holder's unique token can renew or release it) and **expiring** (a crashed holder
never blocks others for longer than the TTL). The manager keeps long-running
holders alive by renewing the lock in the background.

Guarantees are those of the backend (see the README): a lock is a *mutual
exclusion hint with a lease*, not a fencing token. A holder paused longer than the
TTL (GC pause, frozen VM, network partition) can lose its lock while still
running, so tasks must be idempotent - this is at-least-once, never exactly-once.
"""

import abc
import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import uuid

from fastapi_modular_framework.scheduler.exceptions import LockError

logger = logging.getLogger(__name__)

UTC = timezone.utc


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """Naive datetimes read back from SQLite are UTC; aware ones are converted."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@dataclass(frozen=True)
class LockLease:
    """Proof of ownership. ``token`` is unique per acquisition and never logged."""

    key: str
    token: str = field(repr=False)


class LockBackend(abc.ABC):
    """Storage for locks. All methods are blocking (the manager runs them in a thread)."""

    name: str = "abstract"

    @abc.abstractmethod
    def acquire(self, key: str, ttl: float) -> LockLease | None:
        """Atomically take ``key`` for ``ttl`` seconds; ``None`` if someone else holds it.

        An expired lock counts as free. Raises :class:`LockError` when the backend fails.
        """

    @abc.abstractmethod
    def renew(self, lease: LockLease, ttl: float) -> bool:
        """Extend the lease by ``ttl`` seconds from now, only if ``lease`` still owns the key."""

    @abc.abstractmethod
    def release(self, lease: LockLease) -> bool:
        """Delete the lock only if ``lease`` still owns it (never someone else's)."""

    @abc.abstractmethod
    def clear(self, prefix: str = "") -> int:
        """Delete locks whose key starts with ``prefix`` (operator action); returns the count."""

    def purge(self) -> int:
        """Remove expired entries (housekeeping); returns how many."""
        return 0

    @abc.abstractmethod
    def ping(self) -> None:
        """Raise :class:`LockError` if the backend is unreachable."""

    def close(self) -> None:
        """Release resources (idempotent)."""


def new_token() -> str:
    return uuid.uuid4().hex


def expiry(now: datetime, ttl: float) -> datetime:
    return now + timedelta(seconds=ttl)


@dataclass
class HeldLock:
    """A lock held through :meth:`LockManager.hold`."""

    lease: LockLease
    lost: asyncio.Event = field(default_factory=asyncio.Event)  # set when renewal proves we no longer own it


class LockManager:
    """Async facade over a :class:`LockBackend`."""

    def __init__(self, backend: LockBackend) -> None:
        self.backend = backend

    async def acquire(self, key: str, ttl: float) -> LockLease | None:
        return await asyncio.to_thread(self.backend.acquire, key, ttl)

    async def release(self, lease: LockLease) -> bool:
        return await asyncio.to_thread(self.backend.release, lease)

    async def renew(self, lease: LockLease, ttl: float) -> bool:
        return await asyncio.to_thread(self.backend.renew, lease, ttl)

    @asynccontextmanager
    async def hold(
        self, key: str, ttl: float, *, renew_every: float | None = None
    ) -> AsyncIterator[HeldLock | None]:
        """Hold ``key`` for the ``with`` body, renewing it; yields ``None`` if it is taken.

        Backend failures while acquiring raise :class:`LockError` (the caller decides
        to fail closed). Renewal failures are logged and retried; a *definitive* loss
        (we no longer own the key) sets ``held.lost``. Release errors are logged only.
        """
        lease = await self.acquire(key, ttl)
        if lease is None:
            yield None
            return
        held = HeldLock(lease)
        interval = renew_every if renew_every is not None else max(ttl / 3, 0.05)
        renewer = asyncio.create_task(self._renew_loop(held, ttl, interval))
        try:
            yield held
        finally:
            renewer.cancel()
            try:
                await renewer
            except asyncio.CancelledError:
                pass
            try:
                await asyncio.shield(self.release(lease))
            except LockError:
                logger.warning("Could not release scheduler lock; it will expire on its own.")

    async def _renew_loop(self, held: HeldLock, ttl: float, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                if not await self.renew(held.lease, ttl):
                    held.lost.set()
                    logger.error("A scheduler lock was lost while its task was running (expired or taken over).")
                    return
            except LockError:
                logger.warning("Scheduler lock renewal failed; will retry.")


Clock = Callable[[], datetime]
