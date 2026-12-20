"""FakeRateLimiter: a scripted implementation of the :class:`RateLimiter` contract.

No Redis, no clock, no real buckets: *you* decide what each key gets.

    limiter = FakeRateLimiter()
    limiter.deny("user:123", retry_after=30)        # every consume for this key is rejected
    limiter.allow("user:123")                       # back to allowed
    limiter.set_remaining("ip:1.2.3.4", 2)          # allow two more requests, then reject

Keys are matched by *suffix*, so ``"user:123"`` matches the production key
``<prefix>:rate_limit:api:user:123``. Use :func:`use_rate_limiter` to put a fake into an application's
manager for the duration of a ``with`` block (the production limiter is restored afterwards).
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import threading

from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy
from fastapi_modular_framework.rate_limiting.results import RateLimitResult
from fastapi_modular_framework.testing.exceptions import FakeAssertionError


@dataclass
class _Script:
    mode: str  # "allow" | "deny" | "capacity"
    retry_after: int = 0
    remaining: int | None = None


@dataclass(frozen=True)
class ConsumeCall:
    key: str
    policy: str
    cost: int
    allowed: bool


class FakeRateLimiter(RateLimiter):
    driver = "fake"
    blocking = False

    def __init__(self, *, default_allow: bool = True) -> None:
        self.default_allow = default_allow
        self.calls: list[ConsumeCall] = []
        self._scripts: dict[str, _Script] = {}
        self._lock = threading.Lock()

    # -- scripting -----------------------------------------------------------------------------------------------
    def allow(self, key: str) -> None:
        self._scripts[key] = _Script("allow")

    def deny(self, key: str, *, retry_after: int = 60) -> None:
        if retry_after < 0:
            raise ValueError("retry_after must not be negative.")
        self._scripts[key] = _Script("deny", retry_after=retry_after)

    def set_remaining(self, key: str, remaining: int) -> None:
        """Allow ``remaining`` more cost units for ``key``, then reject."""
        if remaining < 0:
            raise ValueError("remaining must not be negative.")
        self._scripts[key] = _Script("capacity", remaining=remaining)

    def _script_for(self, key: str) -> tuple[str | None, _Script | None]:
        if key in self._scripts:
            return key, self._scripts[key]
        for scripted in sorted(self._scripts, key=len, reverse=True):
            if key.endswith(":" + scripted):
                return scripted, self._scripts[scripted]
        return None, None

    # -- contract -----------------------------------------------------------------------------------------------
    def _decide(self, key: str, policy: RateLimitPolicy, cost: int, *, spend: bool) -> RateLimitResult:
        with self._lock:
            name, script = self._script_for(key)
            if script is None:
                allowed, remaining, retry = self.default_allow, policy.limit if self.default_allow else 0, 0 if self.default_allow else policy.period
            elif script.mode == "allow":
                allowed, remaining, retry = True, policy.limit, 0
            elif script.mode == "deny":
                allowed, remaining, retry = False, 0, script.retry_after
            else:
                assert script.remaining is not None
                allowed = script.remaining >= cost
                if allowed and spend:
                    script.remaining -= cost
                remaining, retry = script.remaining, 0 if allowed else policy.period
            reset = 0 if remaining >= policy.limit else policy.period
            result = RateLimitResult(policy.name, allowed, policy.limit, remaining, 0 if allowed else retry, reset)
            if spend:
                self.calls.append(ConsumeCall(key, policy.name, cost, allowed))
            return result

    def consume(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        return self._decide(key, policy, cost or policy.cost, spend=True)

    def get_status(self, key: str, policy: RateLimitPolicy) -> RateLimitResult:
        return self._decide(key, policy, policy.cost, spend=False)

    def reset(self, key: str) -> bool:
        """Forget the script for one key (individual bucket reset)."""
        return self._scripts.pop(key, None) is not None

    def clear(self) -> int:
        count = len(self._scripts)
        self._scripts.clear()
        return count

    def check(self) -> None:
        return None

    # -- inspection --------------------------------------------------------------------------------------------------
    def bucket_state(self, key: str) -> dict[str, object] | None:
        _, script = self._script_for(key)
        return None if script is None else {"mode": script.mode, "retry_after": script.retry_after, "remaining": script.remaining}

    def calls_for(self, key_suffix: str) -> list[ConsumeCall]:
        return [c for c in self.calls if c.key == key_suffix or c.key.endswith(":" + key_suffix)]

    def assert_consumed(self, key_suffix: str, *, times: int | None = None) -> None:
        count = len(self.calls_for(key_suffix))
        if count == 0 or (times is not None and count != times):
            raise FakeAssertionError(f"Expected {key_suffix!r} to be consumed {times if times is not None else 'at least once'} time(s), got {count}")

    def assert_not_consumed(self, key_suffix: str) -> None:
        if self.calls_for(key_suffix):
            raise FakeAssertionError(f"Expected {key_suffix!r} not to be consumed")


@contextmanager
def use_rate_limiter(manager: RateLimitManager, limiter: RateLimiter) -> Iterator[RateLimiter]:
    """Temporarily make ``manager`` (one application's) use ``limiter``; the original is restored on exit."""
    original = manager.limiter
    manager.limiter = limiter
    try:
        yield limiter
    finally:
        manager.limiter = original
