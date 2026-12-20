"""Redis lock backend (optional dependency ``redis``, imported lazily).

* acquire: ``SET key token NX PX ttl`` - one atomic command;
* renew / release: Lua scripts that compare the stored token first, so a worker can
  only extend or delete **its own** lock (never ``DEL`` after a plain ``GET``);
* expiry is Redis's own ``PX`` TTL, so a crashed holder frees the key by itself.

Guarantees and limits: correct on a **single Redis node** (or a primary with
asynchronous replicas *only if* you accept that a failover can lose a fresh lock,
letting two workers overlap briefly). This is not Redlock; tasks must be idempotent.
Keys use the prefix ``<CACHE_PREFIX>_schedule`` so cache clears cannot remove them.
"""

from collections.abc import Callable
import threading
from types import ModuleType
from typing import Any

from fastapi_modular_framework.scheduler.exceptions import LockError, SchedulerDependencyError
from fastapi_modular_framework.scheduler.locks import LockBackend, LockLease, new_token

_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end
return 0
"""
_RENEW = """
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('pexpire', KEYS[1], ARGV[2]) end
return 0
"""


def _import_redis() -> ModuleType:
    try:
        import redis  # noqa: PLC0415 - optional dependency, imported lazily
    except ImportError as exc:
        raise SchedulerDependencyError(
            "The Redis lock driver needs the 'redis' package. Install it with: pip install redis"
        ) from exc
    return redis


class RedisLockBackend(LockBackend):
    name = "redis"

    def __init__(
        self,
        *,
        prefix: str,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: str | None = None,
        socket_timeout: float = 5.0,
        client: Any = None,
    ) -> None:
        self._prefix = prefix
        self.host, self.port, self.db = host, port, db
        self.socket_timeout = socket_timeout
        self._password = password or None  # never exposed by repr/str
        self._client = client
        self._scripts: dict[str, Any] = {}
        self._guard = threading.Lock()
        self._closed = False

    def __repr__(self) -> str:
        return f"RedisLockBackend(host={self.host!r}, port={self.port}, db={self.db})"

    def _key(self, key: str) -> str:
        return f"{self._prefix}:lock:{key}"

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        with self._guard:
            if self._closed:
                raise LockError("The lock backend has been closed.")
            if self._client is None:
                redis = _import_redis()
                self._client = redis.Redis(
                    host=self.host, port=self.port, db=self.db, password=self._password,
                    socket_timeout=self.socket_timeout, socket_connect_timeout=self.socket_timeout,
                    decode_responses=True,
                )
            return self._client

    def _run(self, operation: Callable[[Any], Any]) -> Any:
        client = self._get_client()
        redis = _import_redis()
        try:
            return operation(client)
        except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError) as exc:
            raise LockError(f"Could not reach Redis at {self.host}:{self.port} for scheduler locks.") from exc
        except redis.exceptions.RedisError as exc:
            raise LockError("A Redis lock operation failed.") from exc

    def _script(self, client: Any, name: str, source: str) -> Any:
        script = self._scripts.get(name)
        if script is None:
            script = self._scripts[name] = client.register_script(source)
        return script

    @staticmethod
    def _ms(ttl: float) -> int:
        return max(1, int(ttl * 1000))

    def acquire(self, key: str, ttl: float) -> LockLease | None:
        token = new_token()
        won = self._run(lambda c: c.set(self._key(key), token, nx=True, px=self._ms(ttl)))
        return LockLease(key, token) if won else None

    def renew(self, lease: LockLease, ttl: float) -> bool:
        return bool(
            self._run(lambda c: self._script(c, "renew", _RENEW)(keys=[self._key(lease.key)], args=[lease.token, self._ms(ttl)]))
        )

    def release(self, lease: LockLease) -> bool:
        return bool(
            self._run(lambda c: self._script(c, "release", _RELEASE)(keys=[self._key(lease.key)], args=[lease.token]))
        )

    def clear(self, prefix: str = "") -> int:
        pattern = f"{self._prefix}:lock:{_glob_escape(prefix)}*"

        def op(client: Any) -> int:
            count = 0
            for found in client.scan_iter(match=pattern, count=200):
                count += int(client.delete(found))
            return count

        return int(self._run(op))

    def ping(self) -> None:
        self._run(lambda c: c.ping())

    def close(self) -> None:
        with self._guard:
            self._closed = True
            client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass


def _glob_escape(text: str) -> str:
    return "".join("\\" + ch if ch in "*?[]\\" else ch for ch in text)
