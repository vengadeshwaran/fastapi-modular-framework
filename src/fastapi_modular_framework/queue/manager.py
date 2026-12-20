"""Queue manager: the public API for dispatching and inspecting jobs.

::

    queue = container.resolve(QueueManager)
    job_id = await queue.dispatch(SendWelcomeEmail("user@example.com"))
    await queue.dispatch(SendWelcomeEmail("a@b.c"), delay=60, queue="emails", priority=5)
    ids = await queue.dispatch_many([JobA(), JobB()])
    queue.dispatch_sync(JobA())        # from plain sync code (a ``def`` endpoint)

Driver calls are blocking I/O: the ``async`` methods run them in a worker
thread so the event loop is never blocked; the ``*_sync`` variants call the
driver directly.

``dispatch`` only *persists* the job. It does not run anything; a separate
``queue:work`` process does. Delivery is at-least-once.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
import math
from typing import Any
import uuid

from fastapi_modular_framework.queue.contracts import JobRecord, QueueDriver, QueueStats, after, utcnow
from fastapi_modular_framework.queue.exceptions import InvalidQueueArgumentError
from fastapi_modular_framework.queue.failed import FailedJobManager
from fastapi_modular_framework.queue.job import MAX_PRIORITY, Job, validate_queue_name
from fastapi_modular_framework.queue.registry import JobRegistry
from fastapi_modular_framework.queue.retry import RetryPolicy
from fastapi_modular_framework.queue.serializers import check_rebuildable, encode_envelope

MAX_DELAY_SECONDS = 365 * 24 * 3600


@dataclass(frozen=True)
class PendingJob:
    """Safe view of a waiting job (no payload)."""

    id: str
    queue: str
    name: str
    attempts: int
    priority: int
    available_at: datetime


class QueueManager:
    def __init__(
        self,
        driver: QueueDriver,
        registry: JobRegistry | None = None,
        *,
        default_queue: str = "default",
        retry: RetryPolicy | None = None,
        default_timeout: int = 60,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.driver = driver
        self.registry = registry or JobRegistry()
        self.default_queue = validate_queue_name(default_queue)
        self.retry = retry or RetryPolicy()
        self.default_timeout = default_timeout
        self.clock = clock
        self.failed = FailedJobManager(driver, clock)

    def __repr__(self) -> str:
        return f"QueueManager(driver={self.driver.name!r}, default={self.default_queue!r})"

    # -- registration ----------------------------------------------------------------
    def register(self, *job_classes: type[Job]) -> None:
        for job_class in job_classes:
            self.registry.register(job_class)

    # -- building records ------------------------------------------------------------------
    @staticmethod
    def _delay(delay: object) -> float:
        if isinstance(delay, bool) or not isinstance(delay, (int, float)):
            raise InvalidQueueArgumentError("delay must be a number of seconds.")
        if not math.isfinite(delay) or delay < 0 or delay > MAX_DELAY_SECONDS:
            raise InvalidQueueArgumentError("delay must be between 0 seconds and one year.")
        return float(delay)

    def _record(
        self, job: Job, delay: float, queue: str | None, priority: int | None, now: datetime
    ) -> JobRecord:
        if not isinstance(job, Job):
            raise InvalidQueueArgumentError("dispatch() needs a Job instance.")
        name = self.registry.name_for(job)
        options = job.options()
        queue_name = validate_queue_name(queue or options.queue or self.default_queue)
        chosen = options.priority if priority is None else priority
        if isinstance(chosen, bool) or not isinstance(chosen, int) or not 0 <= chosen <= MAX_PRIORITY:
            raise InvalidQueueArgumentError(f"priority must be an integer 0-{MAX_PRIORITY}.")
        timeout = options.timeout or self.default_timeout
        data = job.to_payload()
        check_rebuildable(type(job), data)  # fail at dispatch, not later in a worker
        payload = encode_envelope(name, data, chosen, timeout)
        return JobRecord(
            id=uuid.uuid4().hex,
            queue=queue_name,
            name=name,
            payload=payload,
            priority=chosen,
            timeout=timeout,
            available_at=after(delay, now),
            created_at=now,
        )

    # -- dispatching ------------------------------------------------------------------------------
    def dispatch_sync(
        self, job: Job, *, delay: float = 0, queue: str | None = None, priority: int | None = None
    ) -> str:
        """Persist ``job`` and return its id."""
        record = self._record(job, self._delay(delay), queue, priority, self.clock())
        self.driver.push(record)
        return record.id

    def dispatch_many_sync(
        self, jobs: Sequence[Job], *, delay: float = 0, queue: str | None = None, priority: int | None = None
    ) -> list[str]:
        """Persist several jobs. Every job is validated first, so a bad job queues nothing.

        The database driver stores them in one transaction; the Redis driver
        pushes them one by one (a connection failure part-way can leave a prefix queued).
        """
        wait, now = self._delay(delay), self.clock()
        records = [self._record(job, wait, queue, priority, now) for job in jobs]
        if records:
            self.driver.push_many(records)
        return [r.id for r in records]

    async def dispatch(self, job: Job, **options: Any) -> str:
        return await asyncio.to_thread(lambda: self.dispatch_sync(job, **options))

    async def dispatch_many(self, jobs: Sequence[Job], **options: Any) -> list[str]:
        return await asyncio.to_thread(lambda: self.dispatch_many_sync(jobs, **options))

    # -- inspection -----------------------------------------------------------------------------------
    def stats(self, queue: str | None = None) -> QueueStats:
        return self.driver.stats(validate_queue_name(queue or self.default_queue))

    def size(self, queue: str | None = None) -> int:
        """Ready + delayed + reserved jobs in ``queue``."""
        return self.stats(queue).total

    def pending(self, queue: str | None = None, limit: int = 20) -> list[PendingJob]:
        records = self.driver.peek(validate_queue_name(queue or self.default_queue), limit)
        return [
            PendingJob(r.id, r.queue, r.name, r.attempts, r.priority, r.available_at) for r in records
        ]

    def cancel(self, job_id: str) -> bool:
        """Delete a waiting job. A job a worker already reserved cannot be cancelled safely."""
        return self.driver.cancel(job_id)

    async def asize(self, queue: str | None = None) -> int:
        return await asyncio.to_thread(self.size, queue)

    async def acancel(self, job_id: str) -> bool:
        return await asyncio.to_thread(self.cancel, job_id)

    # -- lifecycle ---------------------------------------------------------------------------------------------
    def check(self) -> None:
        self.driver.ping()

    def close(self) -> None:
        self.driver.close()
