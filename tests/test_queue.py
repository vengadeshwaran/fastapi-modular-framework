"""Tests for the background queue (jobs, manager, drivers, worker, events, CLI, migration).

Everything runs on SQLite files or in memory; no PostgreSQL or Redis server is
needed. The Redis driver's Lua scripts need a real server, so those tests are
marked ``integration`` and skipped unless CACHE_TEST_REDIS_HOST/PORT point at one
(use a throwaway server, never a shared one).
"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any

from fastapi import FastAPI
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.events import EventDispatcher, ShouldQueue
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.providers.queue import QueueServiceProvider
from fastapi_modular_framework.queue.contracts import FailedRecord, JobRecord, utcnow
from fastapi_modular_framework.queue.drivers.database import DatabaseQueueDriver
from fastapi_modular_framework.queue.events import ListenerJob, QueuedListenerAdapter
from fastapi_modular_framework.queue.exceptions import (
    DuplicateJobError,
    FailedJobNotFoundError,
    InvalidJobError,
    InvalidQueueArgumentError,
    JobPayloadError,
    UnknownJobError,
)
from fastapi_modular_framework.queue.failed import sanitize_message
from fastapi_modular_framework.queue.job import Job, JobOptions
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.registry import JobRegistry
from fastapi_modular_framework.queue.retry import RetryPolicy
from fastapi_modular_framework.queue.serializers import decode_envelope, encode_envelope
from fastapi_modular_framework.queue.worker import Worker
from tests.helpers import make_app_project, make_settings

ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()
RAN: list[Any] = []


# ---- sample jobs ----------------------------------------------------------------------------


class Greet(Job):
    def __init__(self, name: str, times: int = 1) -> None:
        self.name = name
        self.times = times

    async def handle(self) -> None:
        RAN.append(("greet", self.name, self.times))


class SyncJob(Job):
    def __init__(self, n: int) -> None:
        self.n = n

    def handle(self) -> None:
        RAN.append(("sync", self.n))


class Boom(Job):
    max_attempts = 3
    retry_after = 0

    def __init__(self, tag: str = "x") -> None:
        self.tag = tag

    def handle(self) -> None:
        raise RuntimeError("fail postgres://user:hunter2@db/x")

    def failed(self, exception: BaseException) -> None:
        RAN.append(("failed-hook", type(exception).__name__, self.attempt))


class Slow(Job):
    timeout = 1

    async def handle(self) -> None:
        await asyncio.sleep(10)


class SlowSync(Job):
    timeout = 1

    def handle(self) -> None:
        time.sleep(3)


class Service:
    instances = 0

    def __init__(self) -> None:
        Service.instances += 1


class Injected(Job):
    def __init__(self, n: int = 0) -> None:
        self.n = n

    def handle(self, service: Service) -> None:
        RAN.append(("service", type(service).__name__))


class HighPrio(Job):
    priority = 9

    def __init__(self, n: int = 0) -> None:
        self.n = n

    def handle(self) -> None:
        RAN.append(("prio", self.n))


@pytest.fixture(autouse=True)
def reset() -> Iterator[None]:
    RAN.clear()
    Service.instances = 0
    yield


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.database.base import Base
    import fastapi_modular_framework.queue.models  # noqa: F401

    eng = create_engine(f"sqlite:///{tmp_path / 'q.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng, tables=[Base.metadata.tables["queued_jobs"], Base.metadata.tables["failed_jobs"]])
    yield eng
    eng.dispose()


@pytest.fixture
def manager(engine) -> Iterator[QueueManager]:  # type: ignore[no-untyped-def]
    mgr = QueueManager(
        DatabaseQueueDriver(sessionmaker(engine, expire_on_commit=False)),
        JobRegistry(),
        default_queue="default",
        retry=RetryPolicy(3, 0),
        default_timeout=30,
    )
    mgr.register(Greet, SyncJob, Boom, Slow, SlowSync, Injected, HighPrio)
    yield mgr


def worker_for(manager: QueueManager, container: Container | None = None, **kw: Any) -> Worker:
    kw.setdefault("sleep", 0.05)
    return Worker(manager, container or Container(), **kw)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---- jobs & serialization -------------------------------------------------------------------


def test_job_payload_roundtrip() -> None:
    job = Greet("ann", 2)
    assert job.to_payload() == {"name": "ann", "times": 2}
    rebuilt = Greet.from_payload({"name": "bob", "times": 3})
    assert (rebuilt.name, rebuilt.times) == ("bob", 3)


def test_job_id_and_attempt_not_in_payload() -> None:
    job = Greet("a")
    job._job_id = "abc"
    assert "job_id" not in job.to_payload() and "_job_id" not in job.to_payload()


@pytest.mark.parametrize("value", [object(), {1, 2}, lambda: 1, b"bytes", {"a": object()}])
def test_unsupported_payload_types_rejected(value: Any, manager: QueueManager) -> None:
    with pytest.raises(JobPayloadError):
        manager.dispatch_sync(Greet(value))  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["password", "api_key", "token", "secret", "authorization"])
def test_secret_looking_payload_keys_rejected(key: str, manager: QueueManager) -> None:
    class Leaky(Job):
        def __init__(self, data: dict[str, str]) -> None:
            self.data = data

        def handle(self) -> None: ...

    manager.register(Leaky)
    with pytest.raises(JobPayloadError):
        manager.dispatch_sync(Leaky({key: "x"}))


def test_envelope_decode_rejects_garbage() -> None:
    for raw in ["not json", "[]", '{"v": 2}', '{"v":1,"name":1,"data":{}}', "x" * 10]:
        with pytest.raises(JobPayloadError):
            decode_envelope(raw)


def test_envelope_size_limit() -> None:
    with pytest.raises(JobPayloadError):
        encode_envelope("n", {"blob": "x" * 300_000}, 0, 10)


def test_constructor_param_not_stored_is_rejected(manager: QueueManager) -> None:
    class Bad(Job):
        def __init__(self, a: int) -> None:
            pass  # forgot self.a = a

        def handle(self) -> None: ...

    manager.register(Bad)
    with pytest.raises((JobPayloadError, InvalidJobError)):
        manager.dispatch_sync(Bad(1))


def test_job_options_validation() -> None:
    reg = JobRegistry()

    class BadPrio(Job):
        priority = 99

        def handle(self) -> None: ...

    class BadQueue(Job):
        queue = "no spaces!"

        def handle(self) -> None: ...

    class BadTries(Job):
        max_attempts = 0

        def handle(self) -> None: ...

    for cls in (BadPrio, BadQueue, BadTries):
        with pytest.raises(InvalidJobError):
            reg.register(cls)


# ---- registry & manager ---------------------------------------------------------------------


def test_registry_duplicate_and_unknown() -> None:
    reg = JobRegistry()
    reg.register(Greet)
    with pytest.raises(DuplicateJobError):
        reg.register(Greet)
    assert reg.names() == (reg.name_for(Greet),)

    class Other(Job):
        job_name = Greet.resolved_name()

        def handle(self) -> None: ...

    with pytest.raises(DuplicateJobError):
        reg.register(Other)
    with pytest.raises(UnknownJobError):
        reg.get("nope")


def test_dispatch_unregistered_job_rejected(manager: QueueManager) -> None:
    class Stranger(Job):
        def handle(self) -> None: ...

    with pytest.raises(UnknownJobError):
        manager.dispatch_sync(Stranger())


def test_dispatch_and_stats_and_pending(manager: QueueManager) -> None:
    job_id = manager.dispatch_sync(Greet("a"))
    stats = manager.stats()
    assert (stats.ready, stats.delayed, stats.reserved, stats.total) == (1, 0, 0, 1)
    assert manager.size() == 1
    pending = manager.pending()
    assert pending[0].id == job_id and not hasattr(pending[0], "payload")


def test_async_dispatch_and_batch(manager: QueueManager) -> None:
    async def go() -> list[str]:
        one = await manager.dispatch(Greet("a"))
        many = await manager.dispatch_many([Greet("b"), Greet("c")], queue="emails")
        assert await manager.asize() == 1 and await manager.asize("emails") == 2
        return [one, *many]

    assert len(set(run(go()))) == 3


def test_batch_validates_everything_first(manager: QueueManager) -> None:
    with pytest.raises(JobPayloadError):
        manager.dispatch_many_sync([Greet("ok"), Greet(object())])  # type: ignore[arg-type]
    assert manager.size() == 0


@pytest.mark.parametrize("delay", [-1, True, "5", 10**9])
def test_invalid_delay_rejected(delay: Any, manager: QueueManager) -> None:
    with pytest.raises(InvalidQueueArgumentError):
        manager.dispatch_sync(Greet("a"), delay=delay)


def test_invalid_queue_and_priority_rejected(manager: QueueManager) -> None:
    with pytest.raises(InvalidQueueArgumentError):
        manager.dispatch_sync(Greet("a"), queue="bad name")
    with pytest.raises(InvalidQueueArgumentError):
        manager.dispatch_sync(Greet("a"), priority=10)


def test_delayed_job_not_available_until_due(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("later"), delay=3600)
    assert manager.stats().delayed == 1
    assert manager.driver.reserve(["default"], worker_id="w") is None


def test_cancel(manager: QueueManager) -> None:
    job_id = manager.dispatch_sync(Greet("a"))
    assert manager.cancel(job_id) is True
    assert manager.cancel(job_id) is False
    assert manager.size() == 0


def test_cannot_cancel_reserved_job(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("a"))
    rec = manager.driver.reserve(["default"], worker_id="w")
    assert rec is not None and manager.cancel(rec.id) is False


# ---- database driver ------------------------------------------------------------------------


def test_reserve_orders_by_priority_then_time(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("low"))
    manager.dispatch_sync(HighPrio(1))
    first = manager.driver.reserve(["default"], worker_id="w")
    assert first is not None and first.priority == 9


def test_reserve_increments_attempts_and_complete_deletes(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("a"))
    rec = manager.driver.reserve(["default"], worker_id="w")
    assert rec is not None and rec.attempts == 1
    assert manager.stats().reserved == 1
    manager.driver.complete(rec.id)
    assert manager.stats().total == 0


def test_release_makes_job_available_again(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("a"))
    rec = manager.driver.reserve(["default"], worker_id="w")
    manager.driver.release(rec.id, available_at=utcnow())  # type: ignore[union-attr]
    again = manager.driver.reserve(["default"], worker_id="w2")
    assert again is not None and again.attempts == 2


def test_stale_reservation_is_recovered(engine, manager: QueueManager) -> None:  # type: ignore[no-untyped-def]
    manager.dispatch_sync(Greet("a"))
    manager.driver.reserve(["default"], worker_id="crashed")
    assert manager.driver.reserve(["default"], worker_id="w2") is None  # lease still valid
    future = DatabaseQueueDriver(sessionmaker(engine, expire_on_commit=False), clock=lambda: utcnow() + timedelta(hours=1))
    rec = future.reserve(["default"], worker_id="w2")
    assert rec is not None and rec.attempts == 2


def test_two_workers_never_get_the_same_job(engine, manager: QueueManager) -> None:  # type: ignore[no-untyped-def]
    for i in range(20):
        manager.dispatch_sync(SyncJob(i))
    got: list[str] = []
    lock = threading.Lock()

    def work(name: str) -> None:
        driver = DatabaseQueueDriver(sessionmaker(engine, expire_on_commit=False))
        while True:
            try:
                rec = driver.reserve(["default"], worker_id=name)
            except Exception:  # SQLite may report a busy database; retry
                time.sleep(0.01)
                continue
            if rec is None:
                return
            with lock:
                got.append(rec.id)

    threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(got) == 20 and len(set(got)) == 20


def test_failed_job_lifecycle(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("a"))
    rec = manager.driver.reserve(["default"], worker_id="w")
    manager.driver.fail(rec.id, FailedRecord(id=rec.id, queue=rec.queue, name=rec.name, payload=rec.payload, attempts=1, exception_class="X", error_message="m"))  # type: ignore[union-attr]
    assert manager.stats().total == 0 and manager.failed.count() == 1
    manager.failed.retry(rec.id)  # type: ignore[union-attr]
    assert manager.failed.count() == 0 and manager.size() == 1
    again = manager.driver.reserve(["default"], worker_id="w")
    assert again is not None and again.attempts == 1  # attempts were reset
    with pytest.raises(FailedJobNotFoundError):
        manager.failed.retry("missing")


def test_driver_rolls_back_on_error(engine, manager: QueueManager) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.queue.exceptions import QueueDriverError

    rec = JobRecord(id="dup", queue="default", name="n", payload="{}", priority=0, timeout=5, available_at=utcnow(), created_at=utcnow())
    manager.driver.push(rec)
    with pytest.raises(QueueDriverError):
        manager.driver.push_many([JobRecord(id="new", queue="default", name="n", payload="{}", priority=0, timeout=5, available_at=utcnow(), created_at=utcnow()), rec])
    assert manager.size() == 1  # the batch was rolled back as a whole


# ---- retry policy ---------------------------------------------------------------------------


def test_retry_policy_backoff() -> None:
    policy = RetryPolicy(3, 10)
    assert policy.max_attempts(JobOptions()) == 3
    assert policy.max_attempts(JobOptions(max_attempts=5)) == 5
    assert policy.delay(JobOptions(), 1) == 10
    assert [policy.delay(JobOptions(backoff="exponential"), n) for n in (1, 2, 3)] == [10, 20, 40]
    assert policy.delay(JobOptions(backoff=(1, 5, 30)), 2) == 5
    assert policy.delay(JobOptions(backoff=(1, 5, 30)), 9) == 30
    assert policy.delay(JobOptions(backoff="exponential"), 60) <= 3600
    assert policy.should_retry(JobOptions(), 2) and not policy.should_retry(JobOptions(), 3)


def test_sanitize_message() -> None:
    out = sanitize_message("boom postgres://u:hunter2@h/db password=abc token: xyz Bearer abc.def\nsecond line")
    assert "hunter2" not in out and "abc.def" not in out and "second" not in out
    assert len(sanitize_message("x" * 1000)) <= 300


# ---- worker ---------------------------------------------------------------------------------


def test_worker_runs_async_and_sync_jobs(manager: QueueManager) -> None:
    manager.dispatch_sync(Greet("a", 2))
    manager.dispatch_sync(SyncJob(7))
    stats = run(worker_for(manager, max_jobs=2).run())
    assert stats.succeeded == 2 and manager.stats().total == 0
    assert ("greet", "a", 2) in RAN and ("sync", 7) in RAN


def test_worker_once_and_max_jobs(manager: QueueManager) -> None:
    for i in range(5):
        manager.dispatch_sync(SyncJob(i))
    assert run(worker_for(manager, once=True).run()).processed == 1
    assert run(worker_for(manager, max_jobs=2).run()).processed == 2
    assert manager.size() == 2


def test_worker_once_with_empty_queue_exits(manager: QueueManager) -> None:
    assert run(worker_for(manager, once=True).run()).processed == 0


def test_worker_max_time_stops_idle_worker(manager: QueueManager) -> None:
    t = time.monotonic()
    stats = run(worker_for(manager, max_time=1, sleep=0.1).run())
    assert 0.9 <= time.monotonic() - t < 4 and "max-time" in stats.stop_reason


def test_worker_graceful_stop_request(manager: QueueManager) -> None:
    worker = worker_for(manager, sleep=30)

    async def go() -> None:
        task = asyncio.create_task(worker.run())
        await asyncio.sleep(0.2)
        worker.request_stop("test")
        await asyncio.wait_for(task, 3)  # wakes from its 30s sleep

    run(go())
    assert worker.stats.stop_reason == "test"


def test_worker_does_not_busy_loop(manager: QueueManager) -> None:
    calls = 0
    original = manager.driver.reserve

    def counting(*a: Any, **k: Any) -> Any:
        nonlocal calls
        calls += 1
        return original(*a, **k)

    manager.driver.reserve = counting  # type: ignore[method-assign]
    run(worker_for(manager, max_time=1, sleep=0.25).run())
    assert calls <= 8


def test_failing_job_is_retried_then_failed_with_hook(manager: QueueManager) -> None:
    manager.dispatch_sync(Boom())
    stats = run(worker_for(manager, max_jobs=3).run())
    assert (stats.retried, stats.failed) == (2, 1)
    [failed] = manager.failed.all()
    assert failed.attempts == 3 and failed.exception_class == "RuntimeError"
    assert "hunter2" not in failed.error_message
    assert RAN == [("failed-hook", "RuntimeError", 3)]


def test_retry_delay_postpones_job(manager: QueueManager) -> None:
    class Later(Job):
        retry_after = 3600

        def handle(self) -> None:
            raise ValueError("x")

    manager.register(Later)
    manager.dispatch_sync(Later())
    run(worker_for(manager, once=True).run())
    assert manager.stats().delayed == 1 and manager.failed.count() == 0


def test_tries_option_limits_attempts(manager: QueueManager) -> None:
    class Plain(Job):
        retry_after = 0

        def handle(self) -> None:
            raise ValueError("x")

    manager.register(Plain)
    manager.dispatch_sync(Plain())
    stats = run(worker_for(manager, tries=1, max_jobs=1).run())
    assert stats.failed == 1 and manager.failed.count() == 1


def test_async_timeout_fails_attempt(manager: QueueManager) -> None:
    manager.dispatch_sync(Slow())
    t = time.monotonic()
    stats = run(worker_for(manager, tries=1, once=True).run())
    assert time.monotonic() - t < 5 and stats.failed == 1
    assert manager.failed.all()[0].exception_class == "JobTimeoutError"


def test_sync_timeout_fails_attempt_and_stops_worker(manager: QueueManager) -> None:
    manager.dispatch_sync(SlowSync())
    manager.dispatch_sync(SyncJob(1))
    worker = worker_for(manager, tries=1)
    stats = run(worker.run())
    assert stats.failed == 1 and worker.stopping
    assert manager.size() == 1  # the second job was left for a healthy worker


def test_unknown_job_name_is_failed_not_executed(engine, manager: QueueManager) -> None:  # type: ignore[no-untyped-def]
    manager.driver.push(JobRecord(id="x1", queue="default", name="os.system", payload=json.dumps({"v": 1, "name": "os.system", "data": {}}), priority=0, timeout=5, available_at=utcnow(), created_at=utcnow()))
    stats = run(worker_for(manager, once=True).run())
    assert stats.failed == 1
    assert manager.failed.get("x1").exception_class == "UnknownJobError"


def test_corrupt_payload_is_failed(manager: QueueManager) -> None:
    manager.driver.push(JobRecord(id="x2", queue="default", name=Greet.resolved_name(), payload="{not json", priority=0, timeout=5, available_at=utcnow(), created_at=utcnow()))
    assert run(worker_for(manager, once=True).run()).failed == 1


def test_crash_loop_guard_fails_without_running(manager: QueueManager) -> None:
    """A job whose worker keeps dying is failed once its attempts are used up."""
    manager.dispatch_sync(Greet("never"))
    for i in range(3):  # three "crashes": reserved, never finished
        later = DatabaseQueueDriver(manager.driver._factory, clock=lambda i=i: utcnow() + timedelta(hours=i + 1))  # type: ignore[attr-defined]
        assert later.reserve(["default"], worker_id=f"dead{i}") is not None
    later = QueueManager(
        DatabaseQueueDriver(manager.driver._factory, clock=lambda: utcnow() + timedelta(hours=9)),  # type: ignore[attr-defined]
        manager.registry, default_queue="default", retry=manager.retry, default_timeout=30,
    )
    stats = run(Worker(later, Container(), sleep=0.05, once=True).run())
    assert RAN == [] and stats.failed == 1
    assert manager.failed.all()[0].exception_class == "MaxAttemptsExceededError"


def test_priority_queue_selection(manager: QueueManager) -> None:
    manager.dispatch_sync(SyncJob(1), queue="emails")
    manager.dispatch_sync(SyncJob(2))
    run(worker_for(manager, queues=["emails"], max_time=1).run())
    assert RAN == [("sync", 1)] and manager.size() == 1


def test_handler_receives_injected_dependencies_in_fresh_scope(manager: QueueManager) -> None:
    container = Container()
    container.scoped(Service, lambda r: Service())
    manager.dispatch_many_sync([Injected(1), Injected(2)])
    run(worker_for(manager, container, max_jobs=2).run())
    assert Service.instances == 2  # one instance per job scope
    assert RAN.count(("service", "Service")) == 2


def test_unresolvable_dependency_fails_job(manager: QueueManager) -> None:
    manager.dispatch_sync(Injected(1))
    stats = run(worker_for(manager, tries=1, once=True).run())  # Service not registered
    assert stats.failed == 1 and "service" in manager.failed.all()[0].error_message


# ---- events integration ---------------------------------------------------------------------


@dataclass
class Registered:
    user_id: int
    email: str = "a@b.c"


class QueuedListener:
    queue = True

    def handle(self, event: Registered) -> None:
        RAN.append(("queued-listener", event.user_id))


class MarkerListener(ShouldQueue):
    queue = "emails"

    def handle(self, event: Registered) -> None:
        RAN.append(("marker", event.user_id))


class PlainListener:
    def handle(self, event: Registered) -> None:
        RAN.append(("plain", event.user_id))


def dispatcher_with(manager: QueueManager, policy: str = "continue") -> EventDispatcher:
    d = EventDispatcher(Container(), failure_policy=policy)  # type: ignore[arg-type]
    d.use_queue(QueuedListenerAdapter(manager, d))  # registers ListenerJob itself
    return d


def test_queued_listener_is_stored_not_run(manager: QueueManager) -> None:
    d = dispatcher_with(manager)
    d.listen(Registered, QueuedListener)
    d.listen(Registered, MarkerListener)
    d.listen(Registered, PlainListener)
    run(d.dispatch(Registered(5)))
    assert RAN == [("plain", 5)]
    assert manager.size("default") == 1 and manager.size("emails") == 1


def test_queued_listener_runs_in_worker(manager: QueueManager) -> None:
    d = dispatcher_with(manager)
    d.listen(Registered, QueuedListener)
    run(d.dispatch(Registered(9)))
    # the worker's own dispatcher must have the same registrations
    d2 = dispatcher_with(manager)
    d2.listen(Registered, QueuedListener)
    container = Container()
    container.instance(EventDispatcher, d2)
    stats = run(worker_for(manager, container, once=True).run())
    assert stats.succeeded == 1 and RAN == [("queued-listener", 9)]


def test_queued_listener_not_trusted_without_registration(manager: QueueManager) -> None:
    d = dispatcher_with(manager)
    d.listen(Registered, QueuedListener)
    run(d.dispatch(Registered(1)))
    empty = EventDispatcher(Container())
    container = Container()
    container.instance(EventDispatcher, empty)
    stats = run(worker_for(manager, container, tries=1, once=True).run())
    assert stats.failed == 1 and RAN == []


def test_event_that_cannot_be_serialized_follows_failure_policy(manager: QueueManager) -> None:
    @dataclass
    class Bad:
        thing: object

    class L:
        queue = True

        def handle(self, event: Bad) -> None: ...

    d = dispatcher_with(manager)
    d.listen(Bad, L)
    d.listen(Bad, PlainListener2)
    run(d.dispatch(Bad(object())))  # continue: logged, the next listener still runs
    assert RAN == [("plain2",)] and manager.size() == 0
    strict = dispatcher_with(manager, "fail_fast")
    strict.listen(Bad, L)
    with pytest.raises(Exception):
        run(strict.dispatch(Bad(object())))


class PlainListener2:
    def handle(self, event: Any) -> None:
        RAN.append(("plain2",))


def test_queue_not_configured_runs_listener_inline() -> None:
    d = EventDispatcher(Container())
    d.listen(Registered, QueuedListener)
    run(d.dispatch(Registered(3)))
    assert RAN == [("queued-listener", 3)]


# ---- application / provider -----------------------------------------------------------------


def app_settings(tmp_path: Path, **kw: Any):  # type: ignore[no-untyped-def]
    return make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'app.db'}", **kw)


def test_disabled_by_default_no_manager_and_nothing_imported(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "from tests.helpers import make_settings\n"
        "from fastapi_modular_framework.core.application import create_application\n"
        "app = create_application(make_settings())\n"
        "from fastapi_modular_framework.queue.manager import QueueManager\n"
        "print(app.state.container.has(QueueManager))\n"
        "print(any(m.startswith('fastapi_modular_framework.queue.drivers') for m in sys.modules), 'redis' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["False", "False", "False"], out.stderr


def test_enabled_registers_manager_and_jobs(tmp_path: Path) -> None:
    class Provider(QueueServiceProvider):
        JOBS = (Greet,)

    from fastapi_modular_framework.providers import PROVIDERS

    classes = tuple(Provider if p is QueueServiceProvider else p for p in PROVIDERS)
    app = create_application(app_settings(tmp_path, QUEUE_ENABLED=True), provider_classes=classes)
    mgr = app.state.container.resolve(QueueManager)
    assert Greet.resolved_name() in mgr.registry.names()
    assert app.state.container.resolve(QueueManager) is mgr
    other = create_application(app_settings(tmp_path, QUEUE_ENABLED=True), provider_classes=classes)
    assert other.state.container.resolve(QueueManager) is not mgr  # no global state
    app.state.providers.shutdown_all()
    app.state.container.close()
    other.state.providers.shutdown_all()
    other.state.container.close()


def test_enabled_wires_events_to_queue(tmp_path: Path) -> None:
    app = create_application(app_settings(tmp_path, QUEUE_ENABLED=True, EVENTS_ENABLED=True))
    dispatcher = app.state.container.resolve(EventDispatcher)
    assert dispatcher._queue is not None  # type: ignore[attr-defined]
    app.state.providers.shutdown_all()
    app.state.container.close()


def test_provider_is_inert_when_disabled() -> None:
    app = create_application(make_settings())
    assert not app.state.container.has(QueueManager)


@pytest.mark.parametrize(
    "overrides",
    [
        {"QUEUE_DRIVER": "sqs"},
        {"QUEUE_DEFAULT": "bad name"},
        {"QUEUE_MAX_ATTEMPTS": 0},
        {"QUEUE_JOB_TIMEOUT": 0},
        {"QUEUE_WORKER_SLEEP": 0},
        {"QUEUE_RETRY_AFTER": -1},
    ],
)
def test_invalid_queue_settings_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_settings(**overrides)


def test_queue_setting_defaults() -> None:
    s = make_settings()
    assert (s.QUEUE_ENABLED, s.QUEUE_DRIVER, s.QUEUE_DEFAULT) == (False, "database", "default")
    assert (s.QUEUE_RETRY_AFTER, s.QUEUE_MAX_ATTEMPTS, s.QUEUE_WORKER_SLEEP, s.QUEUE_JOB_TIMEOUT) == (90, 3, 3, 60)


# ---- redis driver (no server needed) ---------------------------------------------------------


def test_redis_driver_missing_dependency_message(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.queue.drivers.redis import RedisQueueDriver
    from fastapi_modular_framework.queue.exceptions import QueueDriverUnavailableError

    monkeypatch.setitem(sys.modules, "redis", None)  # simulate "not installed"
    driver = RedisQueueDriver(prefix="t_queue")
    with pytest.raises(QueueDriverUnavailableError) as exc:
        driver.ping()
    assert "redis" in str(exc.value).lower()


def test_redis_connection_failure_is_mapped() -> None:
    pytest.importorskip("redis")
    from fastapi_modular_framework.queue.drivers.redis import RedisQueueDriver
    from fastapi_modular_framework.queue.exceptions import QueueConnectionError

    driver = RedisQueueDriver(prefix="t_queue", host="127.0.0.1", port=1, socket_timeout=0.5)
    with pytest.raises(QueueConnectionError):
        driver.ping()


def test_create_driver_unknown_and_lazy() -> None:
    from fastapi_modular_framework.queue.drivers import create_driver
    from fastapi_modular_framework.queue.exceptions import QueueConfigurationError

    s = make_settings()
    object.__setattr__(s, "QUEUE_DRIVER", "bogus")
    with pytest.raises(QueueConfigurationError):
        create_driver(s, None)


REDIS_HOST = os.environ.get("CACHE_TEST_REDIS_HOST")
REDIS_PORT = int(os.environ.get("CACHE_TEST_REDIS_PORT", "6379"))
needs_redis = pytest.mark.skipif(REDIS_HOST is None, reason="set CACHE_TEST_REDIS_HOST/PORT to a throwaway Redis")


@pytest.fixture
def redis_manager() -> Iterator[QueueManager]:
    pytest.importorskip("redis")
    from fastapi_modular_framework.queue.drivers.redis import RedisQueueDriver

    prefix = f"qtest{os.getpid()}_{time.time_ns()}"
    driver = RedisQueueDriver(prefix=prefix, host=REDIS_HOST or "localhost", port=REDIS_PORT)
    mgr = QueueManager(driver, JobRegistry(), default_queue="default", retry=RetryPolicy(3, 0), default_timeout=30)
    mgr.register(Greet, SyncJob, Boom, HighPrio)
    yield mgr
    client = driver._get_client()  # type: ignore[attr-defined]
    for key in client.scan_iter(f"{prefix}:*"):
        client.delete(key)
    driver.close()


@pytest.mark.integration
@needs_redis
def test_redis_dispatch_run_fail_retry(redis_manager: QueueManager) -> None:
    redis_manager.dispatch_sync(Greet("r"))
    redis_manager.dispatch_sync(Boom())
    redis_manager.dispatch_sync(SyncJob(1), delay=3600)
    assert redis_manager.stats().delayed == 1
    stats = run(worker_for(redis_manager, max_jobs=4).run())
    assert stats.succeeded == 1 and stats.failed == 1 and stats.retried == 2
    [failed] = redis_manager.failed.all()
    redis_manager.failed.retry(failed.id)
    assert redis_manager.stats().ready == 1 and redis_manager.failed.count() == 0


@pytest.mark.integration
@needs_redis
def test_redis_priority_cancel_and_no_double_reserve(redis_manager: QueueManager) -> None:
    redis_manager.dispatch_sync(Greet("low"))
    redis_manager.dispatch_sync(HighPrio(1))
    cancel_id = redis_manager.dispatch_sync(Greet("gone"))
    assert redis_manager.cancel(cancel_id) and not redis_manager.cancel(cancel_id)
    first = redis_manager.driver.reserve(["default"], worker_id="a")
    second = redis_manager.driver.reserve(["default"], worker_id="b")
    third = redis_manager.driver.reserve(["default"], worker_id="c")
    assert first.priority == 9 and second is not None and first.id != second.id and third is None  # type: ignore[union-attr]


@pytest.mark.integration
@needs_redis
def test_redis_visibility_timeout_recovers_crashed_job(redis_manager: QueueManager) -> None:
    redis_manager.dispatch_sync(Greet("a"))
    redis_manager.driver.reserve(["default"], worker_id="dead")
    later_driver = type(redis_manager.driver)(
        prefix=redis_manager.driver._prefix, host=REDIS_HOST or "localhost", port=REDIS_PORT,  # type: ignore[attr-defined]
        clock=lambda: utcnow() + timedelta(hours=1),
    )
    rec = later_driver.reserve(["default"], worker_id="alive")
    assert rec is not None and rec.attempts == 2


# ---- CLI ------------------------------------------------------------------------------------


@pytest.fixture
def cli_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    make_app_project(project, "jobs")
    (project / ".env").write_text(f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{project / 'q.db'}\nQUEUE_ENABLED=true\n")
    return project


def manage(project: Path, *args: str, input: str | None = None, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_"))}
    return subprocess.run(
        [sys.executable, "manage.py", *args], cwd=project, capture_output=True, text=True, input=input, env=env, timeout=timeout
    )


def test_cli_lists_queue_commands() -> None:
    out = runner.invoke(create_cli(), ["--help"]).output
    for name in ("make:job", "queue:work", "queue:failed", "queue:retry", "queue:forget", "queue:flush", "queue:check"):
        assert name in out


def test_queue_commands_refuse_when_disabled() -> None:
    result = runner.invoke(create_cli(), ["queue:work", "--once"], env={"QUEUE_ENABLED": "false"})
    assert result.exit_code != 0
    assert "disabled" in result.output.lower()


def test_queue_work_rejects_bad_options() -> None:
    cli = create_cli()
    for args in (["--sleep", "0"], ["--tries", "0"], ["--max-jobs", "0"], ["--queue", "bad name"]):
        assert runner.invoke(cli, ["queue:work", *args]).exit_code != 0


def test_make_job_generates_compilable_file_and_protects(cli_project: Path) -> None:
    first = manage(cli_project, "make:job", "SendWelcome")
    assert first.returncode == 0, first.stdout + first.stderr
    target = cli_project / "app/jobs/send_welcome.py"
    assert target.exists() and (cli_project / "app/jobs/__init__.py").exists()
    compile(target.read_text(), str(target), "exec")
    assert "class SendWelcomeJob(Job)" in target.read_text()
    before = target.read_text()
    target.write_text(before + "# edited\n")
    again = manage(cli_project, "make:job", "SendWelcome")
    assert again.returncode != 0 and "# edited" in target.read_text()
    assert manage(cli_project, "make:job", "SendWelcome", "--force").returncode == 0
    assert "# edited" not in target.read_text()


@pytest.mark.parametrize("name", ["../evil", "..\\evil", "/abs/path", "a/b", "class", "9lives"])
def test_make_job_rejects_bad_names(cli_project: Path, name: str) -> None:
    result = manage(cli_project, "make:job", name)
    assert result.returncode != 0
    assert not (cli_project.parent / "evil.py").exists()


def test_end_to_end_worker_and_failed_job_commands(cli_project: Path) -> None:
    assert manage(cli_project, "make:job", "Demo").returncode == 0
    job = cli_project / "app/jobs/demo.py"
    job.write_text(
        "from fastapi_modular_framework.queue.job import Job\n\n"
        "class DemoJob(Job):\n    max_attempts = 1\n\n"
        "    def __init__(self, n: int) -> None:\n        self.n = n\n\n"
        "    def handle(self) -> None:\n        if self.n == 0:\n            raise RuntimeError('bad postgres://u:pw123@h/d')\n"
        "        open('done.txt', 'a').write(str(self.n))\n"
    )
    prov = cli_project / "fastapi_modular_framework/providers/queue.py"
    text = prov.read_text().replace("JOBS: ClassVar[tuple[type, ...]] = ()", "JOBS: ClassVar[tuple[type, ...]] = (DemoJob,)")
    prov.write_text("from app.jobs.demo import DemoJob\n" + text if text.startswith("from __future__") is False else text)
    assert manage(cli_project, "migrate").returncode == 0
    check = manage(cli_project, "queue:check")
    assert check.returncode == 0 and "HEALTHY" in check.stdout

    (cli_project / "dispatch.py").write_text(
        "from fastapi_modular_framework.core.config import get_settings\nfrom fastapi_modular_framework.cli.services.queue import open_runtime\n"
        "from app.jobs.demo import DemoJob\n"
        "with open_runtime(get_settings()) as rt:\n    rt.manager.dispatch_sync(DemoJob(7))\n    rt.manager.dispatch_sync(DemoJob(0), delay=0)\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_"))}
    assert subprocess.run([sys.executable, "dispatch.py"], cwd=cli_project, env=env, capture_output=True, timeout=60).returncode == 0

    work = manage(cli_project, "queue:work", "--max-jobs", "2", "--sleep", "0.1")
    assert work.returncode == 0, work.stdout + work.stderr
    assert (cli_project / "done.txt").read_text() == "7"
    assert "pw123" not in work.stdout + work.stderr

    listing = manage(cli_project, "queue:failed")
    assert "DemoJob" in listing.stdout and "pw123" not in listing.stdout and "payload" not in listing.stdout.lower()
    job_id = next(w for w in listing.stdout.split() if len(w) == 32)

    # destructive commands need confirmation
    assert manage(cli_project, "queue:forget", job_id, input="n\n").returncode != 0
    assert manage(cli_project, "queue:flush", input="n\n").returncode != 0
    assert job_id in manage(cli_project, "queue:failed").stdout
    assert manage(cli_project, "queue:retry", "nonexistent").returncode != 0
    assert manage(cli_project, "queue:retry", job_id).returncode == 0
    assert "No failed jobs" in manage(cli_project, "queue:failed").stdout
    manage(cli_project, "queue:work", "--once", "--sleep", "0.1")
    assert manage(cli_project, "queue:flush", "--yes").returncode == 0
    assert "No failed jobs" in manage(cli_project, "queue:failed").stdout


def test_worker_exits_cleanly_on_sigterm(cli_project: Path) -> None:
    assert manage(cli_project, "migrate").returncode == 0
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_"))}
    proc = subprocess.Popen(
        [sys.executable, "manage.py", "queue:work", "--sleep", "0.2"], cwd=cli_project, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        time.sleep(4)
        proc.terminate()
        out, _ = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0 and "SIGTERM" in out and "Traceback" not in out


# ---- migration ------------------------------------------------------------------------------


def test_queue_migration_applies_and_downgrades(cli_project: Path) -> None:
    from sqlalchemy import inspect

    assert manage(cli_project, "migrate").returncode == 0
    eng = create_engine(f"sqlite:///{cli_project / 'q.db'}")
    assert {"queued_jobs", "failed_jobs"} <= set(inspect(eng).get_table_names())
    assert "0005_create_queue_tables" in manage(cli_project, "migrate:status").stdout
    # 0006 (scheduler, Phase 4) and 0007 (notifications, Phase 5) sit on top of 0005: roll back three steps
    assert manage(cli_project, "rollback", "--yes").returncode == 0
    assert manage(cli_project, "rollback", "--yes").returncode == 0
    assert {"queued_jobs", "failed_jobs"} <= set(inspect(eng).get_table_names())
    assert manage(cli_project, "rollback", "--yes").returncode == 0
    assert not {"queued_jobs", "failed_jobs"} & set(inspect(eng).get_table_names())
    eng.dispose()


def test_make_migration_writes_to_main_versions_dir(cli_project: Path) -> None:
    assert manage(cli_project, "migrate").returncode == 0
    result = manage(cli_project, "make:migration", "add things")
    assert result.returncode == 0, result.stdout + result.stderr
    assert list((cli_project / "alembic/versions").glob("*add_things.py"))
    assert not list((cli_project / "fastapi_modular_framework/queue/migrations").glob("*add_things.py"))
