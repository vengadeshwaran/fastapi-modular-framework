"""Queue driver contract and the plain records drivers exchange.

Drivers are *synchronous* and know nothing about job classes: they store and
hand back :class:`JobRecord` objects (an opaque JSON ``payload`` plus
scheduling metadata). Serialization, the trusted-class registry, retries and
execution live above the drivers, so a driver is easy to write and test.

Delivery is **at-least-once**: a job may run more than once (e.g. a worker
crashes after the handler finished but before ``complete``). Make jobs
idempotent.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

#: Extra seconds a reservation outlives the job timeout before another worker
#: may take the job over (crash recovery).
RESERVATION_GRACE_SECONDS = 30


def utcnow() -> datetime:
    """Current time, timezone-aware UTC (the only time zone used internally)."""
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """Attach UTC to naive values (SQLite) and convert aware ones to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class JobRecord:
    """One queued job as stored by a driver."""

    id: str
    queue: str
    name: str
    payload: str
    priority: int
    timeout: int
    available_at: datetime
    created_at: datetime
    attempts: int = 0
    reserved_at: datetime | None = None

    def with_attempts(self, attempts: int) -> "JobRecord":
        return replace(self, attempts=attempts)


@dataclass(frozen=True)
class FailedRecord:
    """A permanently failed job (payload kept so it can be retried)."""

    id: str
    queue: str
    name: str
    payload: str = field(repr=False)  # never printed
    attempts: int = 0
    exception_class: str = ""
    error_message: str = ""
    failed_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True)
class QueueStats:
    """Counts for one queue."""

    ready: int = 0
    delayed: int = 0
    reserved: int = 0

    @property
    def total(self) -> int:
        return self.ready + self.delayed + self.reserved


class QueueDriver(ABC):
    """Storage backend for queued and failed jobs."""

    name: str = "driver"

    # -- queued jobs -------------------------------------------------------
    @abstractmethod
    def push(self, record: JobRecord) -> None:
        """Persist ``record`` (``available_at`` in the future = delayed)."""

    def push_many(self, records: Sequence[JobRecord]) -> None:
        """Persist several records (drivers may override to do it atomically)."""
        for record in records:
            self.push(record)

    @abstractmethod
    def reserve(self, queues: Sequence[str], *, worker_id: str, min_lease: int = 0) -> JobRecord | None:
        """Atomically take the next available job from the first non-empty queue.

        The job becomes invisible to other workers, ``attempts`` is incremented,
        and the reservation lasts ``max(job.timeout, min_lease) + grace``
        seconds. Expired reservations (crashed workers) are made available
        again first. Returns ``None`` when nothing is ready.
        """

    @abstractmethod
    def complete(self, job_id: str) -> None:
        """Remove a successfully processed job."""

    @abstractmethod
    def release(self, job_id: str, *, available_at: datetime) -> None:
        """Return a reserved job to the queue, runnable from ``available_at``."""

    @abstractmethod
    def fail(self, job_id: str, failure: FailedRecord) -> None:
        """Atomically remove the job and store ``failure``."""

    @abstractmethod
    def cancel(self, job_id: str) -> bool:
        """Delete a job that is waiting (not reserved); return whether it was deleted."""

    @abstractmethod
    def stats(self, queue: str) -> QueueStats:
        """Counts of ready, delayed and reserved jobs."""

    @abstractmethod
    def peek(self, queue: str, limit: int = 20) -> list[JobRecord]:
        """Waiting jobs of ``queue`` in processing order (no reservation)."""

    # -- failed jobs ---------------------------------------------------------
    @abstractmethod
    def failed(self, limit: int = 100) -> list[FailedRecord]:
        """Failed jobs, newest first."""

    @abstractmethod
    def get_failed(self, job_id: str) -> FailedRecord | None: ...

    @abstractmethod
    def requeue_failed(self, job_id: str, *, available_at: datetime) -> bool:
        """Atomically move a failed job back to its queue with attempts reset."""

    @abstractmethod
    def forget_failed(self, job_id: str) -> bool: ...

    @abstractmethod
    def flush_failed(self) -> int: ...

    @abstractmethod
    def count_failed(self) -> int: ...

    # -- lifecycle -----------------------------------------------------------------
    @abstractmethod
    def ping(self) -> None:
        """Raise a ``QueueException`` if the backend is not usable."""

    @abstractmethod
    def close(self) -> None:
        """Release resources. Idempotent."""


def lease_seconds(timeout: int, min_lease: int) -> int:
    """Reservation length for a job (shared by every driver)."""
    return max(timeout, min_lease) + RESERVATION_GRACE_SECONDS


def after(seconds: float, now: datetime | None = None) -> datetime:
    """``now`` (default: current UTC time) plus ``seconds``."""
    return (now or utcnow()) + timedelta(seconds=seconds)
