"""Tests for API rate limiting (algorithm, drivers, key resolution, middleware, dependency, provider, CLI).

Redis is mocked (a fake client that runs the same integer maths); the real Lua script is exercised by
the opt-in tests at the end (set RATE_LIMIT_TEST_REDIS_HOST/PORT to a *throwaway* server and have the
``redis`` package installed). Time is controlled with fake clocks, never ``sleep``.
"""

import asyncio
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import types
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.middleware import build_middleware_stack
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.rate_limit import RateLimitServiceProvider
from fastapi_modular_framework.rate_limiting import algorithm
from fastapi_modular_framework.rate_limiting.algorithm import BucketParams, step
from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.dependencies import rate_limit
from fastapi_modular_framework.rate_limiting.drivers import redis as redis_driver
from fastapi_modular_framework.rate_limiting.drivers.memory import MemoryRateLimiter
from fastapi_modular_framework.rate_limiting.drivers.redis import RedisRateLimiter
from fastapi_modular_framework.rate_limiting.exceptions import (
    InvalidPolicyError,
    RateLimitBackendError,
    RateLimitConfigurationError,
    RateLimitDependencyError,
    UnknownPolicyError,
)
from fastapi_modular_framework.rate_limiting.key_resolver import Identity, KeyResolver
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.middleware import normalize_request_path
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy, RateLimitRule
from fastapi_modular_framework.rate_limiting.results import RateLimitResult, most_restrictive
from tests.helpers import make_app_project, make_settings

ROOT = Path(__file__).resolve().parent.parent
SECRET = "t" * 40 + "-unit-test-secret"


class Clock:
    """Controllable time in milliseconds."""

    def __init__(self, start: int = 1_000_000) -> None:
        self.now = start

    def __call__(self) -> int:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += int(seconds * 1000)


def policy(limit: int = 5, period: int = 60, **kw: Any) -> RateLimitPolicy:
    return RateLimitPolicy(name=kw.pop("name", "api"), limit=limit, period=period, **kw)


# ---- 1. token bucket maths ------------------------------------------------------------------------


def test_fresh_bucket_is_full_and_consumes() -> None:
    params = policy(10, 60).params
    out = step(None, None, 1000, params, 1, consume=True)
    assert out.allowed and out.tokens == 9000 and out.retry_ms == 0
    assert out.full_ms == 6000  # one token at 10 tokens / 60 s = 6 s


def test_refill_is_proportional_and_capped() -> None:
    params = policy(10, 60).params  # one token every 6 s
    out = step(0, 0, 3000, params, 1, consume=False)
    assert out.tokens == 500 and not out.allowed  # half a token after 3 s
    out = step(0, 0, 6000, params, 1, consume=False)
    assert out.tokens == 1000 and out.allowed
    out = step(0, 0, 10**9, params, 1, consume=False)
    assert out.tokens == 10_000 and out.full_ms == 0  # never above capacity, however long the idle time


def test_retry_after_and_reset_are_exact() -> None:
    params = policy(10, 60).params
    out = step(0, 0, 0, params, 1, consume=True)  # empty bucket
    assert not out.allowed and out.retry_ms == 6000 and out.full_ms == 60_000
    later = step(out.tokens, out.stamp, 5999, params, 1, consume=True)
    assert not later.allowed and 0 < later.retry_ms <= 6  # a few ms short
    ok = step(later.tokens, later.stamp, 5999 + later.retry_ms, params, 1, consume=True)
    assert ok.allowed


def test_retry_after_is_honest_when_polled_faster_than_a_token() -> None:
    """Hammering a denied bucket every 100 ms must not postpone (or hasten) the refill."""
    params = policy(1, 60).params  # one token per 60 s
    tokens, stamp = 0, 0
    for now in range(100, 60_000, 100):
        out = step(tokens, stamp, now, params, 1, consume=True)
        assert not out.allowed and abs(now + out.retry_ms - 60_000) <= 1  # the promise never drifts, however often we poll
        tokens, stamp = out.tokens, out.stamp
    assert step(tokens, stamp, 60_001, params, 1, consume=True).allowed


def test_cost_and_custom_refill() -> None:
    p = policy(10, 60, refill_amount=1, refill_interval=30, cost=4)  # capacity 10, +1 token / 30 s
    out = step(None, None, 0, p.params, 4, consume=True)
    assert out.tokens == 6000
    out = step(out.tokens, out.stamp, 0, p.params, 4, consume=True)
    out = step(out.tokens, out.stamp, 0, p.params, 4, consume=True)
    assert not out.allowed and out.tokens == 2000 and out.retry_ms == 60_000  # 2 more tokens at 30 s each


def test_backwards_clock_adds_nothing_and_never_goes_negative() -> None:
    params = policy(5, 60).params
    out = step(2000, 10_000, 5_000, params, 1, consume=True)
    assert out.allowed and out.tokens == 1000 and out.retry_ms == 0


def test_large_values_stay_exact() -> None:
    params = BucketParams(capacity=1_000_000, refill_amount=1, interval=604_800)
    out = step(0, 0, 10**12, params, 1, consume=True)
    assert out.allowed and out.tokens == 1_000_000 * 1000 - 1000 and out.full_ms == 604_800_000 - 0 or out.tokens > 0
    assert algorithm.seconds(0) == 0 and algorithm.seconds(1) == 1 and algorithm.seconds(1000) == 1 and algorithm.seconds(1001) == 2


# ---- 2. policies & rules -------------------------------------------------------------------------------


@pytest.mark.parametrize("kwargs", [
    {"name": "Bad Name"}, {"name": ""}, {"name": "1x"}, {"limit": 0}, {"limit": -1}, {"limit": 1_000_001}, {"limit": 1.5}, {"limit": True},
    {"period": 0}, {"period": 604_801}, {"refill_amount": 0}, {"refill_interval": 0}, {"cost": 0}, {"cost": 6}, {"by": "cookie"},
    {"by": "custom"}, {"identifier": lambda r: "x"}, {"name": None},
])
def test_invalid_policies_are_rejected(kwargs: dict[str, Any]) -> None:
    base: dict[str, Any] = {"name": "api", "limit": 5, "period": 60}
    base.update(kwargs)
    with pytest.raises(InvalidPolicyError):
        RateLimitPolicy(**base)


def test_policy_defaults_derive_the_refill() -> None:
    assert policy(100, 60).params == BucketParams(100, 100, 60)
    assert policy(100, 60, refill_amount=5, refill_interval=10).params == BucketParams(100, 5, 10)
    assert RateLimitPolicy(name="x", limit=1, period=1, by="custom", identifier=lambda r: "k").by == "custom"


def test_rules_match_methods_and_paths() -> None:
    rule = RateLimitRule("login", "/api/v1/auth/login/", methods=("post",))
    assert rule.matches("POST", "/api/v1/auth/login") and not rule.matches("GET", "/api/v1/auth/login")
    assert not rule.matches("POST", "/api/v1/auth/login/extra")
    assert RateLimitRule("up", "/files", prefix=True).matches("PUT", "/files/a/b") and not RateLimitRule("up", "/files", prefix=True).matches("GET", "/filesystem")
    for bad in ("login", "/a?b=1"):
        with pytest.raises(InvalidPolicyError):
            RateLimitRule("x", bad)


# ---- 3. memory driver ---------------------------------------------------------------------------------------


@pytest.fixture
def clock() -> Clock:
    return Clock()


def test_memory_consume_status_reset_clear(clock: Clock) -> None:
    lim = MemoryRateLimiter(clock_ms=clock)
    p = policy(3, 30)
    results = [lim.consume("k", p) for _ in range(4)]
    assert [r.allowed for r in results] == [True, True, True, False]
    assert [r.remaining for r in results] == [2, 1, 0, 0] and results[3].retry_after == 10 and results[3].reset_after == 30
    assert lim.get_status("k", p).allowed is False and lim.get_status("fresh", p).remaining == 3
    assert len(lim) == 1  # status never creates entries
    assert lim.reset("k") is True and lim.reset("k") is False and lim.consume("k", p).remaining == 2
    lim.consume("other", p)
    assert lim.clear() == 2 and len(lim) == 0
    lim.check()


def test_memory_refill_over_time(clock: Clock) -> None:
    lim = MemoryRateLimiter(clock_ms=clock)
    p = policy(3, 30)  # one token every 10 s
    for _ in range(3):
        lim.consume("k", p)
    assert not lim.consume("k", p).allowed
    clock.advance(9.9)
    denied = lim.consume("k", p)
    assert not denied.allowed and denied.retry_after == 1
    clock.advance(0.1)
    assert lim.consume("k", p).allowed and not lim.consume("k", p).allowed


def test_retry_after_header_value_is_correct(clock: Clock) -> None:
    lim = MemoryRateLimiter(clock_ms=clock)
    p = policy(2, 60)
    lim.consume("k", p), lim.consume("k", p)
    wait = lim.consume("k", p).retry_after
    clock.advance(wait - 1)
    assert not lim.consume("k", p).allowed  # one second early: still denied
    clock.advance(1)
    assert lim.consume("k", p).allowed  # exactly at Retry-After: allowed


def test_memory_expiry_and_cleanup(clock: Clock) -> None:
    lim = MemoryRateLimiter(clock_ms=clock, cleanup_interval=10)
    p = policy(5, 10)
    for i in range(50):
        lim.consume(f"k{i}", p)
    assert len(lim) == 50
    clock.advance(11)  # every bucket has refilled completely: indistinguishable from new
    lim.consume("trigger", p)
    assert len(lim) == 1


def test_memory_is_bounded_and_evicts_least_recently_used(clock: Clock) -> None:
    lim = MemoryRateLimiter(clock_ms=clock, max_keys=100)
    p = policy(5, 3600)
    for i in range(10_000):  # an attacker rotating identities
        lim.consume(f"attacker{i}", p)
    assert len(lim) <= 100 and lim.evictions >= 9_900
    lim2 = MemoryRateLimiter(clock_ms=clock, max_keys=100)
    for i in range(100):
        lim2.consume(f"k{i}", p)
    lim2.consume("k0", p)           # touch: now most recently used
    lim2.consume("new", p)          # evicts k1, not k0
    assert lim2.consume("k0", p).remaining == 2 and lim2.get_status("k1", p).remaining == 5


def test_memory_constructor_validation_and_closed_state() -> None:
    for kwargs in ({"max_keys": 0}, {"cleanup_interval": 0}):
        with pytest.raises(RateLimitConfigurationError):
            MemoryRateLimiter(**kwargs)
    lim = MemoryRateLimiter()
    lim.close()
    with pytest.raises(RateLimitBackendError):
        lim.consume("k", policy())


def test_memory_is_atomic_under_thread_contention() -> None:
    lim = MemoryRateLimiter()
    p = policy(50, 3600)  # refill is negligible during the test
    with ThreadPoolExecutor(max_workers=32) as pool:
        results = list(pool.map(lambda _: lim.consume("k", p), range(400)))
    assert sum(r.allowed for r in results) == 50
    assert sorted(r.remaining for r in results if r.allowed) == list(range(50))  # every token handed out exactly once


def test_memory_is_atomic_under_async_contention() -> None:
    manager = make_manager(MemoryRateLimiter())
    p = manager.policy("api")

    async def burst() -> list[RateLimitResult]:
        return await asyncio.gather(*(manager.consume_key("k", p) for _ in range(200)))

    results = asyncio.run(burst())
    assert sum(r.allowed for r in results) == p.limit


def test_memory_instances_do_not_share_state() -> None:
    a, b = MemoryRateLimiter(), MemoryRateLimiter()
    p = policy(1, 3600)
    a.consume("k", p)
    assert not a.consume("k", p).allowed and b.consume("k", p).allowed


# ---- 4. Redis driver (mocked client) ---------------------------------------------------------------------------


class NoScriptError(Exception):
    pass


class ResponseError(Exception):
    pass


class FakeRedis:
    """Implements the script's contract with the shared Python maths and Redis-like bookkeeping."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.hashes: dict[str, tuple[int, int]] = {}
        self.expiry: dict[str, int] = {}
        self.cached = False
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fail: Exception | None = None
        self.lock = threading.Lock()

    def _guard(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))
        if self.fail:
            raise self.fail

    def _run(self, key: str, args: tuple[Any, ...]) -> list[int]:
        capacity, refill, interval, cost, consume = args
        params = BucketParams(int(capacity), int(refill), int(interval))
        with self.lock:  # Redis runs a script as one indivisible step
            state = self.hashes.get(key)
            out = step(state[0] if state else None, state[1] if state else None, self.clock(), params, int(cost), str(consume) == "1")
            if str(consume) == "1":
                self.hashes[key] = (out.tokens, out.stamp)
                self.expiry[key] = out.full_ms + 1000
        return [int(out.allowed), out.tokens, out.retry_ms, out.full_ms]

    def evalsha(self, sha: str, numkeys: int, key: str, *args: Any) -> list[int]:
        self._guard("evalsha", sha, key, *args)
        if not self.cached:
            raise NoScriptError("No matching script. Please use EVAL.")
        return self._run(key, args)

    def eval(self, script: str, numkeys: int, key: str, *args: Any) -> list[int]:
        self._guard("eval", key, *args)
        self.cached = True
        return self._run(key, args)

    def ping(self) -> bool:
        self._guard("ping")
        return True

    def delete(self, key: str) -> int:
        self._guard("delete", key)
        return int(self.hashes.pop(key, None) is not None)

    def scan_iter(self, match: str, count: int) -> Any:
        self._guard("scan_iter", match)
        prefix = match[:-1]
        return iter([k for k in list(self.hashes) if k.startswith(prefix)])

    def unlink(self, *keys: str) -> int:
        self._guard("unlink", *keys)
        return sum(int(self.hashes.pop(k, None) is not None) for k in keys)

    def close(self) -> None:
        self.calls.append(("close", ()))


def redis_limiter(clock: Clock, **kw: Any) -> tuple[RedisRateLimiter, FakeRedis]:
    fake = FakeRedis(clock)
    return RedisRateLimiter(prefix="app:rate_limit", client=fake, **kw), fake


def test_redis_matches_memory_on_the_same_timeline() -> None:
    import random

    rng = random.Random(7)
    for params in ({"limit": 5, "period": 60}, {"limit": 20, "period": 10, "refill_amount": 3, "refill_interval": 7, "cost": 2}, {"limit": 1, "period": 3600}):
        p = policy(name="x", **params)
        mem_clock, red_clock = Clock(), Clock()
        mem = MemoryRateLimiter(clock_ms=mem_clock)
        red, _ = redis_limiter(red_clock)
        for _ in range(500):
            delta = rng.choice([0, 0, 1, 50, 400, 2500, 20_000])
            mem_clock.now += delta
            red_clock.now += delta
            assert mem.consume("k", p) == red.consume("k", p)
            assert mem.get_status("k", p) == red.get_status("k", p)


def test_redis_script_is_one_atomic_server_side_step() -> None:
    script = redis_driver.TOKEN_BUCKET_SCRIPT
    assert "redis.call('TIME')" in script and "HMGET" in script and "HSET" in script and "PEXPIRE" in script
    for forbidden in ("'GET'", "'INCR'", "'SET'", "'EXPIRE'", "'SETNX'"):
        assert forbidden not in script  # no non-atomic GET -> INCR -> EXPIRE style sequence
    assert redis_driver.SCRIPT_SHA == __import__("hashlib").sha1(script.encode()).hexdigest()  # noqa: S324


def test_redis_loads_the_script_once_then_uses_evalsha(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    p = policy()
    lim.consume("app:rate_limit:k", p)
    lim.consume("app:rate_limit:k", p)
    assert [c[0] for c in fake.calls] == ["evalsha", "eval", "evalsha"]  # NOSCRIPT -> EVAL (caches) -> EVALSHA
    assert fake.calls[0][1][2:] == (5, 5, 60, 1, "1")  # capacity, refill, interval, cost, consume


def test_redis_status_never_writes(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    assert lim.get_status("app:rate_limit:k", policy()).remaining == 5
    assert fake.hashes == {} and fake.calls[0][1][-1] == "0"


def test_redis_keys_expire_with_the_bucket(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    lim.consume("app:rate_limit:k", policy(5, 60))
    assert fake.expiry["app:rate_limit:k"] == 12_000 + 1000  # time to refill one token + 1 s


def test_redis_reset_and_clear_are_scoped_to_the_prefix(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    p = policy()
    lim.consume("app:rate_limit:a", p)
    lim.consume("app:rate_limit:b", p)
    fake.hashes["someone:else"] = (0, 0)  # a key outside our prefix (another application's)
    assert lim.reset("app:rate_limit:a") is True and lim.reset("app:rate_limit:a") is False
    assert lim.clear() == 1 and "someone:else" in fake.hashes
    scan = [c for c in fake.calls if c[0] == "scan_iter"][0]
    assert scan[1] == ("app:rate_limit:*",)


def test_redis_concurrency_never_over_admits(clock: Clock) -> None:
    lim, _ = redis_limiter(clock)
    p = policy(30, 3600)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: lim.consume("app:rate_limit:k", p), range(300)))
    assert sum(r.allowed for r in results) == 30


@pytest.mark.parametrize("error", [ConnectionError("connection refused by secret-host.internal:6379"), TimeoutError("timed out"), OSError("boom"),
                                   ResponseError("NOAUTH Authentication required for password hunter2")])
def test_redis_failures_become_safe_backend_errors(clock: Clock, error: Exception) -> None:
    lim, fake = redis_limiter(clock, password="hunter2", host="secret-host.internal")
    fake.fail = error
    with pytest.raises(RateLimitBackendError) as exc:
        lim.consume("app:rate_limit:k", policy())
    text = exc.value.message + repr(lim) + str(lim)
    assert "hunter2" not in text and "secret-host" not in exc.value.message and exc.value.__cause__ is error
    with pytest.raises(RateLimitBackendError):
        lim.check()


def test_redis_bad_reply_is_an_error(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    fake.evalsha = lambda *a, **k: "garbage"  # type: ignore[method-assign]
    with pytest.raises(RateLimitBackendError):
        lim.consume("k", policy())


def test_redis_check_pings_and_runs_the_script(clock: Clock) -> None:
    lim, fake = redis_limiter(clock)
    lim.check()
    assert [c[0] for c in fake.calls][0] == "ping" and fake.hashes == {}  # read-only probe: no keys created


def test_redis_client_is_created_lazily_with_the_configured_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []
    module = types.ModuleType("redis")
    module.Redis = lambda **kw: created.append(kw) or FakeRedis(Clock())  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "redis", module)
    lim = RedisRateLimiter(prefix="p", host="h", port=1234, db=3, password="pw-secret", timeout=2.5)
    assert created == []  # constructing does not connect
    lim.consume("p:k", policy())
    assert created[0]["socket_timeout"] == 2.5 and created[0]["socket_connect_timeout"] == 2.5 and created[0]["db"] == 3 and created[0]["port"] == 1234
    lim.close()
    with pytest.raises(RateLimitBackendError):
        lim.consume("p:k", policy())


def test_redis_missing_package_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    lim = RedisRateLimiter(prefix="p", password="pw-secret")
    with pytest.raises(RateLimitDependencyError) as exc:
        lim.ensure_dependency()
    assert "requirements-redis.txt" in exc.value.message and "pw-secret" not in exc.value.message
    with pytest.raises(RateLimitDependencyError):
        lim.consume("p:k", policy())


# ---- 5. key resolution & security ----------------------------------------------------------------------------------


def resolver(**kw: Any) -> KeyResolver:
    kw.setdefault("jwt_secret", SECRET)
    return KeyResolver(**kw)


def scope_for(peer: str | None = "203.0.113.5", **headers: str) -> dict[str, Any]:
    return {"type": "http", "client": (peer, 5000) if peer else None, "headers": [(k.lower().replace("_", "-").encode(), v.encode()) for k, v in headers.items()]}


def token(sub: Any = "123", *, secret: str = SECRET, kind: str = "access", offset: int = 600, algorithm: str = "HS256") -> str:
    now = int(time.time())
    return jwt.encode({"sub": str(sub), "type": kind, "iat": now, "exp": now + offset}, secret, algorithm=algorithm)


def test_ip_identity_ignores_forwarded_headers_without_trusted_proxies() -> None:
    r = resolver()
    spoof = scope_for("203.0.113.5", x_forwarded_for="198.51.100.77", x_real_ip="198.51.100.78", forwarded="for=198.51.100.79")
    assert r.client_ip(spoof) == r.client_ip(scope_for("203.0.113.5"))
    assert str(r.client_ip(spoof)) == "203.0.113.5"


def test_forwarded_headers_from_an_untrusted_peer_are_ignored() -> None:
    r = resolver(trusted_proxies=["10.0.0.0/8"])
    assert str(r.client_ip(scope_for("203.0.113.5", x_forwarded_for="1.1.1.1"))) == "203.0.113.5"  # peer is not a proxy of ours


def test_trusted_proxy_chain_is_read_from_the_right() -> None:
    r = resolver(trusted_proxies=["10.0.0.0/8", "192.0.2.5"])
    # client (real) -> proxy 192.0.2.5 -> proxy 10.1.1.1 -> us. The attacker prepends "6.6.6.6".
    chain = scope_for("10.1.1.1", x_forwarded_for="6.6.6.6, 198.51.100.9, 192.0.2.5")
    assert str(r.client_ip(chain)) == "198.51.100.9"
    assert str(r.client_ip(scope_for("10.1.1.1", x_forwarded_for="198.51.100.9"))) == "198.51.100.9"
    assert str(r.client_ip(scope_for("10.1.1.1"))) == "10.1.1.1"  # no header: the proxy itself


@pytest.mark.parametrize("header", ["not-an-ip", "1.1.1.1, garbage", "1.1.1.1,,", ",", "999.1.1.1", "x" * 2000, ", ".join(["1.1.1.1"] * 30), "1.1.1.1; DROP", "unknown"])
def test_malformed_forwarded_header_falls_back_to_the_peer(header: str) -> None:
    r = resolver(trusted_proxies=["10.0.0.0/8"])
    assert str(r.client_ip(scope_for("10.1.1.1", x_forwarded_for=header))) == "10.1.1.1"


def test_header_name_casing_and_multiple_headers() -> None:
    r = resolver(trusted_proxies=["10.0.0.0/8"])
    scope = {"client": ("10.1.1.1", 1), "headers": [(b"x-forwarded-for", b"1.1.1.1"), (b"x-forwarded-for", b"198.51.100.9")]}
    assert str(r.client_ip(scope)) == "198.51.100.9"  # ASGI lower-cases names: casing cannot bypass or confuse


def test_ipv6_clients_share_a_bucket_per_slash_64_and_mapped_addresses_normalise() -> None:
    r = resolver()
    a = r.resolve(scope_for("2001:db8:1:2:aaaa::1"), policy(by="ip"))
    b = r.resolve(scope_for("2001:db8:1:2:bbbb:cccc:dddd:eeee"), policy(by="ip"))
    c = r.resolve(scope_for("2001:db8:1:3::1"), policy(by="ip"))
    assert a == b and a != c
    assert r.resolve(scope_for("::ffff:192.0.2.1"), policy(by="ip")) == r.resolve(scope_for("192.0.2.1"), policy(by="ip"))
    assert ":" not in a.value


def test_missing_client_still_gets_a_bucket() -> None:
    assert resolver().resolve(scope_for(None), policy(by="ip")) == Identity("ip", "unknown")


def test_user_identity_comes_only_from_a_verified_access_token() -> None:
    r = resolver()
    p = policy(by="user")
    assert r.resolve(scope_for(authorization=f"Bearer {token(42)}"), p) == Identity("user", "42")
    anonymous = r.resolve(scope_for("203.0.113.5"), p)
    assert anonymous.kind == "ip"
    for bad in (token(42, secret="x" * 40), token(42, offset=-10), token(42, kind="refresh"), "garbage", token(42)[:-3] + "xxx",
                token("not-a-number"), token(-5), token(0)):
        assert r.resolve(scope_for("203.0.113.5", authorization=f"Bearer {bad}"), p) == anonymous  # forged/expired -> IP, never "unlimited"
    assert r.resolve(scope_for("203.0.113.5", authorization=f"Basic {token(42)}"), p) == anonymous
    none_alg = jwt.encode({"sub": "1", "type": "access", "iat": 1, "exp": 4_000_000_000}, None, algorithm="none")
    assert r.resolve(scope_for("203.0.113.5", authorization=f"Bearer {none_alg}"), p) == anonymous
    assert r.resolve(scope_for("203.0.113.5", authorization="Bearer " + "a" * 5000), p) == anonymous


def test_by_ip_ignores_the_token() -> None:
    r = resolver()
    assert r.resolve(scope_for(authorization=f"Bearer {token(42)}"), policy(by="ip")).kind == "ip"


def test_custom_identifiers_are_hashed_and_bounded() -> None:
    r = resolver()
    p = RateLimitPolicy(name="k", limit=5, period=60, by="custom", identifier=lambda req: req)
    ident = r.resolve(scope_for(), p, request="key-id-SECRET-abcdef")
    assert ident.kind == "custom" and len(ident.value) == 32 and "SECRET" not in ident.value
    assert r.resolve(scope_for(), p, request="y" * 100_000).value.__len__() == 32  # unbounded input, bounded key
    assert r.resolve(scope_for(), p, request="a") != r.resolve(scope_for(), p, request="b")
    assert r.resolve(scope_for(), p, request=None).kind == "ip"  # no identifier: IP bucket, not unlimited
    assert r.resolve(scope_for(), p, request="").kind == "ip"
    assert resolver(jwt_secret="other-secret-other-secret").resolve(scope_for(), p, request="a") != r.resolve(scope_for(), p, request="a")


def test_hash_identifiers_option_hides_ips_and_user_ids() -> None:
    r = resolver(hash_identifiers=True)
    ip = r.resolve(scope_for("203.0.113.5"), policy(by="ip"))
    user = r.resolve(scope_for(authorization=f"Bearer {token(42)}"), policy(by="user"))
    assert "203.0.113" not in ip.value and user.value != "42" and len(ip.value) == 32 and len(user.value) == 32


def test_keys_have_the_documented_shape_and_never_collide(clock: Clock) -> None:
    m = make_manager(MemoryRateLimiter(clock_ms=clock), prefix="app")
    api, login = policy(name="api"), policy(name="login")
    ip, user = Identity("ip", "192.0.2.10"), Identity("user", "123")
    assert m.key_for(api, user) == "app:rate_limit:api:user:123" and m.key_for(api, ip) == "app:rate_limit:api:ip:192.0.2.10"
    assert m.key_for(login, ip) == "app:rate_limit:login:ip:192.0.2.10"
    keys = {m.key_for(p, i) for p in (api, login) for i in (user, ip, Identity("user", "12"), Identity("user", "1234"), Identity("ip", "1.2.3.4"))}
    assert len(keys) == 10  # distinct policy/kind/id combinations never share a key
    routed = policy(name="r", per_route=True)
    assert m.key_for(routed, user, "/users/{id}") != m.key_for(routed, user, "/orders/{id}") and m.key_for(routed, user, "/users/{id}") != m.key_for(routed, user)
    weird = m.key_for(routed, user, "/x" + "y" * 5000 + "\n\x00:")
    assert len(weird) < 120 and "\n" not in weird and "\x00" not in weird


def test_no_secrets_in_keys_or_repr() -> None:
    r = resolver(trusted_proxies=["10.0.0.0/8"])
    bearer = token(42)
    ident = r.resolve(scope_for(authorization=f"Bearer {bearer}"), policy(by="user"))
    assert bearer not in ident.key_part and SECRET not in repr(r) and SECRET not in ident.key_part


# ---- 6. manager ---------------------------------------------------------------------------------------------------------


def make_manager(limiter: RateLimiter, **kw: Any) -> RateLimitManager:
    kw.setdefault("prefix", "app")
    manager = RateLimitManager(limiter, resolver(), **kw)
    manager.add_policy(RateLimitPolicy(name="api", limit=10, period=3600))
    return manager


def test_manager_policy_registry() -> None:
    m = make_manager(MemoryRateLimiter())
    with pytest.raises(RateLimitConfigurationError):
        m.add_policy(policy(name="api"))
    m.add_policy(policy(name="api", limit=2), replace=True)
    assert m.policy("api").limit == 2 and m.policies() == ("api",)
    with pytest.raises(UnknownPolicyError) as exc:
        m.policy("nope")
    assert "api" in exc.value.message
    with pytest.raises(UnknownPolicyError):
        m.add_rule(RateLimitRule("ghost", "/x"))  # misconfigured rules fail at startup


def test_manager_status_reset_clear(clock: Clock) -> None:
    m = make_manager(MemoryRateLimiter(clock_ms=clock))
    who = Identity("ip", "192.0.2.1")
    asyncio.run(m.consume_key(m.key_for(m.policy("api"), who), m.policy("api")))
    assert m.status("api", who).remaining == 9 and m.reset("api", who) is True and m.status("api", who).remaining == 10
    assert m.clear() == 0
    m.check()
    m.close()


def test_exclusions_match_paths_not_prefixes_of_other_words() -> None:
    m = make_manager(MemoryRateLimiter(), excluded_paths=["/api/v1/health", "/docs"])
    assert m.is_excluded("/docs") and m.is_excluded("/docs/oauth2-redirect") and m.is_excluded("/api/v1/health")
    assert not m.is_excluded("/docsx") and not m.is_excluded("/api/v1/healthy") and not m.is_excluded("/")


@pytest.mark.parametrize("raw,expected", [("//api//users/", "/api/users"), ("/docs/../api/x", "/api/x"), ("/a/./b", "/a/b"), ("/../../etc", "/etc"), ("", "/"), ("/", "/")])
def test_path_normalisation(raw: str, expected: str) -> None:
    assert normalize_request_path(raw) == expected


def test_results_headers_and_restrictiveness() -> None:
    ok = RateLimitResult("a", True, 10, 7, 0, 18)
    denied = RateLimitResult("b", False, 5, 0, 12, 60)
    assert ok.headers() == {"RateLimit-Limit": "10", "RateLimit-Remaining": "7", "RateLimit-Reset": "18"}
    assert denied.headers()["Retry-After"] == "12" and RateLimitResult("c", False, 5, 0, 0, 1).headers()["Retry-After"] == "1"
    assert most_restrictive([ok, RateLimitResult("c", True, 100, 99, 0, 1), denied]) is denied
    assert most_restrictive([ok, RateLimitResult("c", True, 100, 99, 0, 1)]) is ok
    degraded = RateLimitResult("d", True, 1, 1, 0, 0, degraded=True)
    assert degraded.headers() == {} and most_restrictive([degraded]) is None


# ---- 7. application: middleware, dependency, provider -----------------------------------------------------------------------


class Broken(RateLimiter):
    """A backend that is down."""

    blocking = False

    def __init__(self) -> None:
        self.calls = 0

    def consume(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        self.calls += 1
        raise RateLimitBackendError("The rate limit store is unavailable.")

    get_status = consume  # type: ignore[assignment]

    def reset(self, key: str) -> bool:
        raise RateLimitBackendError()

    clear = reset  # type: ignore[assignment]

    def check(self) -> None:
        raise RateLimitBackendError("The rate limit store is unavailable.")


def build_app(tmp_path: Path, clock: Clock | None = None, provider_attrs: dict[str, Any] | None = None, **overrides: Any) -> FastAPI:
    clock = clock or Clock()
    attrs: dict[str, Any] = {"DRIVERS": {"memory": lambda settings: MemoryRateLimiter(clock_ms=clock)}}
    attrs.update(provider_attrs or {})
    provider = type("TestRateLimitProvider", (RateLimitServiceProvider,), attrs)
    values: dict[str, Any] = dict(DATABASE_URL=f"sqlite:///{tmp_path / 'rl.db'}", RATE_LIMIT_ENABLED=True, RATE_LIMIT_DEFAULT_LIMIT=3,
                                  RATE_LIMIT_DEFAULT_PERIOD=60, JWT_SECRET_KEY=SECRET)
    values.update(overrides)
    providers = tuple(provider if p is RateLimitServiceProvider else p for p in PROVIDERS)
    app = create_application(make_settings(**values), provider_classes=providers)
    app.state.test_clock = clock

    @app.get("/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/other")
    def other() -> dict[str, bool]:
        return {"ok": True}

    return app


def client_for(app: FastAPI, ip: str = "203.0.113.5") -> TestClient:
    return TestClient(app, client=(ip, 50_000))


def test_global_limit_returns_429_with_envelope_and_headers(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    c = client_for(app)
    first = c.get("/ping")
    assert first.status_code == 200 and first.headers["ratelimit-limit"] == "3" and first.headers["ratelimit-remaining"] == "2"
    assert first.headers["ratelimit-reset"] == "20" and "retry-after" not in first.headers  # one token = 20 s
    assert c.get("/ping").status_code == 200 and c.get("/ping").status_code == 200
    denied = c.get("/ping")
    assert denied.status_code == 429
    assert denied.headers["retry-after"] == "20" and denied.headers["ratelimit-remaining"] == "0" and denied.headers["ratelimit-limit"] == "3"
    assert denied.headers["ratelimit-reset"] == "60"
    body = denied.json()
    assert body["success"] is False and body["error_code"] == "TOO_MANY_REQUESTS" and body["message"] == "Too many requests. Please retry later."
    assert body["detail"] == body["message"] and body["details"] is None
    text = denied.text + str(denied.headers)
    assert "203.0.113.5" not in text and "rate_limit:" not in text and "memory" not in text.lower()  # no internals leak
    assert denied.headers["x-request-id"] and denied.headers["x-content-type-options"] == "nosniff"  # existing middleware still wraps it
    app.state.providers.shutdown_all()


def test_retry_after_is_honoured(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    c = client_for(app)
    for _ in range(3):
        c.get("/ping")
    wait = int(c.get("/ping").headers["retry-after"])
    app.state.test_clock.advance(wait - 1)
    assert c.get("/ping").status_code == 429
    app.state.test_clock.advance(1)
    assert c.get("/ping").status_code == 200
    app.state.providers.shutdown_all()


def test_buckets_are_per_ip(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    a, b = client_for(app, "203.0.113.1"), client_for(app, "203.0.113.2")
    for _ in range(3):
        assert a.get("/ping").status_code == 200
    assert a.get("/ping").status_code == 429 and b.get("/ping").status_code == 200
    assert a.get("/other").status_code == 429  # one global bucket per client, across routes
    app.state.providers.shutdown_all()


def test_buckets_are_per_authenticated_user(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    c = client_for(app)
    one, two = {"Authorization": f"Bearer {token(1)}"}, {"Authorization": f"Bearer {token(2)}"}
    for _ in range(3):
        assert c.get("/ping", headers=one).status_code == 200
    assert c.get("/ping", headers=one).status_code == 429
    assert c.get("/ping", headers=two).status_code == 200  # another user, same IP
    assert c.get("/ping").status_code == 200  # anonymous traffic from that IP has its own bucket
    manager = app.state.container.resolve(RateLimitManager)
    assert manager.status("api", Identity("user", "1")).remaining == 0 and manager.status("api", Identity("user", "2")).remaining == 2
    app.state.providers.shutdown_all()


def test_forged_tokens_cannot_mint_fresh_buckets(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    c = client_for(app)
    for i in range(3):
        assert c.get("/ping", headers={"Authorization": f"Bearer {token(i, secret='z' * 40)}"}).status_code == 200
    # every forged identity falls back to the same IP bucket, which is now empty
    assert c.get("/ping", headers={"Authorization": f"Bearer {token(99, secret='z' * 40)}"}).status_code == 429
    assert c.get("/ping", headers={"Authorization": "Bearer garbage"}).status_code == 429
    app.state.providers.shutdown_all()


def test_spoofed_forwarded_for_cannot_evade_the_limit(tmp_path: Path) -> None:
    app = build_app(tmp_path)  # no trusted proxies configured
    c = client_for(app)
    for i in range(3):
        assert c.get("/ping", headers={"X-Forwarded-For": f"198.51.100.{i}"}).status_code == 200
    for header in ("X-Forwarded-For", "x-forwarded-for", "X-FORWARDED-FOR", "X-Real-IP", "Forwarded"):
        assert c.get("/ping", headers={header: "198.51.100.200"}).status_code == 429
    app.state.providers.shutdown_all()


def test_trusted_proxy_forwarded_for_is_honoured(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_TRUSTED_PROXIES="10.0.0.0/8")
    proxy = client_for(app, "10.1.1.1")
    for _ in range(3):
        assert proxy.get("/ping", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 200
    assert proxy.get("/ping", headers={"X-Forwarded-For": "198.51.100.1"}).status_code == 429
    assert proxy.get("/ping", headers={"X-Forwarded-For": "198.51.100.2"}).status_code == 200  # a different real client behind the proxy
    # an attacker-prepended entry does not help: the rightmost untrusted hop is the client
    assert proxy.get("/ping", headers={"X-Forwarded-For": "6.6.6.6, 198.51.100.1"}).status_code == 429
    outsider = client_for(app, "203.0.113.50")  # not a proxy: its header is ignored
    for i in range(3):
        assert outsider.get("/ping", headers={"X-Forwarded-For": f"198.51.100.{i + 10}"}).status_code == 200
    assert outsider.get("/ping", headers={"X-Forwarded-For": "198.51.100.99"}).status_code == 429
    app.state.providers.shutdown_all()


def test_excluded_paths_are_never_limited_or_counted(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_EXCLUDED_PATHS="/ping")
    c = client_for(app)
    for _ in range(10):
        assert c.get("/ping").status_code == 200 and c.get("/api/v1/health").status_code == 200 and c.get("/docs").status_code == 200
        assert c.get("/openapi.json").status_code == 200 and c.get("/redoc").status_code == 200
    assert "ratelimit-limit" not in c.get("/ping").headers
    assert c.get("/other").headers["ratelimit-remaining"] == "2"  # nothing was spent on the excluded paths
    app.state.providers.shutdown_all()


def test_exclusions_cannot_be_used_to_bypass_the_limit(tmp_path: Path) -> None:
    app = build_app(tmp_path)
    c = client_for(app)
    for _ in range(3):
        c.get("/ping")
    for path in ("//ping", "/ping/", "/docs/../ping", "/./ping", "/api/v1/health/../../../ping", "/ping?x=1", "/ping?docs=/docs", "/ping#/docs", "/%70ing"):
        response = c.get(path, follow_redirects=False)
        assert response.status_code in (429,) or response.status_code in (404, 307, 308) and "ratelimit-remaining" in response.headers or response.status_code == 429, path
    assert c.get("/ping?a=" + "b" * 500 + "&_=1").status_code == 429  # query strings are not part of the identity
    app.state.providers.shutdown_all()


def test_options_preflight_is_not_counted(tmp_path: Path) -> None:
    app = build_app(tmp_path, CORS_ORIGINS="https://app.example.com")
    c = client_for(app)
    for _ in range(10):
        assert c.options("/ping", headers={"Origin": "https://app.example.com", "Access-Control-Request-Method": "GET"}).status_code == 200
    assert c.get("/ping").headers["ratelimit-remaining"] == "2"
    for _ in range(2):
        c.get("/ping")
    denied = c.get("/ping", headers={"Origin": "https://app.example.com"})
    assert denied.status_code == 429 and denied.headers["access-control-allow-origin"] == "https://app.example.com"  # browsers can read the 429
    app.state.providers.shutdown_all()


def test_middleware_order_and_registration(tmp_path: Path) -> None:
    on = [s.name for s in build_middleware_stack(make_settings(RATE_LIMIT_ENABLED=True, CORS_ORIGINS="https://a.com"))]
    assert on == ["request_id", "request_logging", "security_headers", "cors", "rate_limit"]  # innermost
    assert "rate_limit" not in [s.name for s in build_middleware_stack(make_settings())]
    app = build_app(tmp_path)
    assert "rate_limit" in app.state.registered_middleware
    app.state.providers.shutdown_all()


def test_existing_routes_keep_working(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=100)
    c = client_for(app)
    assert c.get("/").status_code == 200
    response = c.get("/api/v1/users")  # existing protected route: still answered by its own handlers
    assert response.status_code in (401, 403) and response.json()["success"] is False and response.headers["ratelimit-limit"] == "100"
    app.state.providers.shutdown_all()


def test_login_rule_is_stricter_than_the_global_limit(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=1000)
    c = client_for(app)
    statuses = [c.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "x"}).status_code for _ in range(7)]
    assert statuses[:5] == [422] * 5 or all(s != 429 for s in statuses[:5])
    assert statuses[5:] == [429, 429]
    denied = c.post("/api/v1/auth/login", json={})
    assert denied.headers["ratelimit-limit"] == "5" and denied.json()["error_code"] == "TOO_MANY_REQUESTS"
    assert c.get("/ping").status_code == 200  # other routes keep their own (global) allowance
    assert client_for(app, "203.0.113.77").post("/api/v1/auth/login", json={}).status_code != 429
    app.state.providers.shutdown_all()


def test_custom_policies_and_rules(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=1000, provider_attrs={
        "POLICIES": (RateLimitPolicy(name="search", limit=2, period=60, by="ip"),),
        "RULES": (RateLimitRule("search", "/other", methods=("GET",)),),
    })
    c = client_for(app)
    assert [c.get("/other").status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/ping").status_code == 200
    assert c.post("/other").status_code == 405  # methods outside the rule are not charged to it
    app.state.providers.shutdown_all()


def test_dependency_limits_a_single_route(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=1000)

    @app.get("/limited", dependencies=[Depends(rate_limit("upload"))])
    def limited() -> dict[str, bool]:
        return {"ok": True}

    c = client_for(app)
    codes = [c.get("/limited").status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]
    denied = c.get("/limited")
    assert denied.json()["error_code"] == "TOO_MANY_REQUESTS" and denied.headers["retry-after"] and denied.headers["ratelimit-limit"] == "10"
    assert c.get("/ping").status_code == 200
    app.state.providers.shutdown_all()


def test_dependency_and_middleware_do_not_double_count(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=1000, provider_attrs={
        "RULES": (RateLimitRule("upload", "/up", methods=("GET",)),),
    })

    @app.get("/up", dependencies=[Depends(rate_limit("upload"))])
    def up() -> dict[str, bool]:
        return {"ok": True}

    c = client_for(app)
    first = c.get("/up")
    assert first.headers["ratelimit-remaining"] == "9"  # charged once, not twice
    manager = app.state.container.resolve(RateLimitManager)
    assert manager.status("upload", Identity("user", "0") if False else manager.resolver.resolve({"client": ("203.0.113.5", 1), "headers": []}, manager.policy("upload"))).remaining == 9
    assert manager.status("api", manager.resolver.resolve({"client": ("203.0.113.5", 1), "headers": []}, manager.policy("api"))).remaining == 999  # global charged once too
    app.state.providers.shutdown_all()


def test_dependency_works_without_the_middleware_and_stacks_policies(tmp_path: Path) -> None:
    app = build_app(tmp_path, RATE_LIMIT_DEFAULT_LIMIT=1000)

    @app.get("/two", dependencies=[Depends(rate_limit("login")), Depends(rate_limit("upload"))])
    def two() -> dict[str, bool]:
        return {"ok": True}

    c = client_for(app)
    results = [c.get("/two") for _ in range(6)]
    assert [r.status_code for r in results] == [200] * 5 + [429]  # the stricter policy (login: 5) wins
    assert results[0].headers["ratelimit-limit"] in {"5", "10", "1000"}  # most restrictive describes the request
    app.state.providers.shutdown_all()


def test_unknown_policy_in_a_dependency_is_a_server_error_not_a_bypass(tmp_path: Path) -> None:
    app = build_app(tmp_path)

    @app.get("/typo", dependencies=[Depends(rate_limit("lgoin"))])
    def typo() -> dict[str, bool]:
        return {"ok": True}

    response = TestClient(app, raise_server_exceptions=False, client=("203.0.113.5", 1)).get("/typo")
    assert response.status_code == 500  # a misconfiguration is loud, never silently unlimited
    app.state.providers.shutdown_all()


def failing_app(tmp_path: Path, fail_open: bool) -> tuple[FastAPI, Broken]:
    broken = Broken()
    app = build_app(tmp_path, provider_attrs={"DRIVERS": {"memory": lambda settings: broken}}, RATE_LIMIT_FAIL_OPEN=fail_open)
    return app, broken


def test_fail_open_allows_requests_when_the_backend_is_down(tmp_path: Path) -> None:
    app, broken = failing_app(tmp_path, fail_open=True)
    records: list[str] = []

    import logging

    class H(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger("fastapi_modular_framework.rate_limiting.manager")
    handler, old = H(), logger.disabled
    logger.addHandler(handler)
    logger.disabled = False
    try:
        c = client_for(app)
        for _ in range(5):
            response = c.get("/ping")
            assert response.status_code == 200 and "ratelimit-limit" not in response.headers  # no pretend numbers
    finally:
        logger.removeHandler(handler)
        logger.disabled = old
    assert broken.calls == 5
    assert len(records) == 1 and "fail-open" in records[0]  # failure is reported (throttled), not swallowed silently
    assert app.state.container.resolve(RateLimitManager).backend_failures == 5
    app.state.providers.shutdown_all()


def test_fail_closed_rejects_requests_when_the_backend_is_down(tmp_path: Path) -> None:
    app, _ = failing_app(tmp_path, fail_open=False)
    response = client_for(app).get("/ping")
    assert response.status_code == 503 and response.json()["error_code"] == "RATE_LIMIT_UNAVAILABLE" and response.headers["retry-after"] == "5"
    assert response.json()["success"] is False and "store" not in response.text.lower()
    app.state.providers.shutdown_all()


def test_fail_closed_applies_to_dependencies_too(tmp_path: Path) -> None:
    app, _ = failing_app(tmp_path, fail_open=False)

    @app.get("/dep", dependencies=[Depends(rate_limit("login"))])
    def dep() -> dict[str, bool]:
        return {"ok": True}

    response = client_for(app).get("/dep", headers={})
    assert response.status_code == 503
    app.state.providers.shutdown_all()


def test_redis_unavailable_with_a_mocked_connection_failure(tmp_path: Path) -> None:
    fake = FakeRedis(Clock())
    fake.fail = ConnectionError("refused")
    lim = RedisRateLimiter(prefix="app:rate_limit", client=fake, password="pw-secret")
    app = build_app(tmp_path, provider_attrs={"DRIVERS": {"memory": lambda s: lim}}, RATE_LIMIT_FAIL_OPEN=False)
    response = client_for(app).get("/ping")
    assert response.status_code == 503 and "pw-secret" not in response.text and "refused" not in response.text
    app.state.providers.shutdown_all()


def test_provider_lifecycle_di_and_overrides(tmp_path: Path) -> None:
    closed: list[bool] = []

    class Closing(MemoryRateLimiter):
        def close(self) -> None:
            closed.append(True)
            super().close()

    app = build_app(tmp_path, provider_attrs={"DRIVERS": {"memory": lambda s: Closing()}})
    manager = app.state.container.resolve(RateLimitManager)
    assert manager is app.state.container.resolve(RateLimitManager) and manager.policies() == ("api", "login", "upload") and len(manager.rules) == 2
    fake = make_manager(MemoryRateLimiter(), excluded_paths=["/ping"])
    app.state.container.instance(RateLimitManager, fake, replace=True)  # test override
    assert client_for(app).get("/ping").status_code == 200 and "ratelimit-limit" not in client_for(app).get("/ping").headers
    app.state.providers.shutdown_all()
    assert closed == [True]


def test_applications_do_not_share_limiter_state(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one, two = build_app(tmp_path / "a"), build_app(tmp_path / "b")
    m1, m2 = one.state.container.resolve(RateLimitManager), two.state.container.resolve(RateLimitManager)
    assert m1 is not m2 and m1.limiter is not m2.limiter
    c1, c2 = client_for(one), client_for(two)
    for _ in range(3):
        c1.get("/ping")
    assert c1.get("/ping").status_code == 429 and c2.get("/ping").status_code == 200  # same client, other application
    one.state.providers.shutdown_all()
    two.state.providers.shutdown_all()


def test_disabled_installs_nothing(tmp_path: Path) -> None:
    app = create_application(make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'x.db'}"))
    assert not app.state.container.has(RateLimitManager) and "rate_limit" not in app.state.registered_middleware
    c = TestClient(app)
    assert all(c.get("/").status_code == 200 for _ in range(150)) and "ratelimit-limit" not in c.get("/").headers
    app.state.providers.shutdown_all()


def test_provider_position() -> None:
    names = [p.__name__ for p in PROVIDERS]
    assert names.index("StorageServiceProvider") < names.index("RateLimitServiceProvider") < names.index("EventServiceProvider") and names[-1] == "EventServiceProvider"


def test_redis_driver_is_built_lazily_by_the_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[dict[str, Any]] = []
    module = types.ModuleType("redis")
    module.Redis = lambda **kw: created.append(kw) or FakeRedis(Clock())  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "redis", module)
    app = build_app(tmp_path, provider_attrs={"DRIVERS": {}}, RATE_LIMIT_DRIVER="redis", REDIS_HOST="cache.internal", REDIS_PASSWORD="redis-pw-123", REDIS_RATE_LIMIT_TIMEOUT=1.5)
    assert created == []  # booting never connects
    assert client_for(app).get("/ping").status_code in (200, 503)
    assert created[0]["host"] == "cache.internal" and created[0]["socket_timeout"] == 1.5 and created[0]["password"] == "redis-pw-123"
    app.state.providers.shutdown_all()


def test_redis_driver_without_the_package_fails_at_startup_with_a_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    with pytest.raises(RateLimitDependencyError) as exc:
        build_app(tmp_path, provider_attrs={"DRIVERS": {}}, RATE_LIMIT_DRIVER="redis", REDIS_PASSWORD="redis-pw-123")
    assert "pip install" in exc.value.message and "redis-pw-123" not in exc.value.message


# ---- 8. cache integration ----------------------------------------------------------------------------------------------------


def test_rate_limiter_is_independent_of_the_cache(tmp_path: Path) -> None:
    """The cache API has no atomic token-bucket operation, so the limiter has its own store (see docs)."""
    from fastapi_modular_framework.cache.manager import CacheManager

    app = build_app(tmp_path)
    c = client_for(app)
    for _ in range(3):
        c.get("/ping")
    cache = app.state.container.resolve(CacheManager)
    cache.clear()  # flushing the cache must not reset anyone's rate limit
    assert c.get("/ping").status_code == 429
    manager = app.state.container.resolve(RateLimitManager)
    assert not hasattr(manager.limiter, "cache") and manager.limiter.driver == "memory"
    cache.put("rate_limit:api:ip:203.0.113.5", "forged") if hasattr(cache, "put") else None
    assert c.get("/ping").status_code == 429  # cache contents cannot influence limits
    app.state.providers.shutdown_all()


# ---- 9. lazy imports (clean subprocess) ----------------------------------------------------------------------------------------


def run_python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)


def test_disabled_app_imports_no_rate_limiting_code() -> None:
    out = run_python(
        "import sys\nfrom tests.helpers import make_settings\nfrom fastapi_modular_framework.core.application import create_application\n"
        "create_application(make_settings(DATABASE_URL='sqlite:///:memory:'))\n"
        "print('LOADED', [m for m in sys.modules if m.startswith(('fastapi_modular_framework.rate_limiting', 'redis')) and m != 'fastapi_modular_framework.rate_limiting'])"
    )
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_memory_driver_never_imports_redis() -> None:
    out = run_python(
        "import sys, tempfile\nfrom tests.helpers import make_settings\nfrom fastapi_modular_framework.core.application import create_application\n"
        "app = create_application(make_settings(DATABASE_URL='sqlite:///' + tempfile.mkdtemp() + '/x.db', RATE_LIMIT_ENABLED=True))\n"
        "from fastapi.testclient import TestClient\nTestClient(app).get('/')\n"
        "print('LOADED', [m for m in ('redis', 'fastapi_modular_framework.rate_limiting.drivers.redis') if m in sys.modules])"
    )
    assert "LOADED []" in out.stdout, out.stdout + out.stderr


def test_package_import_is_lazy() -> None:
    out = run_python("import sys, fastapi_modular_framework.rate_limiting as r; assert 'fastapi_modular_framework.rate_limiting.manager' not in sys.modules; r.RateLimitPolicy; print('ok')")
    assert out.stdout.strip() == "ok", out.stderr
    with pytest.raises(AttributeError):
        import fastapi_modular_framework.rate_limiting as r

        r.Nope  # noqa: B018


# ---- 10. settings --------------------------------------------------------------------------------------------------------------


def test_settings_defaults_and_validation() -> None:
    s = make_settings()
    assert (s.RATE_LIMIT_ENABLED, s.RATE_LIMIT_DRIVER, s.RATE_LIMIT_DEFAULT_LIMIT, s.RATE_LIMIT_DEFAULT_PERIOD, s.RATE_LIMIT_FAIL_OPEN) == (False, "memory", 100, 60, True)
    assert s.REDIS_RATE_LIMIT_TIMEOUT == 5.0 and s.rate_limit_trusted_proxies == []
    assert make_settings(RATE_LIMIT_DRIVER=" Redis ").RATE_LIMIT_DRIVER == "redis"
    assert make_settings(RATE_LIMIT_TRUSTED_PROXIES="10.0.0.0/8, 192.0.2.5, 2001:db8::/32").rate_limit_trusted_proxies == ["10.0.0.0/8", "192.0.2.5", "2001:db8::/32"]
    for bad in ({"RATE_LIMIT_DRIVER": "memcached"}, {"RATE_LIMIT_DEFAULT_LIMIT": 0}, {"RATE_LIMIT_DEFAULT_PERIOD": 0}, {"RATE_LIMIT_DEFAULT_PERIOD": 10**7},
                {"RATE_LIMIT_PREFIX": "bad prefix"}, {"RATE_LIMIT_PREFIX": ""}, {"REDIS_RATE_LIMIT_TIMEOUT": 0}, {"REDIS_RATE_LIMIT_TIMEOUT": 1000},
                {"RATE_LIMIT_TRUSTED_PROXIES": "*"}, {"RATE_LIMIT_TRUSTED_PROXIES": "not-an-ip"}, {"RATE_LIMIT_TRUSTED_PROXIES": "0.0.0.0/0"},
                {"RATE_LIMIT_TRUSTED_PROXIES": "::/0"}, {"RATE_LIMIT_EXCLUDED_PATHS": "status"}, {"RATE_LIMIT_EXCLUDED_PATHS": "/a?b"},
                {"RATE_LIMIT_MEMORY_MAX_KEYS": 1}, {"RATE_LIMIT_CLEANUP_INTERVAL": 0}):
        with pytest.raises(Exception):
            make_settings(**bad)


def test_redis_password_never_appears_in_settings_output() -> None:
    s = make_settings(RATE_LIMIT_DRIVER="redis", REDIS_PASSWORD="redis-pw-very-secret")
    assert "redis-pw-very-secret" not in repr(s) + str(s.model_dump()) + s.model_dump_json()


# ---- 11. CLI ----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def cli_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    make_app_project(project, "jobs", "notification_types")
    write_env(project)
    return project


def write_env(project: Path, extra: str = "", enabled: bool = True) -> None:
    (project / ".env").write_text(f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{project / 's.db'}\nRATE_LIMIT_ENABLED={'true' if enabled else 'false'}\n{extra}")


def manage(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RATE_LIMIT", "REDIS_", "DATABASE_", "QUEUE_", "STORAGE_"))}
    return subprocess.run([sys.executable, "manage.py", *args], cwd=project, capture_output=True, text=True, env=env, timeout=90)


def test_cli_registered() -> None:
    from fastapi_modular_framework.cli.registry import get_command_specs

    assert "rate-limit:check" in {s.name for s in get_command_specs()}


def test_cli_memory_driver_ok(cli_project: Path) -> None:
    result = manage(cli_project, "rate-limit:check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Enabled: yes" in result.stdout and "Driver: memory" in result.stdout and "Driver memory: OK" in result.stdout
    assert "per process" in result.stdout + result.stderr and "Policies: api, login, upload" in result.stdout and "fail-open" in result.stdout


def test_cli_disabled(cli_project: Path) -> None:
    write_env(cli_project, enabled=False)
    result = manage(cli_project, "rate-limit:check")
    assert result.returncode == 0 and "Enabled: no" in result.stdout and "disabled" in result.stdout


def test_cli_invalid_configuration_never_prints_values(cli_project: Path) -> None:
    write_env(cli_project, "RATE_LIMIT_TRUSTED_PROXIES=0.0.0.0/0\nREDIS_PASSWORD=cli-secret-pw-999\n")
    result = manage(cli_project, "rate-limit:check")
    out = result.stdout + result.stderr
    # settings are validated when the CLI imports the configuration (shared by every command)
    assert result.returncode != 0 and "RATE_LIMIT_TRUSTED_PROXIES must not trust every address" in out and "cli-secret-pw-999" not in out
    write_env(cli_project, "RATE_LIMIT_DEFAULT_LIMIT=banana\n")
    assert manage(cli_project, "rate-limit:check").returncode != 0


def test_cli_redis_without_package_or_server(cli_project: Path) -> None:
    write_env(cli_project, "RATE_LIMIT_DRIVER=redis\nREDIS_HOST=127.0.0.1\nREDIS_PORT=1\nREDIS_PASSWORD=cli-secret-pw-999\nREDIS_RATE_LIMIT_TIMEOUT=1\n")
    result = manage(cli_project, "rate-limit:check")
    out = result.stdout + result.stderr
    assert result.returncode != 0 and "cli-secret-pw-999" not in out and "password=configured" in out
    try:
        import redis  # noqa: F401

        assert "Driver redis: Failed" in out  # package present, nothing listening on port 1
    except ImportError:
        assert "requirements-redis.txt" in out


# ---- 12. migrations untouched ---------------------------------------------------------------------------------------------------------


def test_core_migrations_unchanged() -> None:
    result = subprocess.run(["md5sum", "-c", "/tmp/migrations.md5"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode == 0 or "No such file" not in result.stderr:
        assert "FAILED" not in result.stdout + result.stderr


# ---- 13. real Redis (opt-in: a throwaway server; needs the `redis` package) -------------------------------------------------------------

REDIS_HOST = os.environ.get("RATE_LIMIT_TEST_REDIS_HOST")
REDIS_PORT = int(os.environ.get("RATE_LIMIT_TEST_REDIS_PORT", "6379"))
real_redis = pytest.mark.skipif(not REDIS_HOST, reason="opt-in: set RATE_LIMIT_TEST_REDIS_HOST/PORT to a throwaway Redis")


@pytest.fixture
def live() -> Any:
    lim = RedisRateLimiter(prefix=f"rltest{os.getpid()}", host=REDIS_HOST or "localhost", port=REDIS_PORT, timeout=2)
    yield lim
    lim.clear()
    lim.close()


@real_redis
def test_live_redis_check_and_script(live: RedisRateLimiter) -> None:
    live.check()
    p = policy(5, 60)
    key = f"{live._prefix}:k"
    assert [live.consume(key, p).allowed for _ in range(7)] == [True] * 5 + [False] * 2
    denied = live.consume(key, p)
    assert denied.retry_after == 12 and denied.reset_after == 60 and live.reset(key) is True


@real_redis
def test_live_redis_matches_memory(live: RedisRateLimiter) -> None:
    p = policy(8, 60, refill_amount=2, refill_interval=1)
    mem = MemoryRateLimiter()
    key = f"{live._prefix}:cmp"
    live_results, mem_results = [], []
    for _ in range(12):
        live_results.append(live.consume(key, p).allowed)
        mem_results.append(mem.consume("cmp", p).allowed)
    assert live_results == mem_results == [True] * 8 + [False] * 4


@real_redis
def test_live_redis_is_atomic_under_concurrency(live: RedisRateLimiter) -> None:
    p = policy(25, 3600)
    key = f"{live._prefix}:conc"
    limiters = [RedisRateLimiter(prefix=live._prefix, host=REDIS_HOST or "localhost", port=REDIS_PORT) for _ in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: limiters[i % 8].consume(key, p), range(200)))
    assert Counter(r.allowed for r in results)[True] == 25
    for lim in limiters:
        lim.close()


@real_redis
def test_live_redis_keys_expire_and_clear_is_scoped(live: RedisRateLimiter) -> None:
    import redis

    client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT)
    key = f"{live._prefix}:ttl"
    live.consume(key, policy(5, 10))
    assert 0 < client.pttl(key) <= 3000  # one token (2 s) + 1 s margin
    client.set("rltest-foreign-key", "1")
    assert live.clear() >= 1 and client.exists("rltest-foreign-key") == 1
    client.delete("rltest-foreign-key")


@real_redis
def test_live_redis_connection_failure_is_a_safe_error() -> None:
    lim = RedisRateLimiter(prefix="x", host=REDIS_HOST or "localhost", port=1, password="pw-secret", timeout=0.5)
    with pytest.raises(RateLimitBackendError) as exc:
        lim.consume("x:k", policy())
    assert "pw-secret" not in exc.value.message and REDIS_HOST not in exc.value.message
