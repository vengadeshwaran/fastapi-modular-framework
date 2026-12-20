"""FakeCache: the real :class:`CacheManager` on an in-memory driver with a controllable clock.

Because it *is* a ``CacheManager`` (same prefixing, key validation, TTL and serialization rules),
code tested against it behaves as with Redis - without Redis and without sleeping::

    cache = FakeCache()
    cache.set("k", 1, ttl=60)
    cache.advance(61)            # deterministic expiry
    assert not cache.has("k")
"""

from typing import Any

from fastapi_modular_framework.cache.drivers.memory_driver import MemoryDriver
from fastapi_modular_framework.cache.manager import DEFAULT_TTL, CacheManager, TTLArg
from fastapi_modular_framework.testing.clock import FakeClock
from fastapi_modular_framework.testing.exceptions import FakeAssertionError


class FakeCache(CacheManager):
    def __init__(self, *, prefix: str = "fake", default_ttl: float | None = 300, clock: FakeClock | None = None) -> None:
        self.clock = clock or FakeClock()
        super().__init__(MemoryDriver(clock=self.clock), prefix=prefix, default_ttl=default_ttl)

    # -- time ---------------------------------------------------------------------------------
    def advance(self, seconds: float) -> None:
        """Move the cache's clock forward (entries whose TTL passed expire)."""
        self.clock.advance(seconds)

    # -- inspection ----------------------------------------------------------------------------
    def _entries(self) -> dict[str, tuple[bytes, float | None]]:
        driver: MemoryDriver = self._driver  # type: ignore[assignment]
        with driver._lock:  # noqa: SLF001 - the fake owns this driver
            return {k: v for k, v in driver._data.items() if v[1] is None or v[1] > self.clock()}  # noqa: SLF001

    def keys(self) -> list[str]:
        """Live keys without the prefix."""
        start = len(self._prefix) + 1
        return sorted(k[start:] for k in self._entries())

    def all(self) -> dict[str, Any]:
        """Live ``{key: value}`` (deserialized)."""
        return {key: self.get(key) for key in self.keys()}

    def ttl(self, key: str) -> float | None:
        """Seconds left for ``key`` (``None`` = no expiry). Raises ``KeyError`` if it is not cached."""
        entry = self._entries().get(self._key(key))
        if entry is None:
            raise KeyError(key)
        return None if entry[1] is None else entry[1] - self.clock()

    def __len__(self) -> int:
        return len(self._entries())

    # -- assertions ----------------------------------------------------------------------------
    def assert_has(self, key: str, value: Any = DEFAULT_TTL) -> None:
        if not self.has(key):
            raise FakeAssertionError(f"Expected cache key {key!r} to exist; live keys: {self.keys()}")
        if value is not DEFAULT_TTL and self.get(key) != value:
            raise FakeAssertionError(f"Cache key {key!r} holds {self.get(key)!r}, expected {value!r}")

    def assert_missing(self, key: str) -> None:
        if self.has(key):
            raise FakeAssertionError(f"Expected cache key {key!r} to be missing, but it holds {self.get(key)!r}")

    def assert_empty(self) -> None:
        if len(self):
            raise FakeAssertionError(f"Expected an empty cache; live keys: {self.keys()}")

    # explicit pass-throughs keep the documented operation set visible in one place
    def set(self, key: str, value: Any, ttl: TTLArg = DEFAULT_TTL) -> None:
        super().set(key, value, ttl)
