"""Redis token bucket limiter (optional dependency: ``pip install redis``).

* **Atomic.** The whole read-refill-decide-write cycle is one Lua script, executed by Redis as a
  single indivisible step, so concurrent requests (from any number of workers or servers) can never
  both take the last token. There is no GET -> INCR -> EXPIRE sequence anywhere.
* **One clock.** The script reads Redis's own ``TIME``, so application servers with skewed clocks
  agree. (Requires Redis >= 5 for scripts that call ``TIME`` before writing.)
* **Same maths as the memory driver**: integer milli-tokens and milliseconds (see ``algorithm.py``).
* **Self-cleaning.** Every write sets a ``PEXPIRE`` equal to the time the bucket needs to refill
  completely (+1 s), after which a bucket is indistinguishable from a new one, so idle keys vanish.
* **Optional and lazy.** ``redis`` is imported and the client created on first use; nothing connects
  at startup. It uses its own client built from the shared ``REDIS_*`` settings with
  ``REDIS_RATE_LIMIT_TIMEOUT`` for connect/read timeouts (the cache keeps its own client with its
  own timeout, so a slow rate limiter cannot be starved by - or stall - the cache).
* **Safe errors.** Failures raise :class:`RateLimitBackendError` with a fixed message; hosts,
  passwords and server text never appear in messages or logs. The original error is chained.
* ``clear()`` only removes keys under this limiter's prefix (``SCAN`` + ``UNLINK``); never ``FLUSHDB``.
"""

import hashlib
import logging
import threading
from types import ModuleType
from typing import Any

from fastapi_modular_framework.rate_limiting.algorithm import seconds
from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.exceptions import RateLimitBackendError, RateLimitDependencyError
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy
from fastapi_modular_framework.rate_limiting.results import RateLimitResult

logger = logging.getLogger(__name__)

# KEYS[1] bucket key. ARGV: capacity, refill_amount, interval_s, cost, consume ("1"/"0").
# Returns {allowed, milli-tokens, retry_ms, full_ms}. Integer arithmetic only (see algorithm.step).
TOKEN_BUCKET_SCRIPT = """
local capacity = tonumber(ARGV[1]) * 1000
local refill = tonumber(ARGV[2])
local interval = tonumber(ARGV[3])
local need = tonumber(ARGV[4]) * 1000
local consume = ARGV[5] == '1'

local function idiv(a, b) return (a - (a % b)) / b end
local function cdiv(a, b) return idiv(a + b - 1, b) end

local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + idiv(tonumber(time[2]), 1000)

local data = redis.call('HMGET', KEYS[1], 't', 'ts')
local tokens = tonumber(data[1])
local stamp = tonumber(data[2])
if tokens == nil or stamp == nil then
  tokens = capacity
  stamp = now
end

local elapsed = now - stamp
if elapsed < 0 then elapsed = 0 end
local max_elapsed = cdiv(capacity * interval, refill)
if elapsed > max_elapsed then elapsed = max_elapsed end
local added = idiv(elapsed * refill, interval)
if added > 0 then
  tokens = math.min(capacity, tokens + added)
  stamp = stamp + cdiv(added * interval, refill)
end
if tokens >= capacity then stamp = now end

local allowed = tokens >= need
if allowed and consume then tokens = tokens - need end

local since = now - stamp
local retry_ms = 0
if not allowed then
  retry_ms = cdiv((need - tokens) * interval, refill) - since
  if retry_ms < 0 then retry_ms = 0 end
end
local full_ms = 0
if tokens < capacity then
  full_ms = cdiv((capacity - tokens) * interval, refill) - since
  if full_ms < 0 then full_ms = 0 end
end

if consume then
  redis.call('HSET', KEYS[1], 't', tokens, 'ts', stamp)
  redis.call('PEXPIRE', KEYS[1], full_ms + 1000)
end

return {allowed and 1 or 0, tokens, retry_ms, full_ms}
"""
SCRIPT_SHA = hashlib.sha1(TOKEN_BUCKET_SCRIPT.encode()).hexdigest()  # noqa: S324 - Redis script id, not security
_SCAN_BATCH = 500


def _is_noscript(exc: Exception) -> bool:
    """The script is not cached on the server yet (redis-py: ``NoScriptError``; message varies by version)."""
    text = str(exc).upper()
    return type(exc).__name__ == "NoScriptError" or "NOSCRIPT" in text or "NO MATCHING SCRIPT" in text


def import_redis() -> ModuleType:
    try:
        import redis  # noqa: PLC0415 - optional dependency, imported lazily
    except ImportError as exc:
        raise RateLimitDependencyError(
            "RATE_LIMIT_DRIVER=redis needs the 'redis' package. Install it with: pip install -r requirements-redis.txt"
        ) from exc
    return redis


class RedisRateLimiter(RateLimiter):
    driver = "redis"
    blocking = True

    def __init__(
        self,
        *,
        prefix: str,
        host: str = "localhost",
        port: int = 6379,
        db: int = 0,
        password: str | None = None,
        timeout: float = 5.0,
        client: Any = None,
    ) -> None:
        self._prefix = prefix
        self.host, self.port, self.db, self.timeout = host, port, db, timeout
        self._password = password or None  # never exposed by repr/str
        self._client = client  # injectable for tests
        self._lock = threading.Lock()
        self._closed = False

    def __repr__(self) -> str:
        return f"RedisRateLimiter(host={self.host!r}, port={self.port}, db={self.db})"

    def ensure_dependency(self) -> None:
        """Fail early (without connecting) when the ``redis`` package is missing."""
        if self._client is None:
            import_redis()

    # -- connection ---------------------------------------------------------------------------
    def _get_client(self) -> Any:
        client = self._client
        if client is not None:
            return client
        with self._lock:
            if self._closed:
                raise RateLimitBackendError("The rate limiter has been closed.")
            if self._client is None:
                redis = import_redis()
                self._client = redis.Redis(
                    host=self.host,
                    port=self.port,
                    db=self.db,
                    password=self._password,
                    socket_timeout=self.timeout,
                    socket_connect_timeout=self.timeout,
                    decode_responses=False,
                )
            return self._client

    def _run(self, operation: Any) -> Any:
        client = self._get_client()
        try:
            return operation(client)
        except RateLimitBackendError:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped to safe, fixed messages below
            name = type(exc).__name__
            if any(cls.__name__ == "ResponseError" for cls in type(exc).__mro__):
                logger.warning("Rate limit store rejected a command (%s)", name)
                raise RateLimitBackendError("The rate limit store rejected the operation.") from exc
            logger.warning("Rate limit store unavailable (%s)", name)
            raise RateLimitBackendError("The rate limit store is unavailable.") from exc

    def _eval(self, key: str, policy: RateLimitPolicy, cost: int, consume: bool) -> RateLimitResult:
        params = policy.params
        args = (params.capacity, params.refill_amount, params.interval, cost, "1" if consume else "0")

        def operation(client: Any) -> Any:
            try:
                return client.evalsha(SCRIPT_SHA, 1, key, *args)
            except Exception as exc:  # noqa: BLE001
                if not _is_noscript(exc):
                    raise
                return client.eval(TOKEN_BUCKET_SCRIPT, 1, key, *args)  # loads and caches the script

        reply = self._run(operation)
        try:
            allowed, tokens, retry_ms, full_ms = (int(v) for v in reply)
        except (TypeError, ValueError) as exc:
            raise RateLimitBackendError("The rate limit store returned an unexpected reply.") from exc
        return RateLimitResult(
            policy=policy.name,
            allowed=bool(allowed),
            limit=policy.limit,
            remaining=tokens // 1000,
            retry_after=seconds(retry_ms),
            reset_after=seconds(full_ms),
        )

    # -- contract -----------------------------------------------------------------------------
    def consume(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        return self._eval(key, policy, policy.cost if cost is None else cost, consume=True)

    def get_status(self, key: str, policy: RateLimitPolicy) -> RateLimitResult:
        return self._eval(key, policy, policy.cost, consume=False)

    def reset(self, key: str) -> bool:
        return bool(self._run(lambda c: c.delete(key)))

    def clear(self) -> int:
        def scan_and_delete(client: Any) -> int:
            removed, batch = 0, []
            for found in client.scan_iter(match=f"{self._prefix}:*", count=_SCAN_BATCH):
                batch.append(found)
                if len(batch) >= _SCAN_BATCH:
                    removed += int(client.unlink(*batch))
                    batch = []
            if batch:
                removed += int(client.unlink(*batch))
            return removed

        return int(self._run(scan_and_delete))

    def check(self) -> None:
        """PING, then run the script read-only on a probe key: proves connectivity, auth and Lua access."""
        self._run(lambda c: c.ping())
        from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy as Policy

        self._eval(f"{self._prefix}:check", Policy(name="check", limit=1, period=1), 1, consume=False)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            client, self._client = self._client, None
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001, S110 - shutdown must not raise
                pass
