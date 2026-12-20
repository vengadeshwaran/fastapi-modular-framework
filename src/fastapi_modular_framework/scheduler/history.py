"""Execution history: what happened to each scheduled occurrence.

Records contain the task name, times, status, a failure *category* and a sanitized
one-line summary - never task arguments, tracebacks or credentials. A history
failure is logged and never stops a task from running.

``queued`` rows mean "the job was handed to the queue", **not** that it ran: the
real outcome of a queued task is in the queue's own tables (``failed_jobs``) and logs.
"""

import abc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import uuid

from sqlalchemy import delete, select
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.framework.sanitize import sanitize_message
from fastapi_modular_framework.scheduler.exceptions import HistoryError
from fastapi_modular_framework.scheduler.locks import as_utc, utcnow

SUCCESS = "success"
FAILED = "failed"
SKIPPED = "skipped"
LOCK_CONFLICT = "lock_conflict"
QUEUED = "queued"
STATUSES = (SUCCESS, FAILED, SKIPPED, LOCK_CONFLICT, QUEUED)

# failure categories
EXCEPTION = "exception"
TIMEOUT = "timeout"
DISPATCH = "dispatch"
LOCK_ERROR = "lock_error"
OVERLAP = "overlap"
FAIL_FAST = "fail_fast"
CANCELLED = "cancelled"

MAX_LIMIT = 1000


@dataclass(frozen=True)
class RunRecord:
    task_name: str
    scheduled_for: datetime
    started_at: datetime
    status: str
    mode: str
    worker_id: str
    finished_at: datetime | None = None
    duration_ms: int | None = None
    failure_category: str | None = None
    error_summary: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


def summarize(exc: BaseException) -> str:
    """``ExceptionClass: sanitized first line`` (no traceback, no arguments)."""
    message = sanitize_message(str(exc))
    return f"{type(exc).__name__}: {message}" if message else type(exc).__name__


class HistoryStore(abc.ABC):
    @abc.abstractmethod
    def record(self, run: RunRecord) -> None: ...

    @abc.abstractmethod
    def recent(self, *, task: str | None = None, status: str | None = None, limit: int = 20) -> list[RunRecord]:
        """Newest first."""

    @abc.abstractmethod
    def prune(self, older_than: datetime) -> int:
        """Delete records that started before ``older_than``; returns the count."""

    @abc.abstractmethod
    def count(self) -> int: ...

    def ping(self) -> None:  # pragma: no cover - default
        return None

    def close(self) -> None:  # pragma: no cover - default
        return None


class NullHistory(HistoryStore):
    """Used when ``SCHEDULER_HISTORY_ENABLED=false``: records nothing."""

    def record(self, run: RunRecord) -> None:
        return None

    def recent(self, *, task: str | None = None, status: str | None = None, limit: int = 20) -> list[RunRecord]:
        return []

    def prune(self, older_than: datetime) -> int:
        return 0

    def count(self) -> int:
        return 0


class MemoryHistory(HistoryStore):
    """Bounded in-process history (tests, single-process use)."""

    def __init__(self, max_items: int = 1000) -> None:
        self._items: list[RunRecord] = []
        self._max = max_items

    def record(self, run: RunRecord) -> None:
        self._items.append(run)
        del self._items[: -self._max]

    def recent(self, *, task: str | None = None, status: str | None = None, limit: int = 20) -> list[RunRecord]:
        found = [r for r in reversed(self._items) if (task is None or r.task_name == task) and (status is None or r.status == status)]
        return found[: _clamp(limit)]

    def prune(self, older_than: datetime) -> int:
        before = len(self._items)
        self._items = [r for r in self._items if as_utc(r.started_at) >= older_than]
        return before - len(self._items)

    def count(self) -> int:
        return len(self._items)


def _clamp(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


class DatabaseHistory(HistoryStore):
    """History in the ``scheduler_runs`` table."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._factory = session_factory

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = self._factory()
        try:
            yield session
            session.commit()
        except Exception as exc:
            session.rollback()
            if isinstance(exc, OperationalError) or (isinstance(exc, DBAPIError) and exc.connection_invalidated):
                raise HistoryError("Could not reach the database for scheduler history.") from exc
            if isinstance(exc, SQLAlchemyError):
                raise HistoryError("A scheduler history operation failed.") from exc
            raise
        finally:
            session.close()

    def record(self, run: RunRecord) -> None:
        from fastapi_modular_framework.scheduler.models.scheduler_run import SchedulerRun

        with self._session() as session:
            session.add(
                SchedulerRun(
                    id=run.id, task_name=run.task_name, scheduled_for=run.scheduled_for, started_at=run.started_at,
                    finished_at=run.finished_at, duration_ms=run.duration_ms, status=run.status,
                    failure_category=run.failure_category, error_summary=run.error_summary,
                    mode=run.mode, worker_id=run.worker_id,
                )
            )

    def recent(self, *, task: str | None = None, status: str | None = None, limit: int = 20) -> list[RunRecord]:
        from fastapi_modular_framework.scheduler.models.scheduler_run import SchedulerRun

        statement = select(SchedulerRun).order_by(SchedulerRun.started_at.desc(), SchedulerRun.id).limit(_clamp(limit))
        if task:
            statement = statement.where(SchedulerRun.task_name == task)
        if status:
            statement = statement.where(SchedulerRun.status == status)
        with self._session() as session:
            return [_to_record(row) for row in session.scalars(statement)]

    def prune(self, older_than: datetime) -> int:
        from fastapi_modular_framework.scheduler.models.scheduler_run import SchedulerRun

        with self._session() as session:
            return int(session.execute(delete(SchedulerRun).where(SchedulerRun.started_at < older_than)).rowcount or 0)

    def count(self) -> int:
        from sqlalchemy import func

        from fastapi_modular_framework.scheduler.models.scheduler_run import SchedulerRun

        with self._session() as session:
            return int(session.scalar(select(func.count()).select_from(SchedulerRun)) or 0)

    def ping(self) -> None:
        self.count()


def _to_record(row: object) -> RunRecord:
    return RunRecord(
        id=row.id, task_name=row.task_name, scheduled_for=as_utc(row.scheduled_for),  # type: ignore[attr-defined]
        started_at=as_utc(row.started_at), finished_at=as_utc(row.finished_at) if row.finished_at else None,  # type: ignore[attr-defined]
        duration_ms=row.duration_ms, status=row.status, failure_category=row.failure_category,  # type: ignore[attr-defined]
        error_summary=row.error_summary, mode=row.mode, worker_id=row.worker_id,  # type: ignore[attr-defined]
    )


def retention_cutoff(days: int, now: datetime | None = None) -> datetime:
    return (now or utcnow()) - timedelta(days=days)


def create_history(settings: object, session_factory: Callable[[], Session] | None) -> HistoryStore:
    if not getattr(settings, "SCHEDULER_HISTORY_ENABLED"):
        return NullHistory()
    if session_factory is None:
        raise HistoryError("Scheduler history needs a database session factory.")
    return DatabaseHistory(session_factory)


__all__ = [
    "DatabaseHistory", "HistoryStore", "MemoryHistory", "NullHistory", "RunRecord", "STATUSES",
    "create_history", "retention_cutoff", "summarize",
]
