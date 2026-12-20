"""Database queue driver (PostgreSQL in production, SQLite works for development/tests).

Reservation algorithm - safe with any number of concurrent workers:

1. one transaction; expired reservations of the polled queues become
   ``pending`` again (crash recovery - the attempt they consumed stays counted);
2. pick the best candidate: ``priority DESC, available_at, created_at`` with
   ``SELECT ... FOR UPDATE SKIP LOCKED`` (PostgreSQL: concurrent workers skip rows
   another worker is claiming instead of waiting; ignored on SQLite);
3. claim it with a compare-and-set ``UPDATE ... WHERE id=? AND status='pending'``;
   the row count proves *this* worker won, even on databases without row locks.

Every operation runs in its own short transaction: it commits on success and
rolls back on any error, so a failure never leaves half-applied state.
All timestamps are timezone-aware UTC.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
import logging

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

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
from fastapi_modular_framework.queue.exceptions import QueueConnectionError, QueueDriverError
from fastapi_modular_framework.queue.models import FailedJob, QueuedJob
from fastapi_modular_framework.queue.serializers import decode_envelope

logger = logging.getLogger(__name__)
_CANDIDATE_ATTEMPTS = 5


def _to_record(row: QueuedJob) -> JobRecord:
    return JobRecord(
        id=row.id,
        queue=row.queue,
        name=row.name,
        payload=row.payload,
        priority=row.priority,
        timeout=row.timeout,
        available_at=as_utc(row.available_at),
        created_at=as_utc(row.created_at) if row.created_at else utcnow(),
        attempts=row.attempts,
        reserved_at=as_utc(row.reserved_at) if row.reserved_at else None,
    )


def _to_failed(row: FailedJob) -> FailedRecord:
    return FailedRecord(
        id=row.id,
        queue=row.queue,
        name=row.name,
        payload=row.payload,
        attempts=row.attempts,
        exception_class=row.exception_class,
        error_message=row.error_message,
        failed_at=as_utc(row.failed_at),
    )


class DatabaseQueueDriver(QueueDriver):
    name = "database"

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._factory = session_factory
        self._clock = clock

    @contextmanager
    def _session(self) -> Iterator[Session]:
        """One transaction: commit on success, roll back and map errors otherwise."""
        session = self._factory()
        try:
            yield session
            session.commit()
        except Exception as exc:
            session.rollback()
            if isinstance(exc, OperationalError) or (
                isinstance(exc, DBAPIError) and exc.connection_invalidated
            ):
                raise QueueConnectionError() from exc
            if isinstance(exc, SQLAlchemyError):
                raise QueueDriverError("A database queue operation failed.") from exc
            raise
        finally:
            session.close()

    # -- queued jobs -----------------------------------------------------------------------
    @staticmethod
    def _row(record: JobRecord) -> QueuedJob:
        return QueuedJob(
            id=record.id,
            queue=record.queue,
            name=record.name,
            payload=record.payload,
            status="pending",
            attempts=record.attempts,
            priority=record.priority,
            timeout=record.timeout,
            available_at=record.available_at,
            created_at=record.created_at,
        )

    def push(self, record: JobRecord) -> None:
        with self._session() as session:
            session.add(self._row(record))

    def push_many(self, records: Sequence[JobRecord]) -> None:
        with self._session() as session:  # all or nothing
            session.add_all([self._row(r) for r in records])

    def reserve(self, queues: Sequence[str], *, worker_id: str, min_lease: int = 0) -> JobRecord | None:
        now = self._clock()
        with self._session() as session:
            session.execute(  # crash recovery: expired reservations become available again
                update(QueuedJob)
                .where(
                    QueuedJob.status == "reserved",
                    QueuedJob.reserved_until < now,
                    QueuedJob.queue.in_(list(queues)),
                )
                .values(status="pending", reserved_at=None, reserved_until=None, reserved_by=None)
            )
            for queue in queues:
                for _ in range(_CANDIDATE_ATTEMPTS):
                    candidate = session.execute(
                        select(QueuedJob.id, QueuedJob.timeout)
                        .where(
                            QueuedJob.queue == queue,
                            QueuedJob.status == "pending",
                            QueuedJob.available_at <= now,
                        )
                        .order_by(QueuedJob.priority.desc(), QueuedJob.available_at, QueuedJob.created_at)
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    ).first()
                    if candidate is None:
                        break
                    claimed = session.execute(
                        update(QueuedJob)
                        .where(QueuedJob.id == candidate.id, QueuedJob.status == "pending")
                        .values(
                            status="reserved",
                            attempts=QueuedJob.attempts + 1,
                            reserved_at=now,
                            reserved_until=after(lease_seconds(candidate.timeout, min_lease), now),
                            reserved_by=worker_id[:64],
                        )
                    )
                    if claimed.rowcount == 1:
                        session.flush()
                        row = session.get(QueuedJob, candidate.id, populate_existing=True)
                        assert row is not None
                        return _to_record(row)
                    # lost the race for this row: look at the next candidate
        return None

    def complete(self, job_id: str) -> None:
        with self._session() as session:
            session.execute(delete(QueuedJob).where(QueuedJob.id == job_id))

    def release(self, job_id: str, *, available_at: datetime) -> None:
        with self._session() as session:
            session.execute(
                update(QueuedJob)
                .where(QueuedJob.id == job_id, QueuedJob.status == "reserved")
                .values(
                    status="pending", available_at=available_at,
                    reserved_at=None, reserved_until=None, reserved_by=None,
                )
            )

    def fail(self, job_id: str, failure: FailedRecord) -> None:
        with self._session() as session:  # delete + insert in one transaction
            session.execute(delete(QueuedJob).where(QueuedJob.id == job_id))
            session.merge(
                FailedJob(
                    id=failure.id, queue=failure.queue, name=failure.name, payload=failure.payload,
                    attempts=failure.attempts, exception_class=failure.exception_class[:255],
                    error_message=failure.error_message, failed_at=failure.failed_at,
                )
            )

    def cancel(self, job_id: str) -> bool:
        with self._session() as session:
            result = session.execute(
                delete(QueuedJob).where(QueuedJob.id == job_id, QueuedJob.status == "pending")
            )
            return result.rowcount == 1

    def stats(self, queue: str) -> QueueStats:
        now = self._clock()
        with self._session() as session:
            def count(*conditions: object) -> int:
                return int(
                    session.execute(
                        select(func.count()).select_from(QueuedJob).where(QueuedJob.queue == queue, *conditions)  # type: ignore[arg-type]
                    ).scalar_one()
                )

            return QueueStats(
                ready=count(QueuedJob.status == "pending", QueuedJob.available_at <= now),
                delayed=count(QueuedJob.status == "pending", QueuedJob.available_at > now),
                reserved=count(QueuedJob.status == "reserved"),
            )

    def peek(self, queue: str, limit: int = 20) -> list[JobRecord]:
        with self._session() as session:
            rows = session.execute(
                select(QueuedJob)
                .where(QueuedJob.queue == queue, QueuedJob.status == "pending")
                .order_by(QueuedJob.priority.desc(), QueuedJob.available_at, QueuedJob.created_at)
                .limit(limit)
            ).scalars()
            return [_to_record(r) for r in rows]

    # -- failed jobs -------------------------------------------------------------------------------
    def failed(self, limit: int = 100) -> list[FailedRecord]:
        with self._session() as session:
            rows = session.execute(
                select(FailedJob).order_by(FailedJob.failed_at.desc()).limit(limit)
            ).scalars()
            return [_to_failed(r) for r in rows]

    def get_failed(self, job_id: str) -> FailedRecord | None:
        with self._session() as session:
            row = session.get(FailedJob, job_id)
            return _to_failed(row) if row else None

    def requeue_failed(self, job_id: str, *, available_at: datetime) -> bool:
        with self._session() as session:  # insert + delete atomically; any error keeps the failed row
            row = session.get(FailedJob, job_id)
            if row is None:
                return False
            envelope = decode_envelope(row.payload)
            session.add(
                QueuedJob(
                    id=row.id, queue=row.queue, name=row.name, payload=row.payload, status="pending",
                    attempts=0, priority=envelope.priority, timeout=envelope.timeout,
                    available_at=available_at, created_at=self._clock(),
                )
            )
            session.delete(row)
            return True

    def forget_failed(self, job_id: str) -> bool:
        with self._session() as session:
            return session.execute(delete(FailedJob).where(FailedJob.id == job_id)).rowcount == 1

    def flush_failed(self) -> int:
        with self._session() as session:
            return int(session.execute(delete(FailedJob)).rowcount or 0)

    def count_failed(self) -> int:
        with self._session() as session:
            return int(session.execute(select(func.count()).select_from(FailedJob)).scalar_one())

    # -- lifecycle ---------------------------------------------------------------------------------
    def ping(self) -> None:
        with self._session() as session:
            session.execute(select(func.count()).select_from(QueuedJob).where(QueuedJob.id == ""))

    def close(self) -> None:
        return None  # sessions are per-operation; the engine belongs to the database provider
