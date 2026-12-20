"""Redis driver (optional dependency: ``pip install redis``).

* The ``redis`` package is imported on first use, never at import time, so
  applications on the memory driver need neither the package nor a server.
* The client is created lazily on the first operation. Nothing connects
  during application startup.
* Every Redis failure is converted to a safe ``CacheException`` (messages never
  contain the password or server error text); the original is chained.
* ``clear()`` only deletes keys under the cache prefix (``SCAN`` + ``UNLINK``);
  it never issues ``FLUSHDB``/``FLUSHALL``.
* ``increment`` is a single server-side Lua script, hence atomic.
"""

import logging
import threading
from types import ModuleType
from typing import Any

from fastapi_modular_framework.cache.contracts import CacheDriver
from fastapi_modular_framework.cache.exceptions import (
    CacheConnectionError,
    CacheDriverUnavailableError,
    CacheOperationError,
    InvalidCacheArgumentError,
)

# INCRBY, then set an expiry only if the key has none yet (so a counter's
# window is never silently extended). ARGV: amount, ttl in ms (0 = no expiry).
_INCREMENT_SCRIPT = """
local value = redis.call('INCRBY', KEYS[1], ARGV[1])
local ttl = tonumber(ARGV[2])
if ttl > 0 and redis.call('PTTL', KEYS[1]) == -1 then
  redis.call('PEXPIRE', KEYS[1], ttl)
end
return value
"""

_SCAN_BATCH = 500

logger = logging.getLogger(__name__)


def _import_redis() -> ModuleType:
    try:
        import redis  # noqa: PLC0415 - optional dependency, imported lazily
    except ImportError as exc:
        raise CacheDriverUnavailableError(
            "The Redis cache driver needs the 'redis' package. Install it with: pip install redis"
        ) from exc
    return redis


def _ms(ttl: float) -> int:
    return max(1, int(round(ttl * 1000)))


class RedisDriver(CacheDriver):
    """Redis-backed driver."""

    name = "redis"

    def __init__(
        self,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: str | None = None,
        socket_timeout: float = 5.0,
        client: Any = None,
    ) -> None:
        self.host = host
        self.port = port
        self.db = db
        self.socket_timeout = socket_timeout
        self._password = password or None  # never exposed by repr/str
        self._client = client  # injectable for tests
        self._lock = threading.Lock()
        self._closed = False

    def __repr__(self) -> str:
        return f"RedisDriver(host={self.host!r}, port={self.port}, db={self.db})"

    # -- connection management ------------------------------------------------------

    def _get_client(self) -> Any:
        client = self._client
        if client is not None:
            return client
        with self._lock:
            if self._closed:
                raise CacheOperationError("The cache driver has been closed.")
            if self._client is None:
                redis = _import_redis()
                self._client = redis.Redis(
                    host=self.host,
                    port=self.port,
                    db=self.db,
                    password=self._password,
                    socket_timeout=self.socket_timeout,
                    socket_connect_timeout=self.socket_timeout,
                    decode_responses=False,
                )
            return self._client

    def _run(self, operation: Any) -> Any:
        """Run ``operation(client)`` converting Redis errors to cache errors."""
        client = self._get_client()
        redis = _import_redis()
        try:
            return operation(client)
        except redis.exceptions.ResponseError as exc:
            if "not an integer" in str(exc):
                raise InvalidCacheArgumentError(
                    "Cannot increment: the stored value is not an integer."
                ) from exc
            raise CacheOperationError("Redis rejected the cache operation.") from exc
        except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError) as exc:
            raise CacheConnectionError(
                f"Could not reach the Redis cache at {self.host}:{self.port}."
            ) from exc
        except redis.exceptions.RedisError as exc:
            raise CacheOperationError("A Redis cache operation failed.") from exc

    # -- CacheDriver -------------------------------------------------------------------

    def get(self, key: str) -> bytes | None:
        value = self._run(lambda c: c.get(key))
        return None if value is None else bytes(value)

    def set(self, key: str, value: bytes, ttl: float | None) -> None:
        if ttl is None:
            self._run(lambda c: c.set(key, value))
        else:
            self._run(lambda c: c.set(key, value, px=_ms(ttl)))

    def exists(self, key: str) -> bool:
        return bool(self._run(lambda c: c.exists(key)))

    def delete(self, key: str) -> bool:
        return bool(self._run(lambda c: c.delete(key)))

    def clear(self, key_prefix: str) -> int:
        def scan_and_delete(client: Any) -> int:
            removed = 0
            batch: list[Any] = []
            for found in client.scan_iter(match=f"{key_prefix}*", count=_SCAN_BATCH):
                batch.append(found)
                if len(batch) >= _SCAN_BATCH:
                    removed += int(client.unlink(*batch))
                    batch = []
            if batch:
                removed += int(client.unlink(*batch))
            return removed

        return int(self._run(scan_and_delete))

    def increment(self, key: str, amount: int, ttl: float | None) -> int:
        ttl_ms = 0 if ttl is None else _ms(ttl)
        return int(self._run(lambda c: c.eval(_INCREMENT_SCRIPT, 1, key, amount, ttl_ms)))

    def ping(self) -> None:
        if not self._run(lambda c: c.ping()):
            raise CacheConnectionError("The Redis cache did not answer the health check.")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            client, self._client = self._client, None
        if client is None:
            return
        try:
            client.close()
        except Exception:  # noqa: BLE001 - closing must never raise during shutdown
            logger.warning("Error closing the Redis cache client.", exc_info=True)
