"""In-process lock backend. NOT distributed: it only coordinates the threads/tasks of
one process, so use it for a single scheduler worker, development and tests."""

import threading

from fastapi_modular_framework.scheduler.locks import Clock, LockBackend, LockLease, as_utc, expiry, new_token, utcnow


class MemoryLockBackend(LockBackend):
    name = "memory"

    def __init__(self, *, clock: Clock = utcnow) -> None:
        self._clock = clock
        self._guard = threading.Lock()
        self._locks: dict[str, tuple[str, object]] = {}

    def acquire(self, key: str, ttl: float) -> LockLease | None:
        now = self._clock()
        with self._guard:
            current = self._locks.get(key)
            if current is not None and as_utc(current[1]) > now:  # type: ignore[arg-type]
                return None
            token = new_token()
            self._locks[key] = (token, expiry(now, ttl))
            return LockLease(key, token)

    def renew(self, lease: LockLease, ttl: float) -> bool:
        with self._guard:
            current = self._locks.get(lease.key)
            if current is None or current[0] != lease.token:
                return False
            self._locks[lease.key] = (lease.token, expiry(self._clock(), ttl))
            return True

    def release(self, lease: LockLease) -> bool:
        with self._guard:
            current = self._locks.get(lease.key)
            if current is None or current[0] != lease.token:
                return False
            del self._locks[lease.key]
            return True

    def clear(self, prefix: str = "") -> int:
        with self._guard:
            keys = [k for k in self._locks if k.startswith(prefix)]
            for key in keys:
                del self._locks[key]
            return len(keys)

    def purge(self) -> int:
        now = self._clock()
        with self._guard:
            keys = [k for k, (_, until) in self._locks.items() if as_utc(until) <= now]  # type: ignore[arg-type]
            for key in keys:
                del self._locks[key]
            return len(keys)

    def ping(self) -> None:
        return None
