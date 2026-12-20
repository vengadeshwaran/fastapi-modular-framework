"""Public cache API.

``CacheManager`` is what application code depends on. It adds, on top of any
:class:`~fastapi_modular_framework.cache.contracts.CacheDriver`:

* key validation and the configurable key prefix,
* TTL validation and a configurable default TTL,
* JSON serialization (see :mod:`fastapi_modular_framework.cache.serialization`),
* ``remember()`` with in-process stampede protection.

The API is synchronous, like the rest of the framework's data layer. Use it
from ``def`` endpoints/services (FastAPI runs those in a thread pool); from an
``async def`` endpoint wrap calls in ``run_in_threadpool`` when using Redis.
"""

from collections.abc import Callable
import math
import re
import threading
from typing import Any, Final, TypeVar

from fastapi_modular_framework.cache.contracts import CacheDriver
from fastapi_modular_framework.cache.exceptions import InvalidCacheArgumentError
from fastapi_modular_framework.cache.serialization import deserialize, serialize

T = TypeVar("T")

MAX_KEY_LENGTH: Final = 200
KEY_PATTERN: Final = re.compile(r"^[A-Za-z0-9_\-.:/@]+$")
PREFIX_PATTERN: Final = re.compile(r"^[A-Za-z0-9_\-.]{1,64}$")
_SEPARATOR: Final = ":"


class _Default:
    """Sentinel type: 'use the configured default TTL'."""

    def __repr__(self) -> str:
        return "DEFAULT_TTL"


DEFAULT_TTL: Final = _Default()
TTLArg = float | None | _Default



def validate_prefix(prefix: str) -> str:
    """Return ``prefix`` if it is safe to embed in every key, else raise."""
    if not isinstance(prefix, str) or not PREFIX_PATTERN.match(prefix):
        raise InvalidCacheArgumentError(
            "Cache prefix must be 1-64 characters of letters, digits, '_', '-' or '.'."
        )
    return prefix


def validate_ttl(ttl: object) -> float:
    """Return ``ttl`` as seconds, rejecting non-numbers, bools, NaN/inf and <= 0."""
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)):
        raise InvalidCacheArgumentError("TTL must be a number of seconds, or None for no expiry.")
    if not math.isfinite(ttl) or ttl <= 0:
        raise InvalidCacheArgumentError("TTL must be a positive, finite number of seconds.")
    return float(ttl)


class CacheManager:
    """Prefix/TTL/serialization-aware facade over one driver."""

    def __init__(
        self,
        driver: CacheDriver,
        *,
        prefix: str = "app",
        default_ttl: float | None = 300,
    ) -> None:
        self._driver = driver
        self._prefix = validate_prefix(prefix)
        self._default_ttl = None if default_ttl is None else validate_ttl(default_ttl)
        self._remember_locks: dict[str, tuple[threading.Lock, int]] = {}
        self._remember_guard = threading.Lock()

    # -- introspection -------------------------------------------------------------

    @property
    def driver(self) -> CacheDriver:
        return self._driver

    @property
    def driver_name(self) -> str:
        return self._driver.name

    @property
    def prefix(self) -> str:
        return self._prefix

    @property
    def default_ttl(self) -> float | None:
        return self._default_ttl

    def __repr__(self) -> str:
        return f"CacheManager(driver={self.driver_name!r}, prefix={self._prefix!r})"

    # -- validation helpers -----------------------------------------------------------

    def _key(self, key: str) -> str:
        if not isinstance(key, str) or not key:
            raise InvalidCacheArgumentError("Cache key must be a non-empty string.")
        if len(key) > MAX_KEY_LENGTH:
            raise InvalidCacheArgumentError(f"Cache key is longer than {MAX_KEY_LENGTH} characters.")
        if not KEY_PATTERN.match(key):
            raise InvalidCacheArgumentError(
                "Cache key may only contain letters, digits and _ - . : / @ "
                "(no spaces, control characters or wildcards)."
            )
        return f"{self._prefix}{_SEPARATOR}{key}"

    def _ttl(self, ttl: TTLArg) -> float | None:
        if isinstance(ttl, _Default):
            return self._default_ttl
        if ttl is None:
            return None
        return validate_ttl(ttl)

    @staticmethod
    def _amount(amount: object) -> int:
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise InvalidCacheArgumentError("Amount must be an integer.")
        return amount

    # -- public API ----------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Return the cached value, or ``default`` when missing/expired."""
        raw = self._driver.get(self._key(key))
        return default if raw is None else deserialize(raw)

    def set(self, key: str, value: Any, ttl: TTLArg = DEFAULT_TTL) -> None:
        """Store ``value``. ``ttl`` is seconds; ``None`` means never expire;
        omitted means the configured default."""
        full_key = self._key(key)
        ttl_seconds = self._ttl(ttl)
        self._driver.set(full_key, serialize(value), ttl_seconds)

    def has(self, key: str) -> bool:
        """Return whether a live entry exists (a cached ``None`` counts)."""
        return self._driver.exists(self._key(key))

    def delete(self, key: str) -> bool:
        """Remove ``key``; return whether it existed."""
        return self._driver.delete(self._key(key))

    def clear(self) -> int:
        """Remove every entry under this manager's prefix; return the count.

        Other prefixes (and other data in the same Redis database) are untouched.
        """
        return self._driver.clear(f"{self._prefix}{_SEPARATOR}")

    def remember(self, key: str, callback: Callable[[], T], ttl: TTLArg = DEFAULT_TTL) -> T:
        """Return the cached value, computing and storing it on a miss.

        Concurrency (read this before relying on it):

        * Within **one process** concurrent callers for the same key are
          serialized by a per-key lock, so the callback runs once and the
          others reuse its result (stampede protection).
        * It is **not atomic across processes or servers**, even with Redis:
          two workers that miss at the same moment may both run the callback;
          the last write wins. Make callbacks idempotent.
        * If the callback raises, nothing is cached and the error propagates.
        * A cached ``None`` is a hit (the callback is not re-run).
        * The callback runs while the per-key lock is held; do not call
          ``remember()`` for the same key from inside it.
        """
        full_key = self._key(key)
        ttl_seconds = self._ttl(ttl)  # validate before doing any work

        raw = self._driver.get(full_key)
        if raw is not None:
            return deserialize(raw)  # type: ignore[no-any-return]

        lock = self._acquire_lock(full_key)
        try:
            with lock:
                raw = self._driver.get(full_key)  # another thread may have filled it
                if raw is not None:
                    return deserialize(raw)  # type: ignore[no-any-return]
                value = callback()
                self._driver.set(full_key, serialize(value), ttl_seconds)
                return value
        finally:
            self._release_lock(full_key)

    def increment(self, key: str, amount: int = 1, ttl: TTLArg = DEFAULT_TTL) -> int:
        """Atomically add ``amount`` (a missing key starts at 0); return the new value.

        ``ttl`` is applied only when the counter has no expiry yet (creation);
        later increments never extend it. Atomic on both drivers.
        """
        full_key = self._key(key)
        amount = self._amount(amount)
        return self._driver.increment(full_key, amount, self._ttl(ttl))

    def decrement(self, key: str, amount: int = 1, ttl: TTLArg = DEFAULT_TTL) -> int:
        """Atomically subtract ``amount``; same rules as :meth:`increment`."""
        return self.increment(key, -self._amount(amount), ttl)

    # -- lifecycle ------------------------------------------------------------------------

    def check(self) -> None:
        """Verify the backend works (raises a ``CacheException`` if not)."""
        self._driver.ping()

    def close(self) -> None:
        """Release the driver's resources. Safe to call more than once."""
        self._driver.close()

    # -- per-key locks (memory is released once nobody waits) ------------------------------

    def _acquire_lock(self, full_key: str) -> threading.Lock:
        with self._remember_guard:
            lock, users = self._remember_locks.get(full_key, (threading.Lock(), 0))
            self._remember_locks[full_key] = (lock, users + 1)
            return lock

    def _release_lock(self, full_key: str) -> None:
        with self._remember_guard:
            lock, users = self._remember_locks[full_key]
            if users <= 1:
                del self._remember_locks[full_key]
            else:
                self._remember_locks[full_key] = (lock, users - 1)
