"""In-process memory driver (development, testing, single-process apps).

* Thread-safe: every operation holds one lock, so ``increment`` is atomic.
* TTL uses a monotonic clock (immune to wall-clock changes). Expired entries
  are dropped lazily on access and swept whenever the store is full.
* Bounded: at most ``max_items`` entries; when full, expired entries go first,
  then the least recently written ones. This keeps memory use finite.
* One instance = one private store, so two applications never share data.
* Not shared across processes/workers - use Redis for that.
"""

from collections import OrderedDict
from collections.abc import Callable
import threading
import time

from fastapi_modular_framework.cache.contracts import CacheDriver
from fastapi_modular_framework.cache.exceptions import InvalidCacheArgumentError

_Entry = tuple[bytes, float | None]  # (value, absolute expiry on the clock or None)


class MemoryDriver(CacheDriver):
    """Dictionary-backed driver."""

    name = "memory"

    def __init__(
        self,
        max_items: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_items < 1:
            raise ValueError("max_items must be at least 1.")
        self._max_items = max_items
        self._clock = clock
        self._data: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.RLock()

    # -- helpers (lock must be held) ---------------------------------------------

    def _live(self, key: str) -> _Entry | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        if entry[1] is not None and entry[1] <= self._clock():
            del self._data[key]
            return None
        return entry

    def _expiry(self, ttl: float | None) -> float | None:
        return None if ttl is None else self._clock() + ttl

    def _store(self, key: str, value: bytes, expires_at: float | None) -> None:
        self._data[key] = (value, expires_at)
        self._data.move_to_end(key)
        if len(self._data) > self._max_items:
            self.purge_expired()
        while len(self._data) > self._max_items:
            self._data.popitem(last=False)  # evict the oldest write

    # -- CacheDriver ---------------------------------------------------------------

    def get(self, key: str) -> bytes | None:
        with self._lock:
            entry = self._live(key)
            return None if entry is None else entry[0]

    def set(self, key: str, value: bytes, ttl: float | None) -> None:
        with self._lock:
            self._store(key, value, self._expiry(ttl))

    def exists(self, key: str) -> bool:
        with self._lock:
            return self._live(key) is not None

    def delete(self, key: str) -> bool:
        with self._lock:
            existed = self._live(key) is not None
            self._data.pop(key, None)
            return existed

    def clear(self, key_prefix: str) -> int:
        with self._lock:
            doomed = [k for k in self._data if k.startswith(key_prefix)]
            for key in doomed:
                del self._data[key]
            return len(doomed)

    def increment(self, key: str, amount: int, ttl: float | None) -> int:
        with self._lock:
            entry = self._live(key)
            if entry is None:
                self._store(key, str(amount).encode(), self._expiry(ttl))
                return amount
            try:
                current = int(entry[0])
            except ValueError as exc:
                raise InvalidCacheArgumentError(
                    "Cannot increment: the stored value is not an integer."
                ) from exc
            new_value = current + amount
            expires_at = entry[1]
            if expires_at is None and ttl is not None:
                expires_at = self._expiry(ttl)
            self._data[key] = (str(new_value).encode(), expires_at)
            return new_value

    def ping(self) -> None:
        return None

    def close(self) -> None:
        with self._lock:
            self._data.clear()

    # -- extras ----------------------------------------------------------------------

    def purge_expired(self) -> int:
        """Drop every expired entry now; return how many were removed."""
        with self._lock:
            now = self._clock()
            doomed = [k for k, (_, exp) in self._data.items() if exp is not None and exp <= now]
            for key in doomed:
                del self._data[key]
            return len(doomed)

    def __len__(self) -> int:
        with self._lock:
            self.purge_expired()
            return len(self._data)
