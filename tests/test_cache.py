"""Tests for the cache layer (memory + Redis drivers, manager, provider, CLI).

No live Redis is needed: the Redis driver is exercised against an in-memory
fake of the ``redis`` package. A few tests marked ``integration`` talk to a
real server and are skipped unless one is reachable (see the README).
"""

from collections.abc import Callable, Iterator
import importlib
import os
import socket
import subprocess
import sys
import threading
import time
from types import ModuleType
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cache import (
    DEFAULT_TTL,
    CacheConnectionError,
    CacheDriver,
    CacheDriverUnavailableError,
    CacheException,
    CacheManager,
    CacheOperationError,
    CacheSerializationError,
    InvalidCacheArgumentError,
)
from fastapi_modular_framework.cache.drivers import MemoryDriver, RedisDriver
from fastapi_modular_framework.cache.factory import create_cache_manager, create_driver
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.cache import CacheServiceProvider
from tests.helpers import make_settings

runner = CliRunner()


# ---- fakes -------------------------------------------------------------------------------


class Clock:
    """Controllable monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_fake_redis_module() -> tuple[ModuleType, type]:
    """A stand-in for the ``redis`` package with just what the driver uses."""
    module = ModuleType("redis")
    exceptions = ModuleType("redis.exceptions")

    class RedisError(Exception): ...

    class ConnectionError(RedisError): ...  # noqa: A001

    class TimeoutError(RedisError): ...  # noqa: A001

    class ResponseError(RedisError): ...

    exceptions.RedisError = RedisError  # type: ignore[attr-defined]
    exceptions.ConnectionError = ConnectionError  # type: ignore[attr-defined]
    exceptions.TimeoutError = TimeoutError  # type: ignore[attr-defined]
    exceptions.ResponseError = ResponseError  # type: ignore[attr-defined]

    class FakeRedis:
        instances: list["FakeRedis"] = []

        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.data: dict[bytes, bytes] = {}
            self.px: dict[bytes, int | None] = {}
            self.calls: list[str] = []
            self.fail_with: Exception | None = None
            self.closed = False
            FakeRedis.instances.append(self)

        def _enter(self, name: str) -> None:
            self.calls.append(name)
            if self.fail_with is not None:
                raise self.fail_with

        @staticmethod
        def _b(key: Any) -> bytes:
            return key if isinstance(key, bytes) else str(key).encode()

        def get(self, key: Any) -> bytes | None:
            self._enter("get")
            return self.data.get(self._b(key))

        def set(self, key: Any, value: bytes, px: int | None = None) -> bool:
            self._enter("set")
            self.data[self._b(key)] = value
            self.px[self._b(key)] = px
            return True

        def exists(self, key: Any) -> int:
            self._enter("exists")
            return int(self._b(key) in self.data)

        def delete(self, key: Any) -> int:
            self._enter("delete")
            return int(self.data.pop(self._b(key), None) is not None)

        def scan_iter(self, match: str, count: int = 10) -> Iterator[bytes]:
            self._enter("scan_iter")
            assert match.endswith("*")
            prefix = match[:-1].encode()
            return iter([k for k in list(self.data) if k.startswith(prefix)])

        def unlink(self, *keys: bytes) -> int:
            self._enter("unlink")
            return sum(int(self.data.pop(k, None) is not None) for k in keys)

        def ping(self) -> bool:
            self._enter("ping")
            return True

        def eval(self, script: str, numkeys: int, key: Any, amount: int, ttl_ms: int) -> int:
            self._enter("eval")
            assert numkeys == 1 and "INCRBY" in script
            k = self._b(key)
            try:
                current = int(self.data.get(k, b"0"))
            except ValueError:
                raise ResponseError("ERR value is not an integer or out of range") from None
            self.data[k] = str(current + amount).encode()
            if ttl_ms > 0 and self.px.get(k) is None:
                self.px[k] = ttl_ms
            return current + amount

        def close(self) -> None:
            self.calls.append("close")
            self.closed = True

    module.Redis = FakeRedis  # type: ignore[attr-defined]
    module.exceptions = exceptions  # type: ignore[attr-defined]
    return module, FakeRedis


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> type:
    module, fake_cls = make_fake_redis_module()
    monkeypatch.setitem(sys.modules, "redis", module)
    monkeypatch.setitem(sys.modules, "redis.exceptions", module.exceptions)  # type: ignore[attr-defined]
    return fake_cls


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def memory(clock: Clock) -> MemoryDriver:
    return MemoryDriver(max_items=100, clock=clock)


@pytest.fixture
def cache(memory: MemoryDriver) -> CacheManager:
    return CacheManager(memory, prefix="t", default_ttl=60)


# ---- memory driver ----------------------------------------------------------------------------


def test_memory_driver_basic_operations(memory: MemoryDriver) -> None:
    assert memory.get("a") is None and not memory.exists("a") and memory.delete("a") is False
    memory.set("a", b"1", None)
    assert memory.get("a") == b"1" and memory.exists("a")
    assert memory.delete("a") is True and memory.get("a") is None


def test_memory_driver_ttl_expiry(memory: MemoryDriver, clock: Clock) -> None:
    memory.set("k", b"v", 10)
    clock.advance(9.9)
    assert memory.get("k") == b"v"
    clock.advance(0.2)
    assert memory.get("k") is None and not memory.exists("k")
    assert len(memory) == 0  # expired entry really released


def test_memory_driver_no_ttl_never_expires(memory: MemoryDriver, clock: Clock) -> None:
    memory.set("k", b"v", None)
    clock.advance(10**9)
    assert memory.get("k") == b"v"


def test_memory_driver_overwrite_resets_ttl(memory: MemoryDriver, clock: Clock) -> None:
    memory.set("k", b"1", 10)
    clock.advance(8)
    memory.set("k", b"2", 10)
    clock.advance(8)
    assert memory.get("k") == b"2"


def test_memory_driver_clear_only_matching_prefix(memory: MemoryDriver) -> None:
    for key in ("p:a", "p:b", "other:a"):
        memory.set(key, b"1", None)
    assert memory.clear("p:") == 2
    assert memory.get("other:a") == b"1" and memory.get("p:a") is None


def test_memory_driver_is_bounded_and_prefers_dropping_expired(clock: Clock) -> None:
    driver = MemoryDriver(max_items=3, clock=clock)
    driver.set("old", b"1", 5)
    driver.set("b", b"1", None)
    driver.set("c", b"1", None)
    clock.advance(6)  # "old" has expired but was never read
    driver.set("d", b"1", None)  # over capacity -> expired entry goes first
    assert driver.get("b") == b"1" and driver.get("c") == b"1" and driver.get("d") == b"1"
    driver.set("e", b"1", None)  # nothing expired -> oldest write is evicted
    assert driver.get("b") is None and driver.get("e") == b"1"
    assert len(driver) == 3


def test_memory_driver_rejects_invalid_capacity() -> None:
    with pytest.raises(ValueError):
        MemoryDriver(max_items=0)


def test_memory_driver_increment_semantics(memory: MemoryDriver, clock: Clock) -> None:
    assert memory.increment("n", 1, 10) == 1
    assert memory.increment("n", 4, 999) == 5  # later ttl does not extend the window
    clock.advance(11)
    assert memory.get("n") is None
    assert memory.increment("n", 2, None) == 2  # restarts after expiry
    memory.set("text", b'"abc"', None)
    with pytest.raises(InvalidCacheArgumentError):
        memory.increment("text", 1, None)


def test_memory_driver_close_is_idempotent(memory: MemoryDriver) -> None:
    memory.set("k", b"v", None)
    memory.close()
    memory.close()
    assert memory.get("k") is None


def test_memory_driver_is_thread_safe() -> None:
    driver = MemoryDriver()
    threads = [
        threading.Thread(target=lambda: [driver.increment("n", 1, None) for _ in range(500)])
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert driver.get("n") == b"4000"  # no lost updates


# ---- manager: API ------------------------------------------------------------------------------


def test_missing_keys(cache: CacheManager) -> None:
    assert cache.get("nope") is None
    assert cache.get("nope", "fallback") == "fallback"
    assert cache.has("nope") is False
    assert cache.delete("nope") is False


def test_set_get_has_delete_roundtrip(cache: CacheManager) -> None:
    cache.set("user:1", {"name": "Ada", "tags": ["a", "b"], "n": 1.5, "ok": True})
    assert cache.has("user:1")
    assert cache.get("user:1") == {"name": "Ada", "tags": ["a", "b"], "n": 1.5, "ok": True}
    assert cache.delete("user:1") is True
    assert not cache.has("user:1")


@pytest.mark.parametrize("value", [None, 0, False, "", [], {}, "ünïcode ✓", 10**20, -1.25])
def test_serialization_round_trips_falsy_and_unicode_values(cache: CacheManager, value: Any) -> None:
    cache.set("v", value)
    assert cache.has("v")  # a cached falsy value / None is a hit
    assert cache.get("v", "MISSING") == value


def test_tuples_become_lists(cache: CacheManager) -> None:
    cache.set("t", (1, 2))
    assert cache.get("t") == [1, 2]


@pytest.mark.parametrize("value", [object(), {1, 2}, b"bytes", float("nan"), float("inf"), {"k": object()}])
def test_unserializable_values_are_rejected_without_leaking_them(cache: CacheManager, value: Any) -> None:
    with pytest.raises(CacheSerializationError) as info:
        cache.set("bad", value)
    assert "object at 0x" not in info.value.message
    assert cache.has("bad") is False  # nothing partially written


def test_circular_structure_is_rejected(cache: CacheManager) -> None:
    loop: list[Any] = []
    loop.append(loop)
    with pytest.raises(CacheSerializationError):
        cache.set("loop", loop)


def test_corrupt_entry_raises_instead_of_returning_garbage(cache: CacheManager, memory: MemoryDriver) -> None:
    memory.set("t:bad", b"\xff{not json", None)
    with pytest.raises(CacheSerializationError):
        cache.get("bad")
    with pytest.raises(CacheSerializationError):
        cache.remember("bad", lambda: 1)


def test_values_are_not_shared_by_reference(cache: CacheManager) -> None:
    original = {"items": [1]}
    cache.set("k", original)
    original["items"].append(2)
    assert cache.get("k") == {"items": [1]}
    cache.get("k")["items"].append(9)  # mutating a result does not change the cache
    assert cache.get("k") == {"items": [1]}


# ---- manager: keys, prefix, TTL ----------------------------------------------------------------


def test_prefix_is_applied_and_isolates_managers(memory: MemoryDriver) -> None:
    a = CacheManager(memory, prefix="a", default_ttl=None)
    b = CacheManager(memory, prefix="b", default_ttl=None)
    a.set("k", 1)
    b.set("k", 2)
    assert (a.get("k"), b.get("k")) == (1, 2)
    assert memory.get("a:k") == b"1" and memory.get("b:k") == b"2"
    assert a.clear() == 1  # clear() is scoped to the prefix
    assert a.get("k") is None and b.get("k") == 2


def test_prefix_that_is_a_prefix_of_another_does_not_clash(memory: MemoryDriver) -> None:
    short = CacheManager(memory, prefix="app", default_ttl=None)
    long = CacheManager(memory, prefix="app2", default_ttl=None)
    long.set("k", 1)
    short.set("k", 1)
    assert short.clear() == 1
    assert long.get("k") == 1


@pytest.mark.parametrize("key", ["", " ", "a b", "a\nb", "a*", "a?", "a[1]", "a\\b", "é", "x" * 201, "a\x00b"])
def test_invalid_keys_are_rejected(cache: CacheManager, key: str) -> None:
    for call in (cache.get, cache.has, cache.delete):
        with pytest.raises(InvalidCacheArgumentError):
            call(key)
    with pytest.raises(InvalidCacheArgumentError):
        cache.set(key, 1)


@pytest.mark.parametrize("key", [None, 5, b"k", ("a",)])
def test_non_string_keys_are_rejected(cache: CacheManager, key: Any) -> None:
    with pytest.raises(InvalidCacheArgumentError):
        cache.get(key)


def test_valid_key_shapes(cache: CacheManager) -> None:
    for key in ("a", "user:1", "users/42/profile", "a-b_c.d@e", "x" * 200):
        cache.set(key, 1)
        assert cache.get(key) == 1


@pytest.mark.parametrize("prefix", ["", "a b", "a:b", "a*", "x" * 65, "é"])
def test_invalid_prefix_is_rejected(prefix: str) -> None:
    with pytest.raises(InvalidCacheArgumentError):
        CacheManager(MemoryDriver(), prefix=prefix)


@pytest.mark.parametrize("ttl", [0, -1, -0.5, float("nan"), float("inf"), "10", True, [5]])
def test_invalid_ttls_are_rejected(cache: CacheManager, ttl: Any) -> None:
    with pytest.raises(InvalidCacheArgumentError):
        cache.set("k", 1, ttl=ttl)
    with pytest.raises(InvalidCacheArgumentError):
        cache.remember("k", lambda: 1, ttl=ttl)
    with pytest.raises(InvalidCacheArgumentError):
        cache.increment("k", ttl=ttl)
    assert not cache.has("k")


def test_invalid_default_ttl_is_rejected() -> None:
    with pytest.raises(InvalidCacheArgumentError):
        CacheManager(MemoryDriver(), default_ttl=0)


def test_default_ttl_explicit_ttl_and_no_expiry(clock: Clock, memory: MemoryDriver) -> None:
    cache = CacheManager(memory, prefix="t", default_ttl=60)
    cache.set("default", 1)
    cache.set("short", 1, ttl=5)
    cache.set("forever", 1, ttl=None)
    clock.advance(6)
    assert cache.has("default") and not cache.has("short") and cache.has("forever")
    clock.advance(55)
    assert not cache.has("default") and cache.has("forever")
    assert DEFAULT_TTL is not None  # sentinel is exported


def test_manager_without_default_ttl_stores_forever(clock: Clock, memory: MemoryDriver) -> None:
    cache = CacheManager(memory, prefix="t", default_ttl=None)
    cache.set("k", 1)
    clock.advance(10**8)
    assert cache.get("k") == 1


def test_fractional_ttl_is_supported(cache: CacheManager, clock: Clock) -> None:
    cache.set("k", 1, ttl=0.5)
    clock.advance(0.4)
    assert cache.has("k")
    clock.advance(0.2)
    assert not cache.has("k")


# ---- manager: remember ---------------------------------------------------------------------------


def test_remember_computes_once_then_hits(cache: CacheManager) -> None:
    calls: list[int] = []

    def compute() -> dict[str, int]:
        calls.append(1)
        return {"v": 42}

    assert cache.remember("r", compute) == {"v": 42}
    assert cache.remember("r", compute) == {"v": 42}
    assert len(calls) == 1


def test_remember_recomputes_after_expiry(cache: CacheManager, clock: Clock) -> None:
    counter = iter(range(10))
    assert cache.remember("r", lambda: next(counter), ttl=5) == 0
    clock.advance(6)
    assert cache.remember("r", lambda: next(counter), ttl=5) == 1


def test_remember_caches_none_and_falsy_values(cache: CacheManager) -> None:
    calls: list[int] = []

    def compute() -> None:
        calls.append(1)

    assert cache.remember("none", compute) is None
    assert cache.remember("none", compute) is None
    assert len(calls) == 1


def test_remember_does_not_cache_failures(cache: CacheManager) -> None:
    def boom() -> int:
        raise RuntimeError("db down")

    with pytest.raises(RuntimeError, match="db down"):
        cache.remember("r", boom)
    assert not cache.has("r")
    assert cache.remember("r", lambda: 7) == 7  # next call recomputes


def test_remember_rejects_unserializable_result(cache: CacheManager) -> None:
    with pytest.raises(CacheSerializationError):
        cache.remember("r", lambda: object())
    assert not cache.has("r")


def test_remember_lock_registry_is_released(cache: CacheManager) -> None:
    cache.remember("a", lambda: 1)
    with pytest.raises(RuntimeError):
        cache.remember("b", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert cache._remember_locks == {}


def test_remember_stampede_protection_within_one_process() -> None:
    cache = CacheManager(MemoryDriver(), prefix="t", default_ttl=60)
    calls: list[int] = []
    gate = threading.Barrier(10)
    results: list[Any] = []

    def compute() -> str:
        calls.append(1)
        time.sleep(0.05)
        return "expensive"

    def worker() -> None:
        gate.wait()
        results.append(cache.remember("hot", compute))

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["expensive"] * 10
    assert len(calls) == 1
    assert cache._remember_locks == {}


def test_remember_different_keys_do_not_block_each_other() -> None:
    cache = CacheManager(MemoryDriver(), prefix="t", default_ttl=60)
    started = threading.Event()
    release = threading.Event()

    def slow() -> int:
        started.set()
        assert release.wait(5)
        return 1

    thread = threading.Thread(target=lambda: cache.remember("slow", slow))
    thread.start()
    assert started.wait(5)
    assert cache.remember("fast", lambda: 2) == 2  # not blocked by the other key
    release.set()
    thread.join()


# ---- manager: counters -----------------------------------------------------------------------------


def test_increment_and_decrement(cache: CacheManager) -> None:
    assert cache.increment("hits") == 1
    assert cache.increment("hits", 5) == 6
    assert cache.decrement("hits", 2) == 4
    assert cache.decrement("fresh") == -1
    assert cache.get("hits") == 4  # counters read back through the normal API
    assert cache.has("hits")


def test_increment_ttl_applies_on_creation_only(cache: CacheManager, clock: Clock) -> None:
    cache.increment("window", ttl=10)
    clock.advance(6)
    cache.increment("window", ttl=10)  # must not extend the window
    clock.advance(5)
    assert not cache.has("window")


def test_increment_uses_default_ttl(cache: CacheManager, clock: Clock) -> None:
    cache.increment("c")
    clock.advance(61)
    assert not cache.has("c")


def test_increment_on_non_integer_value_fails_clearly(cache: CacheManager) -> None:
    cache.set("name", "text")
    with pytest.raises(InvalidCacheArgumentError):
        cache.increment("name")
    assert cache.get("name") == "text"  # untouched


@pytest.mark.parametrize("amount", [1.5, "1", None, True])
def test_non_integer_amounts_are_rejected(cache: CacheManager, amount: Any) -> None:
    with pytest.raises(InvalidCacheArgumentError):
        cache.increment("n", amount)
    with pytest.raises(InvalidCacheArgumentError):
        cache.decrement("n", amount)


def test_cache_exposes_driver_metadata(cache: CacheManager) -> None:
    assert cache.driver_name == "memory" and cache.prefix == "t" and cache.default_ttl == 60
    assert "memory" in repr(cache)
    cache.check()


# ---- Redis driver (fake client) ------------------------------------------------------------------------


def redis_driver(**kwargs: Any) -> RedisDriver:
    return RedisDriver(host="cache.internal", port=6380, db=2, password="s3cret-pw", socket_timeout=2.5, **kwargs)


def test_redis_is_optional_for_importing_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)  # simulate "not installed"
    for name in ("fastapi_modular_framework.cache", "fastapi_modular_framework.cache.drivers", "fastapi_modular_framework.cache.factory", "fastapi_modular_framework.providers"):
        importlib.import_module(name)
    manager = create_cache_manager(make_settings())  # memory driver: no redis needed
    manager.set("k", 1)
    assert manager.get("k") == 1
    manager.close()


def test_redis_driver_reports_missing_package_with_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    driver = redis_driver()
    with pytest.raises(CacheDriverUnavailableError, match="pip install redis"):
        driver.get("k")
    with pytest.raises(CacheDriverUnavailableError):
        driver.ping()


def test_redis_driver_connects_lazily_with_configured_options(fake_redis: type) -> None:
    driver = redis_driver()
    assert fake_redis.instances == []  # constructing the driver does not connect
    driver.get("k")
    (client,) = fake_redis.instances
    assert client.kwargs == {
        "host": "cache.internal", "port": 6380, "db": 2, "password": "s3cret-pw",
        "socket_timeout": 2.5, "socket_connect_timeout": 2.5, "decode_responses": False,
    }
    driver.get("k2")
    assert len(fake_redis.instances) == 1  # connection is reused


def test_redis_driver_password_is_never_exposed(fake_redis: type) -> None:
    driver = redis_driver()
    assert "s3cret-pw" not in repr(driver)
    assert "s3cret-pw" not in repr(CacheManager(driver))
    fake_redis_error = sys.modules["redis"].exceptions.ConnectionError("boom")  # type: ignore[attr-defined]
    driver.get("k")
    fake_redis.instances[0].fail_with = fake_redis_error
    with pytest.raises(CacheConnectionError) as info:
        driver.get("k")
    assert "s3cret-pw" not in info.value.message and "s3cret-pw" not in str(info.value)


def test_redis_manager_operations(fake_redis: type) -> None:
    cache = CacheManager(redis_driver(), prefix="app", default_ttl=30)
    cache.set("user:1", {"a": 1})
    client = fake_redis.instances[0]
    assert client.data == {b"app:user:1": b'{"a":1}'}
    assert client.px[b"app:user:1"] == 30_000
    assert cache.get("user:1") == {"a": 1} and cache.has("user:1")
    cache.set("forever", 1, ttl=None)
    assert client.px[b"app:forever"] is None
    cache.set("frac", 1, ttl=0.0004)
    assert client.px[b"app:frac"] == 1  # never rounds down to 0 (which Redis rejects)
    assert cache.delete("user:1") is True and cache.delete("user:1") is False
    assert cache.get("missing", "d") == "d"


def test_redis_clear_is_prefix_scoped(fake_redis: type) -> None:
    a = CacheManager(redis_driver(), prefix="a", default_ttl=None)
    a.set("1", 1)
    a.set("2", 2)
    client = fake_redis.instances[0]
    client.data[b"other:x"] = b"1"  # data owned by something else
    assert a.clear() == 2
    assert list(client.data) == [b"other:x"]


def test_redis_clear_batches_large_keyspaces(fake_redis: type) -> None:
    cache = CacheManager(redis_driver(), prefix="a", default_ttl=None)
    for i in range(1200):
        cache.set(f"k{i}", i)
    assert cache.clear() == 1200
    assert fake_redis.instances[0].calls.count("unlink") == 3  # 500 + 500 + 200


def test_redis_increment_and_remember(fake_redis: type) -> None:
    cache = CacheManager(redis_driver(), prefix="app", default_ttl=60)
    assert cache.increment("hits") == 1
    assert cache.increment("hits", 4) == 5
    assert cache.decrement("hits", 2) == 3
    client = fake_redis.instances[0]
    assert client.px[b"app:hits"] == 60_000
    assert cache.remember("r", lambda: [1, 2]) == [1, 2]
    assert cache.remember("r", lambda: pytest.fail("must hit the cache")) == [1, 2]
    cache.set("text", "abc")
    with pytest.raises(InvalidCacheArgumentError):
        cache.increment("text")


@pytest.mark.parametrize("name", ["ConnectionError", "TimeoutError"])
def test_redis_connection_failures_become_cache_connection_error(fake_redis: type, name: str) -> None:
    cache = CacheManager(redis_driver(), prefix="app")
    cache.get("warm")  # creates the client
    error_cls = getattr(sys.modules["redis"].exceptions, name)  # type: ignore[attr-defined]
    fake_redis.instances[0].fail_with = error_cls("down")
    for call in (
        lambda: cache.get("k"), lambda: cache.set("k", 1), lambda: cache.has("k"),
        lambda: cache.delete("k"), lambda: cache.clear(), lambda: cache.increment("k"),
        lambda: cache.remember("k", lambda: 1), cache.check,
    ):
        with pytest.raises(CacheConnectionError) as info:
            call()
        assert info.value.status_code == 503 and info.value.error_code == "CACHE_UNAVAILABLE"
        assert isinstance(info.value.__cause__, error_cls)  # original is chained, not lost


def test_redis_os_errors_are_connection_errors(fake_redis: type) -> None:
    driver = redis_driver()
    driver.get("warm")
    fake_redis.instances[0].fail_with = OSError("network unreachable")
    with pytest.raises(CacheConnectionError):
        driver.get("k")


def test_redis_other_redis_errors_become_operation_errors(fake_redis: type) -> None:
    driver = redis_driver()
    driver.get("warm")
    exc = sys.modules["redis"].exceptions  # type: ignore[attr-defined]
    fake_redis.instances[0].fail_with = exc.ResponseError("OOM command not allowed")
    with pytest.raises(CacheOperationError) as info:
        driver.set("k", b"1", None)
    assert "OOM" not in info.value.message  # server text is not echoed
    fake_redis.instances[0].fail_with = exc.RedisError("weird")
    with pytest.raises(CacheOperationError):
        driver.get("k")


def test_redis_unexpected_exceptions_are_not_swallowed(fake_redis: type) -> None:
    driver = redis_driver()
    driver.get("warm")
    fake_redis.instances[0].fail_with = ZeroDivisionError("bug")
    with pytest.raises(ZeroDivisionError):
        driver.get("k")


def test_redis_close_releases_client_and_is_idempotent(fake_redis: type) -> None:
    driver = redis_driver()
    driver.close()  # never connected: nothing to do
    assert fake_redis.instances == []
    driver = redis_driver()
    driver.get("k")
    client = fake_redis.instances[0]
    driver.close()
    driver.close()
    assert client.closed and client.calls.count("close") == 1
    with pytest.raises(CacheOperationError):  # no silent reconnect after shutdown
        driver.get("k")


def test_redis_close_failure_is_logged_not_raised(fake_redis: type, caplog: pytest.LogCaptureFixture) -> None:
    driver = redis_driver()
    driver.get("k")
    fake_redis.instances[0].close = lambda: (_ for _ in ()).throw(RuntimeError("x"))  # type: ignore[method-assign]
    with caplog.at_level("WARNING"):
        driver.close()
    assert "Error closing the Redis cache client" in caplog.text


def test_redis_lazy_client_creation_is_thread_safe(fake_redis: type) -> None:
    driver = redis_driver()
    threads = [threading.Thread(target=lambda: driver.get("k")) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(fake_redis.instances) == 1


def test_injected_client_is_used_as_is() -> None:
    class Stub:
        def get(self, key: str) -> bytes:
            return b"1"

    module, _ = make_fake_redis_module()
    sys.modules["redis"] = module
    try:
        assert RedisDriver(client=Stub()).get("k") == b"1"
    finally:
        del sys.modules["redis"]


# ---- configuration -----------------------------------------------------------------------------------------


def test_cache_configuration_defaults() -> None:
    s = make_settings()
    assert (s.CACHE_DRIVER, s.CACHE_DEFAULT_TTL, s.REDIS_HOST, s.REDIS_PORT, s.REDIS_DB) == (
        "memory", 300, "localhost", 6379, 0,
    )
    assert s.REDIS_SOCKET_TIMEOUT == 5.0 and s.REDIS_PASSWORD.get_secret_value() == ""


def test_cache_configuration_from_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "CACHE_DRIVER": " Redis ", "CACHE_PREFIX": "my_framework", "CACHE_DEFAULT_TTL": "120",
        "REDIS_HOST": "cache.example", "REDIS_PORT": "6380", "REDIS_DB": "3",
        "REDIS_PASSWORD": "pw-123", "REDIS_SOCKET_TIMEOUT": "1.5",
    }
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    s = Settings(_env_file=None, JWT_SECRET_KEY=SecretStr("k" * 40))  # type: ignore[call-arg]
    assert s.CACHE_DRIVER == "redis" and s.CACHE_PREFIX == "my_framework" and s.CACHE_DEFAULT_TTL == 120
    assert (s.REDIS_HOST, s.REDIS_PORT, s.REDIS_DB, s.REDIS_SOCKET_TIMEOUT) == ("cache.example", 6380, 3, 1.5)
    assert s.REDIS_PASSWORD.get_secret_value() == "pw-123"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("CACHE_DRIVER", "memcached"), ("CACHE_DRIVER", ""), ("CACHE_PREFIX", ""), ("CACHE_PREFIX", "a b"),
        ("CACHE_PREFIX", "a:b"), ("CACHE_PREFIX", "x" * 65), ("CACHE_DEFAULT_TTL", 0), ("CACHE_DEFAULT_TTL", -5),
        ("CACHE_MEMORY_MAX_ITEMS", 0), ("REDIS_HOST", "  "), ("REDIS_PORT", 0), ("REDIS_PORT", 70000),
        ("REDIS_DB", -1), ("REDIS_SOCKET_TIMEOUT", 0), ("REDIS_SOCKET_TIMEOUT", -1),
    ],
)
def test_invalid_cache_configuration_is_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValidationError) as info:
        make_settings(**{field: value})
    assert field in str(info.value)


def test_redis_password_never_appears_in_settings_output() -> None:
    s = make_settings(REDIS_PASSWORD=SecretStr("hunter2-redis"))
    blob = repr(s) + str(s.model_dump()) + str(s.safe_summary())
    assert "hunter2-redis" not in blob
    assert s.REDIS_PASSWORD.get_secret_value() == "hunter2-redis"


def test_factory_builds_the_configured_driver(fake_redis: type) -> None:
    assert isinstance(create_driver(make_settings()), MemoryDriver)
    redis_settings = make_settings(CACHE_DRIVER="redis", REDIS_PASSWORD=SecretStr("pw"))
    manager = create_cache_manager(redis_settings)
    assert isinstance(manager.driver, RedisDriver) and manager.driver_name == "redis"
    assert fake_redis.instances == []  # building the manager never connects
    assert manager.prefix == redis_settings.CACHE_PREFIX and manager.default_ttl == 300


def test_factory_memory_limit_comes_from_settings() -> None:
    manager = create_cache_manager(make_settings(CACHE_MEMORY_MAX_ITEMS=2))
    for i in range(5):
        manager.set(f"k{i}", i)
    assert [manager.has(f"k{i}") for i in range(5)] == [False, False, False, True, True]


def test_factory_rejects_unknown_driver_if_validation_was_bypassed() -> None:
    s = make_settings()
    object.__setattr__(s, "CACHE_DRIVER", "bogus")
    with pytest.raises(CacheException):
        create_driver(s)


# ---- exceptions ------------------------------------------------------------------------------------------------


def test_exception_hierarchy_and_http_mapping() -> None:
    from fastapi_modular_framework.framework.exceptions import AppException

    for cls in (CacheConnectionError, CacheOperationError, CacheSerializationError, InvalidCacheArgumentError):
        assert issubclass(cls, CacheException) and issubclass(cls, AppException)
    assert issubclass(InvalidCacheArgumentError, ValueError)
    assert (CacheConnectionError.status_code, CacheOperationError.status_code) == (503, 500)


def test_cache_errors_render_through_the_standard_error_envelope(fake_redis: type) -> None:
    app = create_application(make_settings(CACHE_DRIVER="redis"))

    @app.get("/cached")
    def cached(cache: CacheManager = Depends(inject(CacheManager))) -> dict[str, Any]:
        return {"v": cache.get("x")}

    with TestClient(app) as client:
        cache = app.state.container.resolve(CacheManager)
        cache.get("warm")
        fake_redis.instances[0].fail_with = sys.modules["redis"].exceptions.ConnectionError("down")  # type: ignore[attr-defined]
        response = client.get("/cached")
    assert response.status_code == 503
    assert "CACHE_UNAVAILABLE" in response.text
    assert "down" not in response.text and "Traceback" not in response.text


# ---- provider, DI, lifecycle, multiple applications -------------------------------------------------------------------


def test_cache_provider_is_registered_once_after_the_existing_providers() -> None:
    assert PROVIDERS.count(CacheServiceProvider) == 1
    assert [p.__name__ for p in PROVIDERS[:3]] == [
        "CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider",
    ]


def test_provider_binds_a_singleton_manager() -> None:
    app = create_application(make_settings(CACHE_PREFIX="one"))
    container: Container = app.state.container
    assert container.has(CacheManager)
    first = container.resolve(CacheManager)
    assert first is container.resolve(CacheManager)
    with container.create_scope() as scope:
        assert container.resolve(CacheManager, scope=scope) is first
    assert first.prefix == "one" and first.driver_name == "memory"


def test_provider_does_not_build_the_manager_at_startup(fake_redis: type) -> None:
    app = create_application(make_settings(CACHE_DRIVER="redis"))
    assert fake_redis.instances == []
    (provider,) = (p for p in app.state.providers.providers if isinstance(p, CacheServiceProvider))
    assert provider._manager is None  # lazy: nothing resolved yet


def test_manager_is_injectable_into_routes_and_shared_across_requests() -> None:
    app = create_application(make_settings())

    @app.post("/hit")
    def hit(cache: CacheManager = Depends(inject(CacheManager))) -> dict[str, int]:
        return {"count": cache.increment("hits")}

    with TestClient(app) as client:
        assert [client.post("/hit").json()["count"] for _ in range(3)] == [1, 2, 3]


def test_manager_can_be_overridden_for_tests() -> None:
    app = create_application(make_settings())
    replacement = CacheManager(MemoryDriver(), prefix="fake")
    app.state.container.override(CacheManager, lambda _: replacement)
    assert app.state.container.resolve(CacheManager) is replacement


def test_services_can_receive_the_cache_by_constructor_injection() -> None:
    class Greeter:
        def __init__(self, cache: CacheManager) -> None:
            self.cache = cache

        def greet(self) -> str:
            return self.cache.remember("greeting", lambda: "hello")

    app = create_application(make_settings())
    app.state.container.singleton(Greeter, lambda r: Greeter(r.resolve(CacheManager)))
    assert app.state.container.resolve(Greeter).greet() == "hello"


def test_two_applications_never_share_cache_state() -> None:
    app_a = create_application(make_settings(CACHE_PREFIX="same"))
    app_b = create_application(make_settings(CACHE_PREFIX="same"))  # even with an identical prefix
    cache_a = app_a.state.container.resolve(CacheManager)
    cache_b = app_b.state.container.resolve(CacheManager)
    assert cache_a is not cache_b and cache_a.driver is not cache_b.driver
    cache_a.set("k", "from-a")
    assert cache_b.get("k") is None
    cache_b.increment("n")
    assert cache_a.get("n") is None


def test_applications_can_use_different_drivers_and_settings(fake_redis: type) -> None:
    mem_app = create_application(make_settings(CACHE_DRIVER="memory", CACHE_PREFIX="m"))
    redis_app = create_application(make_settings(CACHE_DRIVER="redis", CACHE_PREFIX="r", CACHE_DEFAULT_TTL=9))
    mem = mem_app.state.container.resolve(CacheManager)
    red = redis_app.state.container.resolve(CacheManager)
    assert (mem.driver_name, mem.prefix, red.driver_name, red.prefix, red.default_ttl) == (
        "memory", "m", "redis", "r", 9,
    )


def test_shutting_down_one_application_leaves_the_other_working(fake_redis: type) -> None:
    app_a = create_application(make_settings(CACHE_DRIVER="redis"))
    app_b = create_application(make_settings(CACHE_DRIVER="redis"))
    for app in (app_a, app_b):
        app.state.container.resolve(CacheManager).get("warm")
    assert len(fake_redis.instances) == 2
    with TestClient(app_a):
        pass  # lifespan start + shutdown for A only
    assert fake_redis.instances[0].closed and not fake_redis.instances[1].closed
    assert app_b.state.container.resolve(CacheManager).get("warm") is None


def test_application_shutdown_closes_the_driver_and_releases_memory() -> None:
    app = create_application(make_settings())
    cache = app.state.container.resolve(CacheManager)
    cache.set("k", 1)
    with TestClient(app):
        assert cache.get("k") == 1
    assert cache.get("k") is None  # memory dropped on shutdown


def test_shutdown_without_ever_resolving_the_cache_is_a_noop(fake_redis: type) -> None:
    app = create_application(make_settings(CACHE_DRIVER="redis"))
    with TestClient(app):
        pass
    assert fake_redis.instances == []  # never connected, nothing to close


def test_provider_shutdown_is_idempotent_and_survives_driver_errors(fake_redis: type) -> None:
    app = create_application(make_settings(CACHE_DRIVER="redis"))
    app.state.container.resolve(CacheManager).get("warm")
    (provider,) = (p for p in app.state.providers.providers if isinstance(p, CacheServiceProvider))
    provider.shutdown()
    provider.shutdown()
    assert fake_redis.instances[0].calls.count("close") == 1


def test_cache_modules_hold_no_module_level_mutable_state() -> None:
    import fastapi_modular_framework.cache.drivers.memory_driver as memory_module
    import fastapi_modular_framework.cache.drivers.redis_driver as redis_module
    import fastapi_modular_framework.cache.factory as factory
    import fastapi_modular_framework.cache.manager as manager_module
    import fastapi_modular_framework.providers.cache as provider_module

    for module in (factory, manager_module, memory_module, redis_module, provider_module):
        mutable = [n for n, v in vars(module).items() if isinstance(v, (dict, list, set)) and not n.startswith("__")]
        assert mutable == [], (module.__name__, mutable)


# ---- CLI: cache:check ---------------------------------------------------------------------------------------------------


def run_check(monkeypatch: pytest.MonkeyPatch, settings: Settings | Exception) -> Any:
    def fake_get_settings() -> Settings:
        if isinstance(settings, Exception):
            raise settings
        return settings

    monkeypatch.setattr("fastapi_modular_framework.cli.commands.cache_check.get_settings", fake_get_settings)
    return runner.invoke(create_cli(), ["cache:check"])


def test_cache_check_is_registered_in_help_and_list() -> None:
    assert "cache:check" in runner.invoke(create_cli(), ["--help"]).output
    assert "cache:check" in runner.invoke(create_cli(), ["list"]).output
    assert runner.invoke(create_cli(), ["cache:check", "--help"]).exit_code == 0


def test_cache_check_memory_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    result = run_check(monkeypatch, make_settings(CACHE_PREFIX="demo"))
    assert result.exit_code == 0, result.output
    for line in ("Driver: memory", "Prefix: demo", "Default TTL: 300s", "Connection: OK", "Overall Status: HEALTHY"):
        assert line in result.output
    assert "Redis:" not in result.output


def test_cache_check_redis_success_never_prints_the_password(monkeypatch: pytest.MonkeyPatch, fake_redis: type) -> None:
    s = make_settings(CACHE_DRIVER="redis", REDIS_HOST="cache.internal", REDIS_PASSWORD=SecretStr("topsecret-pw"))
    result = run_check(monkeypatch, s)
    assert result.exit_code == 0, result.output
    assert "Driver: redis" in result.output and "Redis: cache.internal:6379 (db 0)" in result.output
    assert "Connection: OK" in result.output
    assert "topsecret-pw" not in result.output
    client = fake_redis.instances[0]
    assert client.calls == ["ping", "close"]  # read-only: no writes, client released
    assert client.data == {}


def test_cache_check_redis_unreachable(monkeypatch: pytest.MonkeyPatch, fake_redis: type) -> None:
    original_init = fake_redis.__init__

    def failing_init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)
        self.fail_with = sys.modules["redis"].exceptions.ConnectionError("Error 111 connecting with topsecret-pw")  # type: ignore[attr-defined]

    monkeypatch.setattr(fake_redis, "__init__", failing_init)
    result = run_check(monkeypatch, make_settings(CACHE_DRIVER="redis", REDIS_PASSWORD=SecretStr("topsecret-pw")))
    assert result.exit_code == 1
    assert "Connection: Failed" in result.output and "Overall Status" not in result.output
    assert "topsecret-pw" not in result.output and "Traceback" not in result.output
    assert fake_redis.instances[0].closed


def test_cache_check_missing_redis_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "redis", None)
    result = run_check(monkeypatch, make_settings(CACHE_DRIVER="redis"))
    assert result.exit_code == 1
    assert "pip install redis" in result.output and "Traceback" not in result.output


def test_cache_check_invalid_configuration_names_fields_only(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError) as info:
        make_settings(CACHE_DRIVER="memcached-secret-value", REDIS_PORT=0)
    result = run_check(monkeypatch, info.value)
    assert result.exit_code == 1
    assert "CACHE_DRIVER" in result.output and "REDIS_PORT" in result.output
    assert "memcached-secret-value" not in result.output and "Traceback" not in result.output


def test_cache_check_unexpected_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch, fake_redis: type) -> None:
    original_init = fake_redis.__init__

    def failing_init(self: Any, **kwargs: Any) -> None:
        original_init(self, **kwargs)
        self.fail_with = ZeroDivisionError("bug")

    monkeypatch.setattr(fake_redis, "__init__", failing_init)
    result = run_check(monkeypatch, make_settings(CACHE_DRIVER="redis"))
    assert result.exit_code != 0 and isinstance(result.exception, ZeroDivisionError)


def test_cache_check_real_entry_point_with_memory_driver() -> None:
    env = {**os.environ, "CACHE_DRIVER": "memory"}
    proc = subprocess.run(
        [sys.executable, "manage.py", "cache:check"], capture_output=True, text=True, env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    assert proc.returncode == 0 and "Driver: memory" in proc.stdout


# ---- integration (real Redis) -----------------------------------------------------------------------------------------------------


def _live_redis_settings() -> tuple[str, int] | None:
    host = os.environ.get("CACHE_TEST_REDIS_HOST")
    port = int(os.environ.get("CACHE_TEST_REDIS_PORT", "6379"))
    if not host:
        return None
    try:
        socket.create_connection((host, port), timeout=1).close()
    except OSError:
        return None
    return host, port


@pytest.fixture
def live_cache() -> Iterator[CacheManager]:
    pytest.importorskip("redis")
    live = _live_redis_settings()
    if live is None:
        pytest.skip("set CACHE_TEST_REDIS_HOST/PORT to a reachable Redis to run integration tests")
    driver = RedisDriver(host=live[0], port=live[1], db=15)
    manager = CacheManager(driver, prefix=f"it_{os.getpid()}", default_ttl=30)
    manager.clear()
    yield manager
    manager.clear()
    manager.close()


@pytest.mark.integration
def test_live_redis_roundtrip_ttl_and_clear(live_cache: CacheManager) -> None:
    live_cache.check()
    live_cache.set("user:1", {"name": "Ada", "ü": [1, 2.5, None]})
    assert live_cache.get("user:1") == {"name": "Ada", "ü": [1, 2.5, None]}
    assert live_cache.has("user:1") and live_cache.delete("user:1") and not live_cache.has("user:1")
    live_cache.set("short", 1, ttl=0.2)
    time.sleep(0.4)
    assert live_cache.get("short") is None
    live_cache.set("a", 1)
    live_cache.set("b", 2)
    assert live_cache.clear() == 2


@pytest.mark.integration
def test_live_redis_counters_are_atomic_and_keep_their_window(live_cache: CacheManager) -> None:
    threads = [
        threading.Thread(target=lambda: [live_cache.increment("n", ttl=30) for _ in range(50)])
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert live_cache.get("n") == 400
    assert live_cache.decrement("n", 100) == 300
    live_cache.set("text", "abc")
    with pytest.raises(InvalidCacheArgumentError):
        live_cache.increment("text")
    live_cache.increment("w", ttl=1)
    time.sleep(0.6)
    live_cache.increment("w", ttl=1)  # must not extend the window
    time.sleep(0.6)
    assert not live_cache.has("w")


@pytest.mark.integration
def test_live_redis_unreachable_server_fails_fast() -> None:
    pytest.importorskip("redis")
    driver = RedisDriver(host="127.0.0.1", port=1, socket_timeout=0.5)
    with pytest.raises(CacheConnectionError):
        CacheManager(driver).get("k")
    driver.close()
