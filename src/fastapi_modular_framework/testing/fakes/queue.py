"""FakeQueue: records what is dispatched, runs jobs only when you ask.

It is a real :class:`QueueManager` (same validation, registry and payload encoding - a job that cannot be
serialized fails here exactly as in production) on an in-memory driver that implements the full
:class:`QueueDriver` contract. Nothing runs automatically and no worker process is started.

    queue = FakeQueue()
    await queue.dispatch(SendEmailJob("a@b.com"))
    queue.assert_dispatched(SendEmailJob)
    queue.assert_dispatch_count(1)
    await queue.run_next(container)          # explicit execution via the production Worker
"""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
import threading
from typing import Any

from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.queue.contracts import (
    FailedRecord,
    JobRecord,
    QueueDriver,
    QueueStats,
    after,
    as_utc,
    lease_seconds,
    utcnow,
)
from fastapi_modular_framework.queue.job import Job
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.retry import RetryPolicy
from fastapi_modular_framework.queue.worker import Worker
from fastapi_modular_framework.testing.exceptions import FakeAssertionError


class FakeQueueDriver(QueueDriver):
    """In-memory, thread-safe implementation of the queue driver contract."""

    name = "fake"

    def __init__(self, clock: Callable[[], datetime] = utcnow) -> None:
        self._clock = clock
        self._jobs: OrderedDict[str, JobRecord] = OrderedDict()
        self._failed: OrderedDict[str, FailedRecord] = OrderedDict()
        self._lock = threading.RLock()
        #: When True a reservation ignores ``available_at`` (used by FakeQueue to run delayed/retried jobs).
        self.ignore_delay = False

    def push(self, record: JobRecord) -> None:
        with self._lock:
            self._jobs[record.id] = record

    def reserve(self, queues: Sequence[str], *, worker_id: str, min_lease: int = 0) -> JobRecord | None:
        now = self._clock()
        with self._lock:
            for record_id, record in list(self._jobs.items()):  # crashed reservations become available again
                if record.reserved_at and as_utc(record.reserved_at).timestamp() + lease_seconds(record.timeout, min_lease) <= now.timestamp():
                    self._jobs[record_id] = JobRecord(**{**record.__dict__, "reserved_at": None})
            for queue in queues:
                ready = [
                    r for r in self._jobs.values()
                    if r.queue == queue and r.reserved_at is None and (self.ignore_delay or as_utc(r.available_at) <= as_utc(now))
                ]
                if ready:
                    best = min(ready, key=lambda r: (-r.priority, as_utc(r.available_at), as_utc(r.created_at)))
                    taken = JobRecord(**{**best.__dict__, "attempts": best.attempts + 1, "reserved_at": now})
                    self._jobs[best.id] = taken
                    return taken
        return None

    def complete(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def release(self, job_id: str, *, available_at: datetime) -> None:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is not None:
                self._jobs[job_id] = JobRecord(**{**record.__dict__, "reserved_at": None, "available_at": available_at})

    def fail(self, job_id: str, failure: FailedRecord) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)
            self._failed[failure.id] = failure

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None or record.reserved_at is not None:
                return False
            del self._jobs[job_id]
            return True

    def stats(self, queue: str) -> QueueStats:
        now = as_utc(self._clock())
        with self._lock:
            mine = [r for r in self._jobs.values() if r.queue == queue]
        reserved = sum(1 for r in mine if r.reserved_at is not None)
        delayed = sum(1 for r in mine if r.reserved_at is None and as_utc(r.available_at) > now)
        return QueueStats(ready=len(mine) - reserved - delayed, delayed=delayed, reserved=reserved)

    def peek(self, queue: str, limit: int = 20) -> list[JobRecord]:
        with self._lock:
            waiting = [r for r in self._jobs.values() if r.queue == queue and r.reserved_at is None]
        return sorted(waiting, key=lambda r: (-r.priority, as_utc(r.available_at)))[:limit]

    def failed(self, limit: int = 100) -> list[FailedRecord]:
        with self._lock:
            return list(reversed(self._failed.values()))[:limit]

    def get_failed(self, job_id: str) -> FailedRecord | None:
        with self._lock:
            return self._failed.get(job_id)

    def requeue_failed(self, job_id: str, *, available_at: datetime) -> bool:
        with self._lock:
            failure = self._failed.pop(job_id, None)
            if failure is None:
                return False
            self._jobs[failure.id] = JobRecord(
                id=failure.id, queue=failure.queue, name=failure.name, payload=failure.payload, priority=0,
                timeout=60, available_at=available_at, created_at=self._clock(),
            )
            return True

    def forget_failed(self, job_id: str) -> bool:
        with self._lock:
            return self._failed.pop(job_id, None) is not None

    def flush_failed(self) -> int:
        with self._lock:
            count, self._failed = len(self._failed), OrderedDict()
            return count

    def count_failed(self) -> int:
        with self._lock:
            return len(self._failed)

    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None


@dataclass(frozen=True)
class DispatchedJob:
    """One recorded dispatch."""

    job: Job
    id: str
    queue: str
    delay: float
    priority: int | None

    @property
    def payload(self) -> dict[str, Any]:
        return self.job.to_payload()


class FakeQueue(QueueManager):
    def __init__(self, *, default_queue: str = "default", retry: RetryPolicy | None = None, clock: Callable[[], datetime] = utcnow) -> None:
        self.fake_driver = FakeQueueDriver(clock)
        super().__init__(self.fake_driver, default_queue=default_queue, retry=retry, clock=clock)
        self.dispatched: list[DispatchedJob] = []
        self._lock = threading.Lock()

    # -- recording (validation and encoding come from the production QueueManager) -----------------
    def _ensure_registered(self, job: Job) -> None:
        if not isinstance(job, Job):
            return  # QueueManager rejects it with a proper error
        cls = type(job)
        if cls.resolved_name() not in self.registry.names():
            self.registry.register(cls)  # a fake does not make tests register every job class by hand

    def dispatch_sync(self, job: Job, *, delay: float = 0, queue: str | None = None, priority: int | None = None) -> str:
        self._ensure_registered(job)
        job_id = super().dispatch_sync(job, delay=delay, queue=queue, priority=priority)
        record = next(r for r in self.fake_driver._jobs.values() if r.id == job_id)  # noqa: SLF001
        with self._lock:
            self.dispatched.append(DispatchedJob(job, job_id, record.queue, delay, priority))
        return job_id

    def dispatch_many_sync(self, jobs: Sequence[Job], *, delay: float = 0, queue: str | None = None, priority: int | None = None) -> list[str]:
        for job in jobs:
            self._ensure_registered(job)
        ids = super().dispatch_many_sync(jobs, delay=delay, queue=queue, priority=priority)
        with self._lock:
            for job, job_id in zip(jobs, ids, strict=True):
                self.dispatched.append(DispatchedJob(job, job_id, queue or self.default_queue, delay, priority))
        return ids

    # -- inspection -------------------------------------------------------------------------------------
    def of(self, job_class: type[Job]) -> list[DispatchedJob]:
        return [d for d in self.dispatched if type(d.job) is job_class]

    def payloads(self, job_class: type[Job]) -> list[dict[str, Any]]:
        return [d.payload for d in self.of(job_class)]

    # -- assertions ---------------------------------------------------------------------------------------
    def assert_dispatched(self, job_class: type[Job], *, times: int | None = None, where: Callable[[Job], bool] | None = None) -> None:
        matches = [d for d in self.of(job_class) if where is None or where(d.job)]
        if not matches:
            raise FakeAssertionError(f"Expected {job_class.__name__} to be dispatched; dispatched: {self._names()}")
        if times is not None and len(matches) != times:
            raise FakeAssertionError(f"Expected {job_class.__name__} to be dispatched {times} time(s), got {len(matches)}")

    def assert_not_dispatched(self, job_class: type[Job]) -> None:
        if self.of(job_class):
            raise FakeAssertionError(f"Expected {job_class.__name__} not to be dispatched, but it was {len(self.of(job_class))} time(s)")

    def assert_dispatch_count(self, count: int) -> None:
        if len(self.dispatched) != count:
            raise FakeAssertionError(f"Expected {count} dispatched job(s), got {len(self.dispatched)}: {self._names()}")

    def assert_nothing_dispatched(self) -> None:
        self.assert_dispatch_count(0)

    def _names(self) -> list[str]:
        return [type(d.job).__name__ for d in self.dispatched]

    # -- explicit execution --------------------------------------------------------------------------------------
    def worker(self, container: Container | None = None, **options: Any) -> Worker:
        return Worker(self, container or Container(), sleep=0, **options)

    async def run_next(self, container: Container | None = None, *, include_delayed: bool = True) -> bool:
        """Run one waiting job through the production :class:`Worker` (retry/failure rules included)."""
        self.fake_driver.ignore_delay = include_delayed
        try:
            return await self.worker(container).run_next()
        finally:
            self.fake_driver.ignore_delay = False

    async def run_all(self, container: Container | None = None, *, max_jobs: int = 100) -> int:
        """Run waiting jobs (including retries of jobs that fail) until the queue is empty; returns jobs run."""
        worker = self.worker(container)
        self.fake_driver.ignore_delay = True
        try:
            ran = 0
            while ran < max_jobs and await worker.run_next():
                ran += 1
            return ran
        finally:
            self.fake_driver.ignore_delay = False

    def run_all_sync(self, container: Container | None = None, *, max_jobs: int = 100) -> int:
        return asyncio.run(self.run_all(container, max_jobs=max_jobs))

    # -- failures ---------------------------------------------------------------------------------------------------
    def failed_jobs(self) -> list[FailedRecord]:
        return self.fake_driver.failed()

    def assert_failed(self, job_class: type[Job] | None = None) -> None:
        names = [f.name for f in self.failed_jobs()]
        wanted = job_class.resolved_name() if job_class else None
        if not names or (wanted and wanted not in names):
            raise FakeAssertionError(f"Expected a failed job{' ' + wanted if wanted else ''}; failed: {names}")

    def clear(self) -> None:
        """Forget recorded dispatches *and* queued/failed jobs."""
        with self._lock:
            self.dispatched.clear()
        self.fake_driver._jobs.clear()  # noqa: SLF001
        self.fake_driver.flush_failed()
