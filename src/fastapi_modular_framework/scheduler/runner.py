"""Find due tasks, claim them, run or dispatch them, record the result.

Per scheduler tick, for every enabled task:

1. **Due?** The most recent occurrence ``T`` (UTC) with ``T <= now`` is due while
   ``now - T < SCHEDULER_MISFIRE_GRACE``. Older occurrences are *not* replayed.
2. **Claim** the occurrence: an atomic lock on ``claim:<task>:<T>`` that is never
   released and expires shortly after the grace window. Among any number of
   scheduler processes (and repeated polls) exactly one claims it, so an occurrence
   is started at most once per claim lifetime. Different UTC instants are different
   occurrences, so repeated local times (DST fall-back) are never confused.
3. **Overlap** (``prevent_overlap``): hold ``overlap:<task>`` for the run (renewed
   while the task works). If it is held the occurrence is recorded as
   ``lock_conflict`` and *not* retried or queued for later.
4. **Run** inline (fresh DI scope, timeout) or **dispatch** to the queue.
5. **Record** the outcome (no arguments, no tracebacks, sanitized summary).

If the lock backend itself fails, the runner fails *closed*: that occurrence is
recorded as ``failed/lock_error`` and not run, because running without a lock could
execute it on several workers at once. Delivery is therefore at-most-once per claim
and, because a claim can expire while a slow worker still runs, at-least-once overall
in rare failure cases - tasks must be idempotent. This is not exactly-once.
"""

import asyncio
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
import os
import time
from typing import Protocol
import uuid

from fastapi_modular_framework.scheduler import history as h
from fastapi_modular_framework.scheduler.exceptions import LockError, SchedulerConfigurationError
from fastapi_modular_framework.scheduler.executor import ExecutionTimeoutError, TaskExecutor
from fastapi_modular_framework.scheduler.history import HistoryStore, RunRecord, summarize
from fastapi_modular_framework.scheduler.locks import LockLease, LockManager, as_utc, utcnow
from fastapi_modular_framework.scheduler.scheduler import Scheduler
from fastapi_modular_framework.scheduler.task import TaskDefinition

logger = logging.getLogger(__name__)

CLAIM_MARGIN_SECONDS = 60


class TaskDispatcher(Protocol):
    """Hands a queued task to the queue (see :mod:`fastapi_modular_framework.scheduler.queue_bridge`)."""

    async def dispatch(self, task: TaskDefinition, scheduled_for: datetime) -> None: ...


@dataclass(frozen=True)
class DueTask:
    task: TaskDefinition
    scheduled_for: datetime


@dataclass(frozen=True)
class RunOutcome:
    task_name: str
    scheduled_for: datetime
    status: str
    failure_category: str | None = None
    summary: str | None = None
    duration_ms: int | None = None

    @property
    def failed(self) -> bool:
        return self.status == h.FAILED


@dataclass
class RunnerStats:
    ticks: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)

    def count(self, outcome: RunOutcome) -> None:
        self.outcomes[outcome.status] = self.outcomes.get(outcome.status, 0) + 1


class SchedulerRunner:
    def __init__(
        self,
        scheduler: Scheduler,
        executor: TaskExecutor,
        locks: LockManager,
        history: HistoryStore,
        *,
        lock_ttl: int = 300,
        grace: int = 60,
        failure_policy: str = "continue",
        retention_days: int = 30,
        dispatcher: TaskDispatcher | None = None,
        worker_id: str | None = None,
        clock: Callable[[], datetime] = utcnow,
        on_unclean_timeout: Callable[[str], None] | None = None,
    ) -> None:
        self.scheduler = scheduler
        self.executor = executor
        self.locks = locks
        self.history = history
        self.lock_ttl = lock_ttl
        self.grace = grace
        self.failure_policy = failure_policy
        self.retention_days = retention_days
        self.dispatcher = dispatcher
        self.worker_id = worker_id or f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        self.clock = clock
        self.on_unclean_timeout = on_unclean_timeout
        self.stats = RunnerStats()

    # -- which tasks are due --------------------------------------------------------------
    def due(self, now: datetime | None = None) -> list[DueTask]:
        moment = as_utc(now or self.clock())
        window = timedelta(seconds=self.grace)
        found: list[DueTask] = []
        for task in self.scheduler.tasks():
            if not task.enabled:
                continue
            occurrence = task.schedule.latest_at_or_before(moment)
            if occurrence is not None and moment - occurrence < window:
                found.append(DueTask(task, occurrence))
        return found

    @staticmethod
    def claim_key(due: DueTask) -> str:
        return f"claim:{due.task.name}:{int(due.scheduled_for.timestamp())}"

    # -- one tick ----------------------------------------------------------------------------
    async def tick(self, now: datetime | None = None) -> list["asyncio.Task[list[RunOutcome]]"]:
        """Claim due occurrences and start running them; returns the running asyncio tasks."""
        moment = as_utc(now or self.clock())
        self.stats.ticks += 1
        claimed: list[tuple[DueTask, LockLease]] = []
        for due in self.due(moment):
            try:
                lease = await self.locks.acquire(self.claim_key(due), self.grace + CLAIM_MARGIN_SECONDS)
            except LockError as exc:  # fail closed: never run without the lock
                await self._record_now(due, h.FAILED, h.LOCK_ERROR, summarize(exc), moment)
                logger.error("Task %s not run: the lock backend failed (%s).", due.task.name, type(exc).__name__)
                continue
            if lease is None:
                logger.debug("Task %s occurrence %s was claimed by another worker.", due.task.name, due.scheduled_for.isoformat())
                continue
            claimed.append((due, lease))
        if not claimed:
            return []
        if self.failure_policy == "fail_fast":
            return [asyncio.create_task(self._sequential(claimed))]
        return [asyncio.create_task(self._single(due, lease)) for due, lease in claimed]

    async def run_once(self, now: datetime | None = None) -> list[RunOutcome]:
        """One tick, waiting for everything it started (what ``schedule:run`` does)."""
        tasks = await self.tick(now)
        outcomes: list[RunOutcome] = []
        for result in await asyncio.gather(*tasks):
            outcomes.extend(result)
        return outcomes

    async def _single(self, due: DueTask, lease: LockLease) -> list[RunOutcome]:
        return [await self._run_due(due, lease)]

    async def _sequential(self, claimed: list[tuple[DueTask, LockLease]]) -> list[RunOutcome]:
        outcomes: list[RunOutcome] = []
        for index, (due, lease) in enumerate(claimed):
            outcome = await self._run_due(due, lease)
            outcomes.append(outcome)
            if outcome.failed:
                for skipped, _ in claimed[index + 1 :]:
                    outcomes.append(
                        await self._record_now(skipped, h.SKIPPED, h.FAIL_FAST, "Skipped after an earlier task failed (fail_fast).", self.clock())
                    )
                break
        return outcomes

    # -- running one occurrence -----------------------------------------------------------------
    async def _run_due(self, due: DueTask, lease: LockLease) -> RunOutcome:
        task = due.task
        started = self.clock()
        began = time.monotonic()
        if task.queued:
            return await self._dispatch(due, lease, started)
        try:
            async with AsyncExitStack() as stack:
                if task.prevent_overlap:
                    held = await stack.enter_async_context(self.locks.hold(f"overlap:{task.name}", task.lock_ttl or self.lock_ttl))
                    if held is None:
                        logger.warning("Task %s skipped: the previous run is still active.", task.name)
                        return await self._finish(due, started, began, h.LOCK_CONFLICT, h.OVERLAP, "The previous execution is still running.")
                return await self._execute(due, started, began)
        except LockError as exc:
            logger.error("Task %s not run: the lock backend failed (%s).", task.name, type(exc).__name__)
            return await self._finish(due, started, began, h.FAILED, h.LOCK_ERROR, summarize(exc))

    async def _execute(self, due: DueTask, started: datetime, began: float) -> RunOutcome:
        task = due.task
        logger.info("Task %s started (scheduled for %s).", task.name, due.scheduled_for.isoformat())
        try:
            await self.executor.run(task)
        except asyncio.CancelledError:
            await asyncio.shield(self._finish(due, started, began, h.FAILED, h.CANCELLED, "Cancelled during shutdown."))
            raise
        except ExecutionTimeoutError as exc:
            logger.error("Task %s timed out after %ss.", task.name, self.executor.timeout_for(task))
            outcome = await self._finish(due, started, began, h.FAILED, h.TIMEOUT, summarize(exc))
            if exc.thread_abandoned and self.on_unclean_timeout is not None:
                self.on_unclean_timeout("a sync task timed out; restart the worker (its thread cannot be killed)")
            return outcome
        except Exception as exc:  # noqa: BLE001 - a failing task must not stop the others
            logger.error("Task %s failed: %s", task.name, summarize(exc))
            logger.debug("Task %s traceback", task.name, exc_info=True)
            return await self._finish(due, started, began, h.FAILED, h.EXCEPTION, summarize(exc))
        outcome = await self._finish(due, started, began, h.SUCCESS, None, None)
        logger.info("Task %s finished in %d ms.", task.name, outcome.duration_ms or 0)
        return outcome

    async def _dispatch(self, due: DueTask, lease: LockLease, started: datetime) -> RunOutcome:
        task, began = due.task, time.monotonic()
        try:
            if self.dispatcher is None:
                raise SchedulerConfigurationError("Queued tasks need the queue: set QUEUE_ENABLED=true.")
            await self.dispatcher.dispatch(task, due.scheduled_for)
        except Exception as exc:  # noqa: BLE001
            logger.error("Task %s could not be dispatched to the queue: %s", task.name, type(exc).__name__)
            if not isinstance(exc, SchedulerConfigurationError):
                # Free the claim so the next poll (still inside the grace window) can try again.
                try:
                    await self.locks.release(lease)
                except LockError:
                    pass
            return await self._finish(due, started, began, h.FAILED, h.DISPATCH, summarize(exc))
        logger.info("Task %s dispatched to the queue.", task.name)
        return await self._finish(due, started, began, h.QUEUED, None, None)

    # -- recording --------------------------------------------------------------------------------
    async def _finish(
        self, due: DueTask, started: datetime, began: float, status: str, category: str | None, summary: str | None
    ) -> RunOutcome:
        duration = int((time.monotonic() - began) * 1000)
        outcome = RunOutcome(due.task.name, due.scheduled_for, status, category, summary, duration)
        self.stats.count(outcome)
        await self._store(
            RunRecord(
                task_name=due.task.name, scheduled_for=due.scheduled_for, started_at=started, finished_at=self.clock(),
                duration_ms=duration, status=status, failure_category=category, error_summary=summary,
                mode=due.task.mode, worker_id=self.worker_id,
            )
        )
        return outcome

    async def _record_now(self, due: DueTask, status: str, category: str, summary: str, now: datetime) -> RunOutcome:
        return await self._finish(due, now, time.monotonic(), status, category, summary)

    async def _store(self, run: RunRecord) -> None:
        try:
            await asyncio.to_thread(self.history.record, run)
        except Exception as exc:  # noqa: BLE001 - history problems never stop tasks
            logger.warning("Could not record scheduler history (%s).", type(exc).__name__)

    async def housekeeping(self) -> None:
        """Prune old history and expired lock rows (errors are logged, never raised)."""
        cutoff = self.clock() - timedelta(days=self.retention_days)
        for label, action in (("history", lambda: self.history.prune(cutoff)), ("locks", self.locks.backend.purge)):
            try:
                removed = await asyncio.to_thread(action)
                if removed:
                    logger.info("Scheduler housekeeping removed %d expired %s record(s).", removed, label)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Scheduler %s housekeeping failed (%s).", label, type(exc).__name__)


