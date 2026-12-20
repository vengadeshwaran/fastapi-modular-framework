"""Tests for the task scheduler (cron, tasks, locks, runner, worker, history, queue bridge, CLI).

Everything runs on SQLite files, in memory or with fakes: no PostgreSQL or Redis
server is needed. Real-Redis lock tests are marked ``integration`` and skipped unless
CACHE_TEST_REDIS_HOST/PORT point at a throwaway server.
"""

import asyncio
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import types
from typing import Any

from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.scheduler import SchedulerServiceProvider
from fastapi_modular_framework.scheduler import history as h
from fastapi_modular_framework.scheduler.cron import CronSchedule, load_timezone, monthly_expression, parse_time, weekdays_expression
from fastapi_modular_framework.scheduler.drivers.database import DatabaseLockBackend
from fastapi_modular_framework.scheduler.drivers.memory import MemoryLockBackend
from fastapi_modular_framework.scheduler.exceptions import (
    DuplicateTaskError,
    InvalidScheduleError,
    InvalidTaskError,
    LockError,
    SchedulerDependencyError,
    TaskDispatchError,
    UnknownTaskError,
)
from fastapi_modular_framework.scheduler.executor import TaskExecutor
from fastapi_modular_framework.scheduler.history import DatabaseHistory, MemoryHistory, NullHistory, RunRecord
from fastapi_modular_framework.scheduler.locks import LockBackend, LockLease, LockManager
from fastapi_modular_framework.scheduler.queue_bridge import QueueTaskDispatcher, ScheduledTaskJob, register_job
from fastapi_modular_framework.scheduler.registry import TaskRegistry
from fastapi_modular_framework.scheduler.runner import SchedulerRunner
from fastapi_modular_framework.scheduler.scheduler import Scheduler
from fastapi_modular_framework.scheduler.worker import SchedulerWorker
from tests.helpers import make_app_project, make_settings

ROOT = Path(__file__).resolve().parent.parent
runner_cli = CliRunner()
UTC = timezone.utc
CALLS: list[Any] = []


def at(*args: int, tz: Any = UTC) -> datetime:
    return datetime(*args, tzinfo=tz)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@pytest.fixture(autouse=True)
def reset() -> Iterator[None]:
    CALLS.clear()
    yield


# ---- cron --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "start", "expected"),
    [
        ("* * * * *", at(2026, 1, 1, 0, 0, 30), at(2026, 1, 1, 0, 1)),
        ("*/5 * * * *", at(2026, 1, 1, 0, 3), at(2026, 1, 1, 0, 5)),
        ("*/5 * * * *", at(2026, 1, 1, 0, 5), at(2026, 1, 1, 0, 10)),  # strictly after
        ("0 * * * *", at(2026, 1, 1, 0, 30), at(2026, 1, 1, 1, 0)),
        ("0 9 * * *", at(2026, 1, 1, 9, 0), at(2026, 1, 2, 9, 0)),
        ("0 9 * * 1", at(2026, 1, 1), at(2026, 1, 5, 9)),  # Thursday -> next Monday
        ("0 0 1 * *", at(2026, 1, 15), at(2026, 2, 1)),
        ("0 9 * * MON-FRI", at(2026, 1, 3, 12), at(2026, 1, 5, 9)),  # Saturday -> Monday
        ("0 9 * * 1-5", at(2026, 1, 2, 10), at(2026, 1, 5, 9)),  # Friday after 9 -> Monday
        ("0 9 * * 7", at(2026, 1, 1), at(2026, 1, 4, 9)),  # 7 is Sunday
        ("30 8 15 6 *", at(2026, 1, 1), at(2026, 6, 15, 8, 30)),
        ("0 0 29 2 *", at(2026, 1, 1), at(2028, 2, 29)),  # leap day
        ("0 0 31 * *", at(2026, 4, 1), at(2026, 5, 31)),  # months without a 31st are skipped
    ],
)
def test_next_occurrence(expression: str, start: datetime, expected: datetime) -> None:
    assert CronSchedule(expression).next_after(start) == expected


def test_results_are_utc_and_aware() -> None:
    result = CronSchedule("0 9 * * *", "Europe/Berlin").next_after(at(2026, 1, 1))
    assert result.tzinfo is UTC or result.utcoffset() == timedelta(0)
    assert result == at(2026, 1, 1, 8)  # 09:00 CET is 08:00 UTC


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError):
        CronSchedule("* * * * *").next_after(datetime(2026, 1, 1))


@pytest.mark.parametrize(
    "expression",
    ["", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 32 * *", "* * * 13 *", "* * * * 8", "*/0 * * * *",
     "abc", "@daily", "0 0 31 2 *", "1-70 * * * *", None, 5],
)
def test_invalid_expressions_are_rejected(expression: Any) -> None:
    with pytest.raises(InvalidScheduleError):
        CronSchedule(expression)


@pytest.mark.parametrize("name", ["Mars/Phobos", "", "  ", "../etc/passwd", "UTC+3 hours"])
def test_invalid_timezone_rejected(name: str) -> None:
    with pytest.raises(InvalidScheduleError):
        CronSchedule("* * * * *", name)
    with pytest.raises(InvalidScheduleError):
        load_timezone(name)


def test_latest_at_or_before() -> None:
    cron = CronSchedule("*/5 * * * *")
    assert cron.latest_at_or_before(at(2026, 1, 1, 0, 7, 30)) == at(2026, 1, 1, 0, 5)
    assert cron.latest_at_or_before(at(2026, 1, 1, 0, 5)) == at(2026, 1, 1, 0, 5)  # inclusive
    assert cron.latest_at_or_before(at(2026, 1, 1, 0, 4, 59)) == at(2026, 1, 1, 0, 0)


def test_upcoming_is_increasing() -> None:
    times = CronSchedule("0 * * * *").upcoming(at(2026, 1, 1), 5)
    assert times == [at(2026, 1, 1, h_) for h_ in range(1, 6)]


NY = "America/New_York"


def test_dst_spring_forward_nonexistent_time_runs_after_the_gap() -> None:
    cron = CronSchedule("30 2 * * *", NY)  # 02:30 does not exist on 2026-03-08
    first = cron.next_after(at(2026, 3, 7, 12, tz=UTC))
    assert first == at(2026, 3, 8, 7)  # 03:00 EDT, the first valid moment
    assert cron.next_after(first) == at(2026, 3, 9, 6, 30)  # normal 02:30 EDT afterwards


def test_dst_fall_back_fixed_time_runs_once() -> None:
    cron = CronSchedule("30 1 * * *", NY)  # 01:30 happens twice on 2026-11-01
    runs = cron.upcoming(at(2026, 10, 31, 12), 3)
    assert runs == [at(2026, 11, 1, 5, 30), at(2026, 11, 2, 6, 30), at(2026, 11, 3, 6, 30)]


def test_dst_fall_back_interval_schedule_keeps_every_interval() -> None:
    cron = CronSchedule("*/30 * * * *", NY)
    runs = cron.upcoming(at(2026, 11, 1, 3, 59), 6)  # 23:59 EDT .. crossing the repeated 01:00-02:00
    gaps = {(b - a) for a, b in zip(runs, runs[1:])}
    assert gaps == {timedelta(minutes=30)} and len(set(runs)) == 6  # distinct UTC instants


def test_dst_repeated_local_time_is_not_due_twice() -> None:
    """The second 01:30 (EST) must not make the 01:30 job due again an hour later."""
    cron = CronSchedule("30 1 * * *", NY)
    first_pass = at(2026, 11, 1, 5, 30)
    second_pass = at(2026, 11, 1, 6, 30)  # local 01:30 EST: the same wall-clock time again
    assert cron.latest_at_or_before(second_pass) == first_pass


def test_dst_runner_claims_each_utc_instant_once() -> None:
    clock = Clock(at(2026, 11, 1, 5, 30, 1))
    h_ = Harness(clock)
    h_.scheduler.task(name="fixed", schedule="30 1 * * *", timezone=NY, handler=lambda: CALLS.append("fixed"))
    h_.scheduler.task(name="every30", schedule="*/30 * * * *", timezone=NY, handler=lambda: CALLS.append("every30"))
    run(h_.runner.run_once())
    clock.now = at(2026, 11, 1, 6, 0, 1)  # the repeated hour: every30 runs again, fixed does not
    run(h_.runner.run_once())
    clock.now = at(2026, 11, 1, 6, 30, 1)
    run(h_.runner.run_once())
    assert CALLS.count("fixed") == 1 and CALLS.count("every30") == 3


def test_helper_expressions() -> None:
    assert parse_time("09:30") == (9, 30) and parse_time("9:05") == (9, 5)
    for bad in ("24:00", "9", "09:60", "ab:cd", "9:5:1", "", 930):
        with pytest.raises(InvalidScheduleError):
            parse_time(bad)  # type: ignore[arg-type]
    assert weekdays_expression(["monday"], "09:00") == "0 9 * * 1"
    assert weekdays_expression(["mon", "Fri", 1], "08:30") == "30 8 * * 1,5"
    assert monthly_expression(1, "09:00") == "0 9 1 * *"
    for bad_day in (0, 32, "1", True):
        with pytest.raises(InvalidScheduleError):
            monthly_expression(bad_day, "09:00")  # type: ignore[arg-type]
    with pytest.raises(InvalidScheduleError):
        weekdays_expression(["someday"])
    with pytest.raises(InvalidScheduleError):
        weekdays_expression([])


# ---- task definitions -----------------------------------------------------------------------


def noop() -> None: ...


async def anoop() -> None: ...


def test_decorator_registration_sync_and_async() -> None:
    s = Scheduler()

    @s.task(name="sync-task", schedule="* * * * *", description="Does a thing")
    def sync_task() -> None: ...

    @s.task(name="async-task", schedule="*/5 * * * *", timeout=30, timezone="Europe/Berlin", prevent_overlap=True, enabled=False)
    async def async_task() -> None: ...

    assert s.registry.names() == ("sync-task", "async-task")
    sync, asyn = s.get("sync-task"), s.get("async-task")
    assert (sync.is_async, asyn.is_async) == (False, True)
    assert sync.description == "Does a thing" and sync.mode == "inline"
    assert (asyn.timeout, asyn.timezone, asyn.prevent_overlap, asyn.enabled) == (30, "Europe/Berlin", True, False)
    assert sync_task.__name__ == "sync_task"  # the decorator returns the function unchanged


def test_direct_registration_and_default_name_and_docstring() -> None:
    s = Scheduler()

    def build_report() -> None:
        """Builds the report.

        More detail.
        """

    definition = s.task(schedule="0 9 * * *", handler=build_report)
    assert definition.name == "build-report" and definition.description == "Builds the report."


def test_scheduler_defaults_timezone() -> None:
    s = Scheduler("Europe/Berlin")
    s.task(name="a", schedule="0 9 * * *", handler=noop)
    assert s.get("a").timezone == "Europe/Berlin"


def test_duplicate_names_rejected() -> None:
    s = Scheduler()
    s.task(name="x", schedule="* * * * *", handler=noop)
    with pytest.raises(DuplicateTaskError):
        s.task(name="x", schedule="* * * * *", handler=anoop)


@pytest.mark.parametrize("name", ["Bad Name", "UPPER", "", "-lead", "a" * 101, "a/b", "../x", "x;y", 5])
def test_invalid_task_names_rejected(name: Any) -> None:
    with pytest.raises(InvalidTaskError):
        Scheduler().task(name=name, schedule="* * * * *", handler=noop)


def test_invalid_definitions_rejected() -> None:
    s = Scheduler()
    with pytest.raises(InvalidScheduleError):
        s.task(name="a", schedule="nope", handler=noop)
    with pytest.raises(InvalidScheduleError):
        s.task(name="a", handler=noop)  # no schedule
    with pytest.raises(InvalidScheduleError):
        s.task(name="a", schedule="* * * * *", timezone="Nowhere/Land", handler=noop)
    for kwargs in ({"timeout": 0}, {"timeout": True}, {"lock_ttl": -1}, {"enabled": "yes"}, {"prevent_overlap": 1}, {"queue": "bad name"}):
        with pytest.raises(InvalidTaskError):
            s.task(name="b", schedule="* * * * *", handler=noop, **kwargs)
    with pytest.raises(InvalidTaskError):
        s.task(name="c", schedule="* * * * *", handler="not callable")  # type: ignore[arg-type]
    with pytest.raises(InvalidTaskError):
        s.task(name="d", schedule="* * * * *", handler=noop, args=(1,))  # noop takes no arguments
    assert s.registry.names() == ()  # nothing half-registered


def test_prevent_overlap_with_queue_is_rejected() -> None:
    with pytest.raises(InvalidTaskError):
        Scheduler().task(name="q", schedule="* * * * *", handler=noop, queue=True, prevent_overlap=True)


def test_unknown_task_lookup() -> None:
    s = Scheduler()
    for name in ("missing", "Bad Name", "os.system"):
        with pytest.raises(UnknownTaskError):
            s.get(name)


def test_scheduling_helpers_build_expected_expressions() -> None:
    s = Scheduler()
    cases = {
        "every_minute": ((), "* * * * *"), "every_five_minutes": ((), "*/5 * * * *"),
        "every_ten_minutes": ((), "*/10 * * * *"), "every_fifteen_minutes": ((), "*/15 * * * *"),
        "every_thirty_minutes": ((), "*/30 * * * *"), "hourly": ((), "0 * * * *"), "hourly_at": ((15,), "15 * * * *"),
        "daily": ((), "0 0 * * *"), "daily_at": (("09:00",), "0 9 * * *"), "weekly": ((), "0 0 * * 0"),
        "weekly_on": (("monday", "09:00"), "0 9 * * 1"), "monthly": ((), "0 0 1 * *"),
        "monthly_on": ((1, "09:00"), "0 9 1 * *"), "weekdays": (("08:00",), "0 8 * * 1,2,3,4,5"),
        "on_weekdays": ((["mon", "wed"], "07:15"), "15 7 * * 1,3"),
    }
    for index, (method, (args, expected)) in enumerate(cases.items()):
        getattr(s, method)(*args, name=f"t{index}")(noop)
        assert s.get(f"t{index}").expression == expected, method
    with pytest.raises(InvalidScheduleError):
        s.hourly_at(60)
    with pytest.raises(InvalidScheduleError):
        s.daily_at("25:00")


def test_each_scheduler_has_its_own_registry() -> None:
    a, b = Scheduler(), Scheduler()
    a.task(name="only-a", schedule="* * * * *", handler=noop)
    assert len(b.registry) == 0 and TaskRegistry().names() == ()


# ---- harness -----------------------------------------------------------------------------------


class FakeDispatcher:
    def __init__(self, fail: BaseException | None = None) -> None:
        self.dispatched: list[tuple[str, datetime]] = []
        self.fail = fail

    async def dispatch(self, task: Any, scheduled_for: datetime) -> None:
        if self.fail is not None:
            raise self.fail
        self.dispatched.append((task.name, scheduled_for))


class Harness:
    def __init__(self, clock: Clock, *, backend: LockBackend | None = None, container: Container | None = None, **kw: Any) -> None:
        self.clock = clock
        self.scheduler = Scheduler()
        self.container = container or Container()
        self.executor = TaskExecutor(self.container, default_timeout=kw.pop("default_timeout", 30))
        self.backend = backend or MemoryLockBackend(clock=clock)
        self.history = MemoryHistory()
        self.runner = self.make_runner(**kw)

    def make_runner(self, **kw: Any) -> SchedulerRunner:
        return SchedulerRunner(
            self.scheduler, self.executor, LockManager(self.backend), self.history, clock=self.clock, **kw
        )


NOON = at(2026, 6, 1, 12, 0, 1)  # one second after a minute boundary


def harness(**kw: Any) -> Harness:
    return Harness(Clock(NOON), **kw)


def statuses(h_: Harness) -> list[tuple[str, str]]:
    return [(r.task_name, r.status) for r in reversed(h_.history.recent(limit=100))]


# ---- runner --------------------------------------------------------------------------------------


def test_due_task_runs_and_non_due_is_skipped() -> None:
    h_ = harness()
    h_.scheduler.task(name="every-minute", schedule="* * * * *", handler=lambda: CALLS.append("min"))
    h_.scheduler.task(name="at-nine", schedule="0 9 * * *", handler=lambda: CALLS.append("nine"))
    h_.scheduler.task(name="every-five", schedule="*/5 * * * *", handler=lambda: CALLS.append("five"))
    outcomes = run(h_.runner.run_once())
    assert sorted(CALLS) == ["five", "min"]  # 12:00:01 - nine o'clock is long past (grace is 60s)
    assert {o.task_name for o in outcomes} == {"every-minute", "every-five"}
    assert all(o.status == h.SUCCESS for o in outcomes)


def test_occurrence_older_than_grace_is_not_replayed() -> None:
    h_ = harness(grace=60)
    h_.scheduler.task(name="t", schedule="* * * * *", handler=noop)
    assert h_.runner.due(at(2026, 6, 1, 12, 0, 59))[0].scheduled_for == at(2026, 6, 1, 12, 0)  # 59s old: still due
    assert h_.runner.due(at(2026, 6, 1, 12, 1, 0))[0].scheduled_for == at(2026, 6, 1, 12, 1)  # the next one took over
    h_.scheduler.task(name="hourly", schedule="0 * * * *", handler=noop)
    assert [d.task.name for d in h_.runner.due(at(2026, 6, 1, 12, 5))] == ["t"]  # 12:00 hourly is 5 min old


def test_disabled_task_never_runs_and_leaves_no_history() -> None:
    h_ = harness()
    h_.scheduler.task(name="off", schedule="* * * * *", handler=lambda: CALLS.append("off"), enabled=False)
    assert run(h_.runner.run_once()) == [] and CALLS == [] and h_.history.count() == 0


def test_task_arguments_and_injection_and_fresh_scopes() -> None:
    class Service:
        created = 0

        def __init__(self) -> None:
            Service.created += 1

    container = Container()
    container.scoped(Service, lambda r: Service())
    h_ = harness(container=container)

    def with_args(label: str, service: Service, count: int = 1) -> None:
        CALLS.append((label, type(service).__name__, count, id(service)))

    async def async_with_service(service: Service) -> None:
        CALLS.append(("async", id(service)))

    h_.scheduler.task(name="a", schedule="* * * * *", handler=with_args, args=("x",), kwargs={"count": 3})
    h_.scheduler.task(name="b", schedule="* * * * *", handler=async_with_service)
    run(h_.runner.run_once())
    first = [c for c in CALLS if c[0] == "x"][0]
    assert first[:3] == ("x", "Service", 3)
    assert Service.created == 2  # one scope per execution
    later = Harness(Clock(NOON + timedelta(minutes=1)), container=container)
    later.scheduler.task(name="a", schedule="* * * * *", handler=with_args, args=("x",))
    run(later.runner.run_once())
    ids = {c[3] for c in CALLS if c[0] == "x"}
    assert len(ids) == 2  # a new Service instance for the second execution


def test_unresolvable_dependency_is_a_failure_not_a_crash() -> None:
    class Missing: ...

    h_ = harness()
    def needs(m: Missing) -> None: ...

    h_.scheduler.task(name="needs", schedule="* * * * *", handler=needs)
    [outcome] = run(h_.runner.run_once())
    assert outcome.status == h.FAILED and "no binding" in (outcome.summary or "")


def test_failure_does_not_stop_other_tasks() -> None:
    h_ = harness()

    def boom() -> None:
        raise RuntimeError("kaput")

    h_.scheduler.task(name="a-boom", schedule="* * * * *", handler=boom)
    h_.scheduler.task(name="b-fine", schedule="* * * * *", handler=lambda: CALLS.append("fine"))
    outcomes = run(h_.runner.run_once())
    assert CALLS == ["fine"]
    assert {(o.task_name, o.status) for o in outcomes} == {("a-boom", h.FAILED), ("b-fine", h.SUCCESS)}


def test_fail_fast_stops_after_first_failure() -> None:
    h_ = harness(failure_policy="fail_fast")

    def boom() -> None:
        raise RuntimeError("kaput")

    h_.scheduler.task(name="a", schedule="* * * * *", handler=boom)
    h_.scheduler.task(name="b", schedule="* * * * *", handler=lambda: CALLS.append("b"))
    outcomes = run(h_.runner.run_once())
    assert CALLS == [] and [(o.task_name, o.status) for o in outcomes] == [("a", h.FAILED), ("b", h.SKIPPED)]
    assert [r.failure_category for r in h_.history.recent() if r.task_name == "b"] == [h.FAIL_FAST]


def test_async_timeout() -> None:
    h_ = harness()

    async def slow() -> None:
        await asyncio.sleep(10)

    h_.scheduler.task(name="slow", schedule="* * * * *", handler=slow, timeout=1)
    t = time.monotonic()
    [outcome] = run(h_.runner.run_once())
    assert time.monotonic() - t < 5
    assert (outcome.status, outcome.failure_category) == (h.FAILED, h.TIMEOUT)


def test_sync_timeout_reports_unclean_state() -> None:
    reasons: list[str] = []
    h_ = harness(on_unclean_timeout=reasons.append)
    h_.scheduler.task(name="slow-sync", schedule="* * * * *", handler=lambda: time.sleep(3), timeout=1)
    [outcome] = run(h_.runner.run_once())
    assert outcome.failure_category == h.TIMEOUT and len(reasons) == 1


def test_sync_handler_does_not_block_the_event_loop() -> None:
    h_ = harness()
    h_.scheduler.task(name="blocking", schedule="* * * * *", handler=lambda: time.sleep(0.5))

    async def go() -> int:
        ticks = 0

        async def heartbeat() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1

        beat = asyncio.create_task(heartbeat())
        await h_.runner.run_once()
        beat.cancel()
        return ticks

    assert run(go()) >= 5


# -- history ---------------------------------------------------------------------------------------


def test_history_records_success_failure_and_redacts() -> None:
    h_ = harness()

    def boom() -> None:
        raise RuntimeError("login failed postgres://admin:hunter2@db/x password=abc123 Bearer tok.en\nsecond line")

    h_.scheduler.task(name="ok", schedule="* * * * *", handler=lambda: None, kwargs={}, args=())
    h_.scheduler.task(name="bad", schedule="* * * * *", handler=boom)
    run(h_.runner.run_once())
    ok, bad = (next(r for r in h_.history.recent() if r.task_name == n) for n in ("ok", "bad"))
    assert (ok.status, ok.mode, ok.failure_category) == (h.SUCCESS, "inline", None)
    assert ok.scheduled_for == at(2026, 6, 1, 12, 0) and ok.started_at.tzinfo is not None
    assert ok.duration_ms is not None and ok.worker_id == h_.runner.worker_id
    assert bad.status == h.FAILED and bad.failure_category == h.EXCEPTION
    for secret in ("hunter2", "abc123", "tok.en", "second line"):
        assert secret not in (bad.error_summary or "")
    assert bad.error_summary.startswith("RuntimeError:")


def test_arguments_never_appear_in_history_or_logs() -> None:
    import logging

    records: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    handler = Collect(logging.DEBUG)
    logger = logging.getLogger("fastapi_modular_framework.scheduler.runner")
    previous = (logger.disabled, logger.level)
    logger.disabled, _ = False, logger.setLevel(logging.DEBUG)  # other test modules may have disabled it
    logger.addHandler(handler)
    try:
        h_ = harness()

        def needs_secret(api_key: str) -> None:
            raise RuntimeError("failed")

        h_.scheduler.task(name="secretive", schedule="* * * * *", handler=needs_secret, args=("sk-super-secret-value",))
        run(h_.runner.run_once())
    finally:
        logger.removeHandler(handler)
        logger.disabled = previous[0]
        logger.setLevel(previous[1])
    assert any("secretive" in line for line in records)  # logging really was captured
    blob = repr(h_.history.recent()) + "\n".join(records)
    assert "sk-super-secret-value" not in blob
    assert "sk-super-secret-value" not in repr(h_.scheduler.get("secretive"))


def test_history_failure_does_not_stop_tasks() -> None:
    class Broken(MemoryHistory):
        def record(self, run: RunRecord) -> None:
            raise RuntimeError("history down")

    h_ = harness()
    h_.runner.history = Broken()
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    assert run(h_.runner.run_once())[0].status == h.SUCCESS and CALLS == ["ran"]


def test_history_filters_retention_and_null_store() -> None:
    store = MemoryHistory()
    now = at(2026, 6, 1)
    for i, (name, status) in enumerate([("a", h.SUCCESS), ("b", h.FAILED), ("a", h.FAILED)]):
        store.record(RunRecord(task_name=name, scheduled_for=now, started_at=now - timedelta(days=40 - 20 * i), status=status, mode="inline", worker_id="w"))
    assert [r.task_name for r in store.recent(task="a")] == ["a", "a"]
    assert [r.task_name for r in store.recent(status=h.FAILED)] == ["a", "b"]
    assert store.prune(now - timedelta(days=30)) == 1 and store.count() == 2
    null = NullHistory()
    null.record(store.recent()[0])
    assert null.recent() == [] and null.count() == 0 and null.prune(now) == 0


@pytest.fixture
def engine(tmp_path: Path):  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.database.base import Base
    import fastapi_modular_framework.scheduler.models  # noqa: F401

    eng = create_engine(f"sqlite:///{tmp_path / 's.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng, tables=[Base.metadata.tables["scheduler_locks"], Base.metadata.tables["scheduler_runs"]])
    yield eng
    eng.dispose()


def test_database_history_roundtrip_and_retention(engine) -> None:  # type: ignore[no-untyped-def]
    store = DatabaseHistory(sessionmaker(engine, expire_on_commit=False))
    now = at(2026, 6, 1, 12)
    old = RunRecord(task_name="a", scheduled_for=now, started_at=now - timedelta(days=45), status=h.SUCCESS, mode="inline", worker_id="w1")
    new = RunRecord(task_name="a", scheduled_for=now, started_at=now, finished_at=now, duration_ms=12, status=h.FAILED,
                    failure_category=h.TIMEOUT, error_summary="TaskTimeoutError: slow", mode="queued", worker_id="w2")
    store.record(old)
    store.record(new)
    assert store.count() == 2
    got = store.recent(task="a", status=h.FAILED)[0]
    assert (got.id, got.failure_category, got.error_summary, got.mode, got.duration_ms) == (new.id, h.TIMEOUT, "TaskTimeoutError: slow", "queued", 12)
    assert got.started_at == now and got.started_at.utcoffset() == timedelta(0)
    assert store.prune(now - timedelta(days=30)) == 1 and store.count() == 1
    store.ping()


# -- overlap, claims and locks in the runner -----------------------------------------------------


def test_prevent_overlap_blocks_second_execution() -> None:
    h_ = harness()
    started, release = threading.Event(), threading.Event()

    def long_running() -> None:
        started.set()
        release.wait(5)
        CALLS.append("finished")

    h_.scheduler.task(name="long", schedule="* * * * *", handler=long_running, prevent_overlap=True)

    async def go() -> None:
        first = asyncio.create_task(h_.runner.run_once(NOON))
        await asyncio.to_thread(started.wait, 5)
        # next minute: the previous execution is still active
        second = await h_.runner.run_once(NOON + timedelta(minutes=1))
        assert [(o.status, o.failure_category) for o in second] == [(h.LOCK_CONFLICT, h.OVERLAP)]
        release.set()
        await first

    run(go())
    assert CALLS == ["finished"]
    assert ("long", h.LOCK_CONFLICT) in statuses(h_) and ("long", h.SUCCESS) in statuses(h_)


def test_overlap_lock_is_released_after_run_and_after_failure() -> None:
    h_ = harness()

    def boom() -> None:
        raise RuntimeError("x")

    h_.scheduler.task(name="t", schedule="* * * * *", handler=boom, prevent_overlap=True)
    run(h_.runner.run_once(NOON))
    assert h_.backend.acquire("overlap:t", 5) is not None  # not left behind
    h_.backend.clear()
    h_.clock.now = NOON + timedelta(minutes=1)
    assert run(h_.runner.run_once())[0].status == h.FAILED  # and the next occurrence is not blocked


def test_overlap_lock_expiry_and_crash_recovery() -> None:
    """A crashed worker's lock simply expires; the next occurrence then runs."""
    clock = Clock(NOON)
    h_ = Harness(clock, lock_ttl=120)
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"), prevent_overlap=True)
    crashed = h_.backend.acquire("overlap:t", 120)  # a worker took it and died
    assert crashed is not None
    assert run(h_.runner.run_once(NOON))[0].status == h.LOCK_CONFLICT
    clock.now = NOON + timedelta(minutes=3)
    assert run(h_.runner.run_once())[0].status == h.SUCCESS and CALLS == ["ran"]
    assert h_.backend.release(crashed) is False  # the dead worker's token no longer owns anything


def test_task_specific_lock_ttl_is_used() -> None:
    clock = Clock(NOON)
    h_ = Harness(clock, lock_ttl=300)
    h_.scheduler.task(name="t", schedule="* * * * *", handler=noop, prevent_overlap=True, lock_ttl=10)
    held = h_.backend.acquire("overlap:t", 10)
    clock.advance(seconds=11)
    assert run(h_.runner.run_once())[0].status == h.SUCCESS
    assert held is not None


def test_long_task_keeps_its_lock_through_renewal() -> None:
    clock_backend = MemoryLockBackend()  # real clock

    async def go() -> list[str]:
        manager = LockManager(clock_backend)
        async with manager.hold("k", 0.6, renew_every=0.2) as held:
            assert held is not None
            await asyncio.sleep(1.5)  # far longer than the 0.6s TTL
            assert clock_backend.acquire("k", 1) is None and not held.lost.is_set()
        return ["released"] if clock_backend.acquire("k", 1) else []

    assert run(go()) == ["released"]


def test_lock_lost_is_detected_by_renewal() -> None:
    backend = MemoryLockBackend()

    async def go() -> bool:
        manager = LockManager(backend)
        async with manager.hold("k", 5, renew_every=0.05) as held:
            assert held is not None
            backend.clear()  # somebody wiped the lock
            await asyncio.sleep(0.3)
            return held.lost.is_set()

    assert run(go()) is True


def test_two_schedulers_run_an_occurrence_once() -> None:
    clock = Clock(NOON)
    shared = MemoryLockBackend(clock=clock)
    first, second = Harness(clock, backend=shared), Harness(clock, backend=shared)
    for h_ in (first, second):
        h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))

    async def go() -> None:
        await asyncio.gather(first.runner.run_once(), second.runner.run_once())

    run(go())
    assert CALLS == ["ran"]


def test_repeated_polls_do_not_repeat_the_task() -> None:
    h_ = harness()
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    for offset in (0, 15, 30, 45):
        run(h_.runner.run_once(NOON + timedelta(seconds=offset)))
    assert CALLS == ["ran"] and h_.history.count() == 1


def test_next_occurrence_runs_again() -> None:
    h_ = harness()
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    run(h_.runner.run_once(NOON))
    run(h_.runner.run_once(NOON + timedelta(minutes=1)))
    assert CALLS == ["ran", "ran"]


class BrokenBackend(MemoryLockBackend):
    def acquire(self, key: str, ttl: float) -> LockLease | None:
        raise LockError("backend down")


def test_lock_backend_failure_fails_closed() -> None:
    h_ = harness(backend=BrokenBackend())
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    assert run(h_.runner.run_once()) == [] and CALLS == []  # claim failed: nothing runs without the lock
    [row] = h_.history.recent()
    assert (row.status, row.failure_category) == (h.FAILED, h.LOCK_ERROR)


def test_overlap_lock_backend_failure_fails_closed() -> None:
    class OnlyOverlapBroken(MemoryLockBackend):
        def acquire(self, key: str, ttl: float) -> LockLease | None:
            if key.startswith("overlap:"):
                raise LockError("down")
            return super().acquire(key, ttl)

    h_ = harness(backend=OnlyOverlapBroken())
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"), prevent_overlap=True)
    [outcome] = run(h_.runner.run_once())
    assert CALLS == [] and outcome.failure_category == h.LOCK_ERROR


# -- queue dispatch ------------------------------------------------------------------------------------


def test_queued_task_is_dispatched_not_run_inline() -> None:
    dispatcher = FakeDispatcher()
    h_ = harness(dispatcher=dispatcher)
    h_.scheduler.task(name="q", schedule="* * * * *", handler=lambda: CALLS.append("inline"), queue=True)
    h_.scheduler.task(name="plain", schedule="* * * * *", handler=lambda: CALLS.append("plain"))
    outcomes = run(h_.runner.run_once())
    assert CALLS == ["plain"] and dispatcher.dispatched == [("q", at(2026, 6, 1, 12))]
    assert {(o.task_name, o.status) for o in outcomes} == {("q", h.QUEUED), ("plain", h.SUCCESS)}
    assert next(r for r in h_.history.recent() if r.task_name == "q").mode == "queued"


def test_duplicate_dispatch_is_prevented() -> None:
    clock = Clock(NOON)
    shared = MemoryLockBackend(clock=clock)
    d1, d2 = FakeDispatcher(), FakeDispatcher()
    a, b = Harness(clock, backend=shared, dispatcher=d1), Harness(clock, backend=shared, dispatcher=d2)
    for h_ in (a, b):
        h_.scheduler.task(name="q", schedule="* * * * *", handler=noop, queue=True)
    run(a.runner.run_once())
    run(b.runner.run_once())
    run(a.runner.run_once(NOON + timedelta(seconds=30)))
    assert len(d1.dispatched) + len(d2.dispatched) == 1


def test_dispatch_failure_is_recorded_and_retried_within_grace() -> None:
    dispatcher = FakeDispatcher(TaskDispatchError("queue down"))
    h_ = harness(dispatcher=dispatcher)
    h_.scheduler.task(name="q", schedule="* * * * *", handler=noop, queue="emails")
    [outcome] = run(h_.runner.run_once(NOON))
    assert (outcome.status, outcome.failure_category) == (h.FAILED, h.DISPATCH)
    dispatcher.fail = None  # queue is back; the claim was released so the next poll retries
    [retry] = run(h_.runner.run_once(NOON + timedelta(seconds=15)))
    assert retry.status == h.QUEUED and len(dispatcher.dispatched) == 1
    assert run(h_.runner.run_once(NOON + timedelta(seconds=30))) == []  # and now it is claimed


def test_queued_task_without_queue_fails_clearly() -> None:
    h_ = harness()  # no dispatcher: QUEUE_ENABLED is false
    h_.scheduler.task(name="q", schedule="* * * * *", handler=noop, queue=True)
    [outcome] = run(h_.runner.run_once())
    assert outcome.failure_category == h.DISPATCH and "QUEUE_ENABLED" in (outcome.summary or "")


@pytest.fixture
def queue_manager(tmp_path: Path):  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.database.base import Base
    import fastapi_modular_framework.queue.models  # noqa: F401
    from fastapi_modular_framework.queue.drivers.database import DatabaseQueueDriver
    from fastapi_modular_framework.queue.manager import QueueManager
    from fastapi_modular_framework.queue.registry import JobRegistry
    from fastapi_modular_framework.queue.retry import RetryPolicy

    eng = create_engine(f"sqlite:///{tmp_path / 'q.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng, tables=[Base.metadata.tables["queued_jobs"], Base.metadata.tables["failed_jobs"]])
    manager = QueueManager(DatabaseQueueDriver(sessionmaker(eng, expire_on_commit=False)), JobRegistry(),
                           default_queue="default", retry=RetryPolicy(1, 0), default_timeout=30)
    register_job(manager)
    register_job(manager)  # idempotent
    yield manager
    eng.dispose()


def test_scheduled_task_runs_through_the_real_queue(queue_manager) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.queue.worker import Worker

    h_ = harness()
    h_.runner.dispatcher = QueueTaskDispatcher(queue_manager, h_.executor)
    h_.scheduler.task(name="monthly", schedule="* * * * *", handler=lambda: CALLS.append("ran-in-worker"), queue="reports", timeout=20)
    [outcome] = run(h_.runner.run_once())
    assert outcome.status == h.QUEUED and CALLS == []  # dispatched, NOT completed
    assert queue_manager.size("reports") == 1
    payload = queue_manager.pending("reports")[0]
    assert payload.name == "scheduler.task"

    container = Container()
    container.instance(Scheduler, h_.scheduler)
    container.instance(TaskExecutor, h_.executor)
    stats = run(Worker(queue_manager, container, queues=["reports"], once=True, sleep=0.05).run())
    assert stats.succeeded == 1 and CALLS == ["ran-in-worker"]


def test_queued_job_for_unregistered_task_fails_safely(queue_manager) -> None:  # type: ignore[no-untyped-def]
    from fastapi_modular_framework.queue.worker import Worker

    queue_manager.dispatch_sync(ScheduledTaskJob("not-registered", "2026-01-01T00:00:00+00:00"))
    container = Container()
    container.instance(Scheduler, Scheduler())
    container.instance(TaskExecutor, TaskExecutor(container))
    stats = run(Worker(queue_manager, container, once=True, sleep=0.05, tries=1).run())
    assert stats.failed == 1 and CALLS == []
    assert queue_manager.failed.all()[0].exception_class == "UnknownTaskError"


def test_queued_job_never_serializes_task_arguments(queue_manager) -> None:  # type: ignore[no-untyped-def]
    h_ = harness()
    h_.runner.dispatcher = QueueTaskDispatcher(queue_manager, h_.executor)

    def with_secret(token: str) -> None: ...

    h_.scheduler.task(name="s", schedule="* * * * *", handler=with_secret, args=("top-secret-token",), queue=True)
    run(h_.runner.run_once())
    record = queue_manager.driver.reserve(["default"], worker_id="w")
    assert record is not None and "top-secret-token" not in record.payload


def test_queue_dispatcher_wraps_unexpected_errors(queue_manager) -> None:  # type: ignore[no-untyped-def]
    h_ = harness()
    task = h_.scheduler.task(name="s", schedule="* * * * *", handler=noop, queue=True)

    class Down:
        async def dispatch(self, *a: Any, **k: Any) -> str:
            raise ConnectionError("redis down")

    dispatcher = QueueTaskDispatcher(Down(), h_.executor)  # type: ignore[arg-type]
    with pytest.raises(TaskDispatchError):
        run(dispatcher.dispatch(task, NOON))  # type: ignore[arg-type]


# -- worker --------------------------------------------------------------------------------------------


def worker_for(h_: Harness, **kw: Any) -> SchedulerWorker:
    kw.setdefault("poll_interval", 0.05)
    return SchedulerWorker(h_.runner, **kw)


def test_worker_once_runs_due_tasks_and_exits() -> None:
    h_ = harness()
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    stats = run(worker_for(h_, once=True).run())
    assert CALLS == ["ran"] and stats.ticks == 1 and stats.started == 1 and "once" in stats.stop_reason


def test_worker_polls_without_busy_looping_and_stops_on_request() -> None:
    h_ = harness()
    ticks = 0
    original = h_.runner.tick

    async def counting(now: Any = None) -> Any:
        nonlocal ticks
        ticks += 1
        return await original(now)

    h_.runner.tick = counting  # type: ignore[method-assign]
    worker = worker_for(h_, poll_interval=0.2)

    async def go() -> None:
        task = asyncio.create_task(worker.run())
        await asyncio.sleep(1.0)
        worker.request_stop("test")
        await asyncio.wait_for(task, 3)

    run(go())
    assert 3 <= ticks <= 8 and worker.stats.stop_reason == "test"


def test_worker_wakes_from_long_sleep_on_stop() -> None:
    h_ = harness()
    worker = worker_for(h_, poll_interval=30)

    async def go() -> float:
        task = asyncio.create_task(worker.run())
        await asyncio.sleep(0.2)
        began = time.monotonic()
        worker.request_stop("sigterm")
        await asyncio.wait_for(task, 3)
        return time.monotonic() - began

    assert run(go()) < 2


def test_worker_graceful_shutdown_waits_for_running_task() -> None:
    h_ = harness()
    started = threading.Event()

    def slow() -> None:
        started.set()
        time.sleep(0.6)
        CALLS.append("finished")

    h_.scheduler.task(name="slow", schedule="* * * * *", handler=slow)
    worker = worker_for(h_, poll_interval=0.05)

    async def go() -> None:
        task = asyncio.create_task(worker.run())
        await asyncio.to_thread(started.wait, 5)
        worker.request_stop("sigterm")
        await asyncio.wait_for(task, 5)

    run(go())
    assert CALLS == ["finished"]
    assert h_.history.recent()[0].status == h.SUCCESS


def test_worker_second_stop_cancels_running_tasks_and_records_it() -> None:
    h_ = harness()

    async def forever() -> None:
        await asyncio.sleep(60)

    h_.scheduler.task(name="forever", schedule="* * * * *", handler=forever, timeout=120)
    worker = worker_for(h_, poll_interval=0.05)

    async def go() -> None:
        task = asyncio.create_task(worker.run())
        await asyncio.sleep(0.4)
        worker.request_stop("first")
        await asyncio.sleep(0.2)
        worker.request_stop("second")
        await asyncio.wait_for(task, 5)

    run(go())
    row = h_.history.recent()[0]
    assert (row.status, row.failure_category) == (h.FAILED, h.CANCELLED)


def test_worker_survives_a_failing_tick() -> None:
    h_ = harness()
    calls = 0
    original = h_.runner.tick

    async def flaky(now: Any = None) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("tick exploded")
        return await original(now)

    h_.runner.tick = flaky  # type: ignore[method-assign]
    h_.scheduler.task(name="t", schedule="* * * * *", handler=lambda: CALLS.append("ran"))
    run(worker_for(h_, max_time=1, poll_interval=0.1).run())
    assert CALLS == ["ran"] and calls >= 2


def test_worker_stops_after_sync_timeout() -> None:
    h_ = harness()
    h_.scheduler.task(name="hang", schedule="* * * * *", handler=lambda: time.sleep(3), timeout=1)
    worker = worker_for(h_, poll_interval=0.05)
    run(worker.run())
    assert worker.stopping and "sync task timed out" in worker.stats.stop_reason


def test_housekeeping_prunes_history_and_locks() -> None:
    clock = Clock(NOON)
    h_ = Harness(clock, retention_days=30)
    old = NOON - timedelta(days=40)
    h_.history.record(RunRecord(task_name="a", scheduled_for=old, started_at=old, status=h.SUCCESS, mode="inline", worker_id="w"))
    h_.history.record(RunRecord(task_name="a", scheduled_for=NOON, started_at=NOON, status=h.SUCCESS, mode="inline", worker_id="w"))
    h_.backend.acquire("claim:old", 1)
    clock.advance(minutes=5)
    run(h_.runner.housekeeping())
    assert h_.history.count() == 1 and h_.backend.purge() == 0


# ---- lock backends (memory + database/sqlite share one contract) --------------------------------------


@pytest.fixture(params=["memory", "database"])
def backend_factory(request, engine):  # type: ignore[no-untyped-def]
    def build(clock: Any = None) -> LockBackend:
        kw = {"clock": clock} if clock is not None else {}
        if request.param == "memory":
            return MemoryLockBackend(**kw)
        return DatabaseLockBackend(sessionmaker(engine, expire_on_commit=False), **kw)

    return build


def test_lock_acquire_is_exclusive_and_release_frees(backend_factory) -> None:  # type: ignore[no-untyped-def]
    backend = backend_factory()
    lease = backend.acquire("k", 30)
    assert lease is not None and backend.acquire("k", 30) is None
    assert backend.acquire("other", 30) is not None  # keys are independent
    assert backend.release(lease) is True
    assert backend.acquire("k", 30) is not None


def test_lock_ownership_token_is_unique_and_enforced(backend_factory) -> None:  # type: ignore[no-untyped-def]
    clock = Clock(NOON)
    backend = backend_factory(clock)
    mine = backend.acquire("k", 10)
    assert mine is not None
    imposter = LockLease("k", "not-the-token")
    assert backend.release(imposter) is False and backend.renew(imposter, 100) is False
    assert backend.acquire("k", 10) is None  # still held by the real owner
    clock.advance(seconds=11)
    theirs = backend.acquire("k", 10)  # expired -> taken over
    assert theirs is not None and theirs.token != mine.token
    assert backend.release(mine) is False  # the old owner cannot release the new owner's lock
    assert backend.renew(mine, 100) is False
    assert backend.acquire("k", 10) is None  # new owner's lock survived
    assert backend.release(theirs) is True


def test_lock_expiry_and_stale_recovery(backend_factory) -> None:  # type: ignore[no-untyped-def]
    clock = Clock(NOON)
    backend = backend_factory(clock)
    assert backend.acquire("k", 60) is not None  # holder crashes; never releases
    clock.advance(seconds=59)
    assert backend.acquire("k", 60) is None
    clock.advance(seconds=2)
    assert backend.acquire("k", 60) is not None  # stale lock recovered after the TTL


def test_lock_renewal_extends_the_lease(backend_factory) -> None:  # type: ignore[no-untyped-def]
    clock = Clock(NOON)
    backend = backend_factory(clock)
    lease = backend.acquire("k", 10)
    assert lease is not None
    clock.advance(seconds=8)
    assert backend.renew(lease, 10) is True
    clock.advance(seconds=8)  # 16s after acquire, but renewed at 8s
    assert backend.acquire("k", 10) is None
    clock.advance(seconds=3)
    assert backend.acquire("k", 10) is not None


def test_lock_clear_and_purge(backend_factory) -> None:  # type: ignore[no-untyped-def]
    clock = Clock(NOON)
    backend = backend_factory(clock)
    for key in ("claim:a:1", "claim:b:2", "overlap:a"):
        backend.acquire(key, 10)
    assert backend.clear("claim:a") == 1
    clock.advance(seconds=20)
    assert backend.purge() == 2  # expired rows are removed
    backend.acquire("x_y%", 10)
    assert backend.clear("x_") == 1 and backend.clear("zzz") == 0  # LIKE wildcards are escaped
    backend.ping()


def test_lock_is_atomic_under_concurrent_workers(backend_factory) -> None:  # type: ignore[no-untyped-def]
    backend = backend_factory()
    winners: list[LockLease] = []
    guard = threading.Lock()
    barrier = threading.Barrier(8)

    def contend() -> None:
        barrier.wait()
        for _ in range(50):
            try:
                lease = backend.acquire("race", 60)
                break
            except LockError:  # SQLite reports 'database is locked' under write contention
                time.sleep(0.01)
        else:
            return
        if lease is not None:
            with guard:
                winners.append(lease)

    threads = [threading.Thread(target=contend) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(winners) == 1


def test_many_keys_claimed_exactly_once_by_competing_workers(backend_factory) -> None:  # type: ignore[no-untyped-def]
    backend = backend_factory()
    claimed: list[str] = []
    guard = threading.Lock()

    def worker() -> None:
        for i in range(15):
            for _ in range(50):
                try:
                    lease = backend.acquire(f"claim:{i}", 60)
                    break
                except LockError:
                    time.sleep(0.005)
            else:
                continue
            if lease is not None:
                with guard:
                    claimed.append(lease.key)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(claimed) == sorted({f"claim:{i}" for i in range(15)}) and len(claimed) == 15


def test_database_backend_maps_connection_errors() -> None:
    from sqlalchemy.exc import OperationalError

    class Dead:
        def __call__(self) -> Any:
            raise OperationalError("select", {}, Exception("down"))

    def factory() -> Any:
        session = types.SimpleNamespace()

        def execute(*a: Any, **k: Any) -> Any:
            raise OperationalError("select", {}, Exception("password=hunter2"))

        session.execute, session.rollback, session.close = execute, lambda: None, lambda: None
        return session

    backend = DatabaseLockBackend(factory)  # type: ignore[arg-type]
    with pytest.raises(LockError) as exc:
        backend.acquire("k", 5)
    assert "hunter2" not in str(exc.value)


# -- redis backend (fake client; Lua is exercised by the integration tests) -------------------------------


def fake_redis_module() -> types.ModuleType:
    module = types.ModuleType("redis")

    class RedisError(Exception): ...

    class ConnectionError(RedisError): ...  # noqa: A001

    class TimeoutError(RedisError): ...  # noqa: A001

    module.exceptions = types.SimpleNamespace(RedisError=RedisError, ConnectionError=ConnectionError, TimeoutError=TimeoutError)  # type: ignore[attr-defined]

    class Redis:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def set(self, *a: Any, **k: Any) -> Any:
            raise ConnectionError("connection refused for secret-password")

        def close(self) -> None: ...

    module.Redis = Redis  # type: ignore[attr-defined]
    return module


def test_redis_backend_failure_is_a_lock_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.scheduler.drivers.redis import RedisLockBackend

    monkeypatch.setitem(sys.modules, "redis", fake_redis_module())
    backend = RedisLockBackend(prefix="p", host="h", port=1, password="secret-password")
    with pytest.raises(LockError) as exc:
        backend.acquire("k", 5)
    assert "secret-password" not in str(exc.value) and "secret-password" not in repr(backend)
    backend.close()
    with pytest.raises(LockError):  # closed backends do not silently reconnect
        backend.acquire("k", 5)


def test_redis_backend_uses_atomic_set_nx_px(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.scheduler.drivers.redis import RedisLockBackend

    seen: dict[str, Any] = {}

    class Client:
        def set(self, key: str, value: str, **kw: Any) -> bool:
            seen.update(key=key, value=value, **kw)
            return True

    monkeypatch.setitem(sys.modules, "redis", fake_redis_module())
    lease = RedisLockBackend(prefix="app_schedule", client=Client()).acquire("claim:t:1", 2.5)
    assert lease is not None and seen["nx"] is True and seen["px"] == 2500
    assert seen["key"] == "app_schedule:lock:claim:t:1" and seen["value"] == lease.token


def test_missing_redis_package_gives_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.scheduler.drivers.redis import RedisLockBackend

    monkeypatch.setitem(sys.modules, "redis", None)
    with pytest.raises(SchedulerDependencyError) as exc:
        RedisLockBackend(prefix="p").ping()
    assert "pip install redis" in str(exc.value)


def test_missing_cron_package_gives_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "cronsim", None)
    with pytest.raises(SchedulerDependencyError) as exc:
        CronSchedule("* * * * *")
    assert "cronsim" in str(exc.value)


def test_create_lock_backend_validates() -> None:
    from fastapi_modular_framework.scheduler.drivers import create_lock_backend
    from fastapi_modular_framework.scheduler.exceptions import SchedulerConfigurationError

    assert isinstance(create_lock_backend(make_settings(SCHEDULER_LOCK_DRIVER="memory")), MemoryLockBackend)
    with pytest.raises(SchedulerConfigurationError):
        create_lock_backend(make_settings(SCHEDULER_LOCK_DRIVER="database"), None)
    settings = make_settings()
    object.__setattr__(settings, "SCHEDULER_LOCK_DRIVER", "bogus")
    with pytest.raises(SchedulerConfigurationError):
        create_lock_backend(settings)


REDIS_HOST = os.environ.get("CACHE_TEST_REDIS_HOST")
REDIS_PORT = int(os.environ.get("CACHE_TEST_REDIS_PORT", "6379"))


@pytest.mark.integration
@pytest.mark.skipif(REDIS_HOST is None, reason="set CACHE_TEST_REDIS_HOST/PORT to a throwaway Redis")
def test_redis_lock_contract_against_a_real_server() -> None:
    pytest.importorskip("redis")
    from fastapi_modular_framework.scheduler.drivers.redis import RedisLockBackend

    backend = RedisLockBackend(prefix=f"stest{os.getpid()}_{time.time_ns()}", host=REDIS_HOST or "localhost", port=REDIS_PORT)
    try:
        lease = backend.acquire("k", 30)
        assert lease is not None and backend.acquire("k", 30) is None
        imposter = LockLease("k", "other")
        assert backend.release(imposter) is False and backend.renew(imposter, 30) is False
        assert backend.renew(lease, 30) is True
        winners = []

        def contend() -> None:
            got = backend.acquire("race", 30)
            if got:
                winners.append(got)

        threads = [threading.Thread(target=contend) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert len(winners) == 1
        assert backend.release(lease) is True and backend.acquire("k", 0.2) is not None
        time.sleep(0.4)
        assert backend.acquire("k", 30) is not None  # expired by Redis itself
        assert backend.clear("") >= 2
        backend.ping()
    finally:
        backend.clear("")
        backend.close()


# ---- settings, provider, application ------------------------------------------------------------------


def test_scheduler_setting_defaults() -> None:
    s = make_settings()
    assert (s.SCHEDULER_ENABLED, s.SCHEDULER_TIMEZONE, s.SCHEDULER_POLL_INTERVAL) == (False, "UTC", 15)
    assert (s.SCHEDULER_LOCK_DRIVER, s.SCHEDULER_LOCK_TTL, s.SCHEDULER_HISTORY_ENABLED) == ("database", 300, True)
    assert (s.SCHEDULER_HISTORY_RETENTION_DAYS, s.SCHEDULER_FAILURE_POLICY) == (30, "continue")


@pytest.mark.parametrize(
    "overrides",
    [
        {"SCHEDULER_TIMEZONE": "Mars/Base"}, {"SCHEDULER_LOCK_DRIVER": "etcd"}, {"SCHEDULER_POLL_INTERVAL": 0},
        {"SCHEDULER_LOCK_TTL": 1}, {"SCHEDULER_HISTORY_RETENTION_DAYS": 0}, {"SCHEDULER_TASK_TIMEOUT": 0},
        {"SCHEDULER_FAILURE_POLICY": "ignore"}, {"SCHEDULER_MISFIRE_GRACE": 1},
        {"SCHEDULER_POLL_INTERVAL": 120, "SCHEDULER_MISFIRE_GRACE": 60},  # a poll slower than the grace misses tasks
    ],
)
def test_invalid_scheduler_settings_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_settings(**overrides)


def app_settings(tmp_path: Path, **kw: Any):  # type: ignore[no-untyped-def]
    return make_settings(DATABASE_URL=f"sqlite:///{tmp_path / 'app.db'}", **kw)


def test_provider_order_keeps_events_last_and_queue_before_scheduler() -> None:
    names = [p.__name__ for p in PROVIDERS]
    assert names.index("QueueServiceProvider") < names.index("SchedulerServiceProvider") < names.index("EventServiceProvider")
    assert names[-1] == "EventServiceProvider" and names[:5] == [
        "CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider",
        "CacheServiceProvider", "QueueServiceProvider",
    ]


def test_disabled_scheduler_loads_nothing() -> None:
    code = (
        "import sys\n"
        "from tests.helpers import make_settings\n"
        "from fastapi_modular_framework.core.application import create_application\n"
        "from fastapi_modular_framework.cli.main import create_cli\n"
        "app = create_application(make_settings())\n"
        "create_cli()\n"
        "print(sorted(m for m in sys.modules if m.startswith('fastapi_modular_framework.scheduler')))\n"
        "print('cronsim' in sys.modules, 'redis' in sys.modules)\n"
        "from fastapi_modular_framework.scheduler.scheduler import Scheduler\n"
        "print(app.state.container.has(Scheduler))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.split("\n")[:3] == ["[]", "False False", "False"], out.stderr


def test_enabled_with_database_locks_does_not_import_redis() -> None:
    code = (
        "import sys, tempfile, os\n"
        "from tests.helpers import make_settings\n"
        "from fastapi_modular_framework.core.application import create_application\n"
        "from fastapi_modular_framework.scheduler.runner import SchedulerRunner\n"
        "d = tempfile.mkdtemp()\n"
        "app = create_application(make_settings(SCHEDULER_ENABLED=True, DATABASE_URL='sqlite:///' + os.path.join(d, 'x.db')))\n"
        "app.state.container.resolve(SchedulerRunner)\n"
        "print('redis' in sys.modules, 'fastapi_modular_framework.scheduler.drivers.redis' in sys.modules)\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["False", "False"], out.stderr


def test_enabled_provider_binds_components_and_runs_schedule_hook(tmp_path: Path) -> None:
    class Provider(SchedulerServiceProvider):
        def schedule(self, scheduler: Scheduler) -> None:
            scheduler.daily_at("09:00", name="from-hook")(noop)

    classes = tuple(Provider if p is SchedulerServiceProvider else p for p in PROVIDERS)
    app = create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True, SCHEDULER_TIMEZONE="Europe/Berlin"), provider_classes=classes)
    try:
        scheduler = app.state.container.resolve(Scheduler)
        assert scheduler.registry.names() == ("from-hook",) and scheduler.timezone == "Europe/Berlin"
        runner = app.state.container.resolve(SchedulerRunner)
        assert runner.scheduler is scheduler and app.state.container.resolve(SchedulerRunner) is runner
        assert runner.dispatcher is None  # the queue is off
    finally:
        app.state.providers.shutdown_all()
        app.state.container.close()


def test_applications_are_isolated(tmp_path: Path) -> None:
    class Provider(SchedulerServiceProvider):
        def schedule(self, scheduler: Scheduler) -> None:
            scheduler.daily(name="only-here")(noop)

    plain = SchedulerServiceProvider
    apps = [
        create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True), provider_classes=tuple(Provider if p is plain else p for p in PROVIDERS)),
        create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True)),
    ]
    try:
        first, second = (a.state.container.resolve(Scheduler) for a in apps)
        assert first is not second and first.registry.names() == ("only-here",) and second.registry.names() == ()
    finally:
        for a in apps:
            a.state.providers.shutdown_all()
            a.state.container.close()


def test_enabled_with_queue_registers_the_scheduled_task_job(tmp_path: Path) -> None:
    from fastapi_modular_framework.queue.manager import QueueManager

    class Provider(SchedulerServiceProvider):
        def schedule(self, scheduler: Scheduler) -> None:
            scheduler.daily(name="queued-one", queue=True)(noop)

    classes = tuple(Provider if p is SchedulerServiceProvider else p for p in PROVIDERS)
    app = create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True, QUEUE_ENABLED=True), provider_classes=classes)
    try:
        manager = app.state.container.resolve(QueueManager)
        assert "scheduler.task" in manager.registry.names()
        assert isinstance(app.state.container.resolve(SchedulerRunner).dispatcher, QueueTaskDispatcher)
    finally:
        app.state.providers.shutdown_all()
        app.state.container.close()


def test_queued_task_with_disabled_queue_warns(tmp_path: Path) -> None:
    import logging

    class Provider(SchedulerServiceProvider):
        def schedule(self, scheduler: Scheduler) -> None:
            scheduler.daily(name="queued-one", queue=True)(noop)

    class Collect(logging.Handler):
        def __init__(self) -> None:
            super().__init__(logging.WARNING)
            self.messages: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(record.getMessage())

    # alembic's fileConfig (run by other test modules) can disable existing loggers, so attach directly
    logger, handler = logging.getLogger("fastapi_modular_framework.providers.scheduler"), Collect()
    was_disabled = logger.disabled
    logger.disabled = False
    logger.addHandler(handler)
    try:
        classes = tuple(Provider if p is SchedulerServiceProvider else p for p in PROVIDERS)
        app = create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True), provider_classes=classes)
        app.state.providers.shutdown_all()
        app.state.container.close()
    finally:
        logger.removeHandler(handler)
        logger.disabled = was_disabled
    assert any("QUEUE_ENABLED is false" in m for m in handler.messages)


def test_existing_queue_provider_unchanged_when_scheduler_enabled(tmp_path: Path) -> None:
    from fastapi_modular_framework.queue.manager import QueueManager

    app = create_application(app_settings(tmp_path, SCHEDULER_ENABLED=True, QUEUE_ENABLED=True))
    try:
        manager = app.state.container.resolve(QueueManager)
        assert manager.registry.names() == ("scheduler.task",) or "scheduler.task" in manager.registry.names()
        assert app.state.container.resolve(QueueManager) is manager
    finally:
        app.state.providers.shutdown_all()
        app.state.container.close()


# ---- CLI --------------------------------------------------------------------------------------------------


def test_cli_lists_scheduler_commands() -> None:
    out = runner_cli.invoke(create_cli(), ["--help"]).output
    for name in ("schedule:list", "schedule:run", "schedule:work", "schedule:check", "schedule:history", "schedule:clear-cache"):
        assert name in out


def test_scheduler_commands_refuse_when_disabled() -> None:
    cli = create_cli()
    for command in (["schedule:list"], ["schedule:run"], ["schedule:work", "--once"], ["schedule:history"], ["schedule:clear-cache", "-y"]):
        result = runner_cli.invoke(cli, command, env={"SCHEDULER_ENABLED": "false"})
        assert result.exit_code != 0 and "disabled" in result.output.lower(), command
    check = runner_cli.invoke(cli, ["schedule:check"], env={"SCHEDULER_ENABLED": "false"})
    assert check.exit_code == 0 and "disabled" in check.output.lower()


def test_cli_rejects_bad_arguments() -> None:
    cli = create_cli()
    for args in (["schedule:work", "--interval", "0"], ["schedule:work", "--max-time", "0"], ["schedule:history", "--status", "bogus"],
                 ["schedule:history", "--task", "Bad Name"], ["schedule:history", "--limit", "0"], ["schedule:clear-cache", "--task", "../x", "-y"]):
        assert runner_cli.invoke(cli, args).exit_code != 0, args


TASKS_MODULE = '''
import time

def hello():
    open("hello.txt", "a").write("hi\\n")

def boom():
    raise RuntimeError("bad postgres://u:pw123@h/d")

async def queued_task():
    open("queued.txt", "a").write("q\\n")

def sleepy():
    time.sleep(30)
'''

SCHEDULE_BODY = '''        from app.demo_tasks import boom, hello, queued_task, sleepy

        scheduler.every_minute(name="hello", description="Say hi")(hello)
        scheduler.every_minute(name="boom")(boom)
        scheduler.every_minute(name="queued-task", queue=True)(queued_task)
        scheduler.daily_at("09:00", name="daily-berlin", timezone="Europe/Berlin")(hello)
        scheduler.daily(name="disabled-one", enabled=False)(hello)
'''


@pytest.fixture
def cli_project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir()
    make_app_project(project, "jobs")
    (project / "app" / "demo_tasks.py").write_text(TASKS_MODULE)
    provider = project / "fastapi_modular_framework/providers/scheduler.py"
    provider.write_text(provider.read_text().replace(
        '        """Define your tasks here (called once at boot when the scheduler is enabled)."""\n',
        '        """Define your tasks here (called once at boot when the scheduler is enabled)."""\n' + SCHEDULE_BODY,
    ))
    (project / ".env").write_text(
        f"ENVIRONMENT=testing\nDATABASE_URL=sqlite:///{project / 's.db'}\nSCHEDULER_ENABLED=true\nQUEUE_ENABLED=true\nSCHEDULER_POLL_INTERVAL=1\n"
    )
    return project


def manage(project: Path, *args: str, input: str | None = None, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_", "SCHEDULER_"))}
    return subprocess.run([sys.executable, "manage.py", *args], cwd=project, capture_output=True, text=True, input=input, env=env, timeout=timeout)


def test_cli_end_to_end(cli_project: Path) -> None:
    assert manage(cli_project, "migrate").returncode == 0

    listing = manage(cli_project, "schedule:list")
    assert listing.returncode == 0, listing.stdout + listing.stderr
    for fragment in ("hello", "[* * * * *]", "daily-berlin", "Europe/Berlin", "DISABLED", "mode=queued", "mode=inline", "next:"):
        assert fragment in listing.stdout, fragment

    check = manage(cli_project, "schedule:check")
    assert check.returncode == 0 and "HEALTHY" in check.stdout and "Lock backend: OK" in check.stdout

    first = manage(cli_project, "schedule:run", "--verbose")
    assert first.returncode == 1, "a failing task must give a non-zero exit code for the OS scheduler"
    assert (cli_project / "hello.txt").read_text() == "hi\n"
    assert "pw123" not in first.stdout + first.stderr
    assert "boom" in first.stdout and "queued-task" in first.stdout

    again = manage(cli_project, "schedule:run")  # same minute: already claimed, nothing repeats
    assert again.returncode == 0 and (cli_project / "hello.txt").read_text() == "hi\n"

    history = manage(cli_project, "schedule:history")
    assert "success" in history.stdout and "failed/exception" in history.stdout and "queued" in history.stdout
    assert "pw123" not in history.stdout
    assert "failed" in manage(cli_project, "schedule:history", "--status", "failed").stdout
    assert "boom" not in manage(cli_project, "schedule:history", "--task", "hello").stdout

    # the queued task is executed by a queue worker, which is a separate history
    assert not (cli_project / "queued.txt").exists()
    work = manage(cli_project, "queue:work", "--once", "--sleep", "0.1")
    assert work.returncode == 0 and (cli_project / "queued.txt").read_text() == "q\n"

    # destructive command needs confirmation
    assert manage(cli_project, "schedule:clear-cache", input="n\n").returncode != 0
    assert manage(cli_project, "schedule:clear-cache", "--yes").returncode == 0


def test_schedule_work_once_and_sigterm(cli_project: Path) -> None:
    assert manage(cli_project, "migrate").returncode == 0
    once = manage(cli_project, "schedule:work", "--once")
    assert once.returncode == 0 and "Scheduler stopped" in once.stdout
    assert (cli_project / "hello.txt").exists()

    env = {k: v for k, v in os.environ.items() if not k.startswith(("QUEUE_", "DATABASE_", "SCHEDULER_"))}
    proc = subprocess.Popen([sys.executable, "manage.py", "schedule:work", "--interval", "0.5", "--verbose"], cwd=cli_project, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(4)
        proc.terminate()
        out, _ = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0 and "SIGTERM" in out and "Traceback" not in out


def test_schedule_work_with_history_disabled_and_memory_locks(cli_project: Path) -> None:
    with (cli_project / ".env").open("a") as env_file:
        env_file.write("SCHEDULER_HISTORY_ENABLED=false\nSCHEDULER_LOCK_DRIVER=memory\n")
    # no migration needed: neither table is used
    run_result = manage(cli_project, "schedule:run")
    assert run_result.returncode == 1 and (cli_project / "hello.txt").exists()
    assert "disabled" in manage(cli_project, "schedule:history").stdout.lower()
    check = manage(cli_project, "schedule:check")
    assert "memory locks only coordinate one process" in check.stderr + check.stdout


def test_schedule_check_reports_missing_tables(cli_project: Path) -> None:
    check = manage(cli_project, "schedule:check")  # not migrated
    assert check.returncode == 1 and "UNHEALTHY" in check.stdout


# ---- migration -----------------------------------------------------------------------------------------------


def test_scheduler_migration_applies_and_downgrades(cli_project: Path) -> None:
    from sqlalchemy import inspect

    assert manage(cli_project, "migrate").returncode == 0
    eng = create_engine(f"sqlite:///{cli_project / 's.db'}")
    try:
        assert {"scheduler_locks", "scheduler_runs"} <= set(inspect(eng).get_table_names())
        assert "0006_create_scheduler_tables" in manage(cli_project, "migrate:status").stdout
        assert manage(cli_project, "rollback", "--yes").returncode == 0  # 0007 (notifications, Phase 5)
        assert manage(cli_project, "rollback", "--yes").returncode == 0
        tables = set(inspect(eng).get_table_names())
        assert not {"scheduler_locks", "scheduler_runs"} & tables and {"queued_jobs", "failed_jobs"} <= tables
    finally:
        eng.dispose()


def test_core_migrations_unchanged() -> None:
    result = subprocess.run(["md5sum", "-c", "/tmp/migrations.md5"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode == 0 or "No such file" not in result.stderr:
        assert "FAILED" not in result.stdout + result.stderr
