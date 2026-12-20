"""In-memory token bucket limiter.

**Process-local.** Every worker process (and every server) has its own buckets, so with N workers a
client can make up to N times the configured rate. Use the Redis driver for any deployment with more
than one process. This driver is for development, tests and single-process deployments.

* Thread-safe: one lock guards the table; no ``await`` ever happens while it is held, so it is also
  safe to call from async code.
* State lives in the instance (one per application), never in module globals.
* Memory is bounded: ``max_keys`` entries. Expired (fully refilled) buckets are dropped by a periodic
  sweep and whenever the table is full; if it is still full the least recently used bucket is evicted
  (counted in ``evictions``). Eviction resets that client's bucket, which is why the bound should
  comfortably exceed your number of concurrently active clients.
"""

from collections import OrderedDict
from collections.abc import Callable
import threading
import time

from fastapi_modular_framework.rate_limiting.algorithm import Outcome, seconds, step
from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.exceptions import RateLimitConfigurationError, RateLimitBackendError
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy
from fastapi_modular_framework.rate_limiting.results import RateLimitResult


def _monotonic_ms() -> int:
    return int(time.monotonic() * 1000)


class MemoryRateLimiter(RateLimiter):
    driver = "memory"
    blocking = False

    def __init__(
        self,
        *,
        max_keys: int = 100_000,
        cleanup_interval: float = 60.0,
        clock_ms: Callable[[], int] = _monotonic_ms,
    ) -> None:
        if max_keys < 1 or cleanup_interval <= 0:
            raise RateLimitConfigurationError("max_keys and cleanup_interval must be positive.")
        self._max_keys = max_keys
        self._cleanup_ms = int(cleanup_interval * 1000)
        self._clock = clock_ms
        # key -> [milli-tokens, stamp_ms, expires_at_ms]; insertion order = least recently used first
        self._buckets: OrderedDict[str, list[int]] = OrderedDict()
        self._lock = threading.Lock()
        self._last_sweep = clock_ms()
        self._closed = False
        self.evictions = 0

    def __repr__(self) -> str:
        return f"MemoryRateLimiter(keys={len(self._buckets)}, max_keys={self._max_keys})"

    def __len__(self) -> int:
        return len(self._buckets)

    # -- internals (lock held) -----------------------------------------------------------------
    def _sweep(self, now: int) -> None:
        expired = [k for k, (_, _, expires) in self._buckets.items() if expires <= now]
        for key in expired:
            del self._buckets[key]
        self._last_sweep = now

    def _make_room(self, now: int) -> None:
        if len(self._buckets) < self._max_keys:
            return
        self._sweep(now)
        while len(self._buckets) >= self._max_keys:
            self._buckets.popitem(last=False)
            self.evictions += 1

    @staticmethod
    def _result(policy: RateLimitPolicy, outcome: Outcome) -> RateLimitResult:
        return RateLimitResult(
            policy=policy.name,
            allowed=outcome.allowed,
            limit=policy.limit,
            remaining=outcome.tokens // 1000,
            retry_after=seconds(outcome.retry_ms),
            reset_after=seconds(outcome.full_ms),
        )

    # -- contract -----------------------------------------------------------------------------
    def consume(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        self._ensure_open()
        cost = policy.cost if cost is None else cost
        with self._lock:
            now = self._clock()
            if now - self._last_sweep >= self._cleanup_ms:
                self._sweep(now)
            state = self._buckets.get(key)
            if state is None:
                self._make_room(now)
            outcome = step(
                state[0] if state else None, state[1] if state else None, now, policy.params, cost, consume=True
            )
            self._buckets[key] = [outcome.tokens, outcome.stamp, now + outcome.full_ms]
            self._buckets.move_to_end(key)
            return self._result(policy, outcome)

    def get_status(self, key: str, policy: RateLimitPolicy) -> RateLimitResult:
        self._ensure_open()
        with self._lock:
            state = self._buckets.get(key)
            outcome = step(
                state[0] if state else None, state[1] if state else None, self._clock(), policy.params, policy.cost, consume=False
            )
            return self._result(policy, outcome)

    def reset(self, key: str) -> bool:
        with self._lock:
            return self._buckets.pop(key, None) is not None

    def clear(self) -> int:
        with self._lock:
            count = len(self._buckets)
            self._buckets.clear()
            return count

    def check(self) -> None:
        self._ensure_open()

    def close(self) -> None:
        self._closed = True
        self.clear()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RateLimitBackendError("The rate limiter has been closed.")
