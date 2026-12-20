"""FakeScheduler: defines tasks like the real :class:`Scheduler`, but only runs them when told to.

It starts no worker, uses no cron daemon and no lock/history tables. The task *definitions* are the
production ones (cron validation, naming, options), so a task that would be rejected in production is
rejected here too.

    scheduler = FakeScheduler()

    @scheduler.task(name="daily-report", schedule="0 9 * * *")
    async def report(): ...

    scheduler.assert_registered("daily-report")
    run = await scheduler.run("daily-report")        # explicit, with dependency injection
    scheduler.assert_executed("daily-report")

    scheduler.simulate_result("daily-report", error=RuntimeError("boom"))   # next runs fail without calling the handler
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import threading
from typing import Any

from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.scheduler.executor import TaskExecutor
from fastapi_modular_framework.scheduler.scheduler import Scheduler
from fastapi_modular_framework.scheduler.task import TaskDefinition
from fastapi_modular_framework.testing.exceptions import FakeAssertionError


@dataclass(frozen=True)
class TaskRun:
    name: str
    ok: bool
    error: BaseException | None = None
    simulated: bool = False


class FakeScheduler(Scheduler):
    def __init__(self, timezone: str = "UTC", *, container: Container | None = None) -> None:
        super().__init__(timezone)
        self.container = container or Container()
        self.runs: list[TaskRun] = []
        self._simulated: dict[str, BaseException | None] = {}
        self._lock = threading.Lock()

    # -- inspection ---------------------------------------------------------------------------------------
    def definition(self, name: str) -> TaskDefinition:
        return self.get(name)

    def names(self) -> tuple[str, ...]:
        return self.registry.names()

    def runs_of(self, name: str) -> list[TaskRun]:
        return [r for r in self.runs if r.name == name]

    # -- simulation / execution ---------------------------------------------------------------------------------
    def simulate_result(self, name: str, *, error: BaseException | None = None) -> None:
        """Runs of ``name`` no longer call the handler: they succeed (``error=None``) or fail with ``error``."""
        self.get(name)  # must exist
        self._simulated[name] = error

    def stop_simulating(self, name: str | None = None) -> None:
        if name is None:
            self._simulated.clear()
        else:
            self._simulated.pop(name, None)

    async def run(self, name: str, *, raise_errors: bool = False) -> TaskRun:
        """Run one task now (never because of the clock). Handler arguments are injected from the container."""
        task = self.get(name)
        if name in self._simulated:
            error = self._simulated[name]
            run = TaskRun(name, error is None, error, simulated=True)
        else:
            try:
                await TaskExecutor(self.container).run(task)
                run = TaskRun(name, True)
            except Exception as exc:  # noqa: BLE001 - recorded and (optionally) re-raised
                run = TaskRun(name, False, exc)
        with self._lock:
            self.runs.append(run)
        if raise_errors and run.error is not None:
            raise run.error
        return run

    def run_sync(self, name: str, **kwargs: Any) -> TaskRun:
        return asyncio.run(self.run(name, **kwargs))

    async def run_due(self, predicate: Callable[[TaskDefinition], bool] = lambda task: task.enabled) -> list[TaskRun]:
        """Run every task selected by ``predicate`` (default: all enabled tasks), in registration order."""
        return [await self.run(task.name) for task in self.tasks() if predicate(task)]

    # -- assertions ------------------------------------------------------------------------------------------------
    def assert_registered(self, name: str, *, schedule: str | None = None) -> None:
        if name not in self.registry:
            raise FakeAssertionError(f"Expected task {name!r} to be registered; registered: {list(self.names())}")
        if schedule is not None and self.get(name).expression != schedule:
            raise FakeAssertionError(f"Task {name!r} runs on {self.get(name).expression!r}, expected {schedule!r}")

    def assert_not_registered(self, name: str) -> None:
        if name in self.registry:
            raise FakeAssertionError(f"Expected task {name!r} not to be registered")

    def assert_executed(self, name: str, *, times: int | None = None) -> None:
        count = len(self.runs_of(name))
        if count == 0 or (times is not None and count != times):
            raise FakeAssertionError(f"Expected task {name!r} to run {times if times is not None else 'at least once'} time(s), it ran {count}")

    def assert_not_executed(self, name: str) -> None:
        if self.runs_of(name):
            raise FakeAssertionError(f"Expected task {name!r} not to run, but it ran {len(self.runs_of(name))} time(s)")

    def assert_succeeded(self, name: str) -> None:
        self.assert_executed(name)
        if not self.runs_of(name)[-1].ok:
            raise FakeAssertionError(f"Task {name!r} failed: {type(self.runs_of(name)[-1].error).__name__}")

    def assert_failed(self, name: str) -> None:
        self.assert_executed(name)
        if self.runs_of(name)[-1].ok:
            raise FakeAssertionError(f"Expected task {name!r} to fail, but it succeeded")

    def clear(self) -> None:
        self.runs.clear()
        self._simulated.clear()
