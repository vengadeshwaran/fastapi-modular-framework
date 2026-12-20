"""Database lock backend (SQLAlchemy 2.0; PostgreSQL and SQLite).

Atomicity comes from two single statements, never read-then-write:

1. ``UPDATE ... SET owner=:token WHERE key=:k AND expires_at <= :now`` takes an
   *expired* lock (the row lock makes concurrent takers serialize; the loser re-checks
   the predicate and updates nothing);
2. if no row matched, ``INSERT`` the key (the primary key makes one inserter win;
   the others get an integrity error and report "held").

Release/renew only match ``owner = :token``, so a worker can never touch another
worker's lock. Time comes from the application clock (UTC), so hosts should run NTP;
see the README for the clock-skew note.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import delete, update
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.scheduler.exceptions import LockError
from fastapi_modular_framework.scheduler.locks import Clock, LockBackend, LockLease, expiry, new_token, utcnow
from fastapi_modular_framework.scheduler.models.scheduler_lock import SchedulerLock


class DatabaseLockBackend(LockBackend):
    name = "database"

    def __init__(self, session_factory: Callable[[], Session], *, clock: Clock = utcnow) -> None:
        self._factory = session_factory
        self._clock = clock

    @contextmanager
    def _session(self) -> Iterator[Session]:
        session = self._factory()
        try:
            yield session
            session.commit()
        except Exception as exc:
            session.rollback()
            if isinstance(exc, OperationalError) or (isinstance(exc, DBAPIError) and exc.connection_invalidated):
                raise LockError("Could not reach the database for scheduler locks.") from exc
            if isinstance(exc, SQLAlchemyError):
                raise LockError("A database lock operation failed.") from exc
            raise
        finally:
            session.close()

    def acquire(self, key: str, ttl: float) -> LockLease | None:
        now: datetime = self._clock()
        token = new_token()
        until = expiry(now, ttl)
        with self._session() as session:
            taken = session.execute(
                update(SchedulerLock)
                .where(SchedulerLock.key == key, SchedulerLock.expires_at <= now)
                .values(owner=token, expires_at=until)
            ).rowcount
            if taken:
                return LockLease(key, token)
            try:
                with session.begin_nested():  # a savepoint: a lost insert race must not poison the transaction
                    session.add(SchedulerLock(key=key, owner=token, expires_at=until))
                    session.flush()
            except IntegrityError:
                return None  # somebody else holds a live lock (or won the insert race)
            return LockLease(key, token)

    def renew(self, lease: LockLease, ttl: float) -> bool:
        with self._session() as session:
            changed = session.execute(
                update(SchedulerLock)
                .where(SchedulerLock.key == lease.key, SchedulerLock.owner == lease.token)
                .values(expires_at=expiry(self._clock(), ttl))
            ).rowcount
            return bool(changed)

    def release(self, lease: LockLease) -> bool:
        with self._session() as session:
            deleted = session.execute(
                delete(SchedulerLock).where(SchedulerLock.key == lease.key, SchedulerLock.owner == lease.token)
            ).rowcount
            return bool(deleted)

    def clear(self, prefix: str = "") -> int:
        with self._session() as session:
            statement = delete(SchedulerLock)
            if prefix:
                escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                statement = statement.where(SchedulerLock.key.like(f"{escaped}%", escape="\\"))
            return int(session.execute(statement).rowcount or 0)

    def purge(self) -> int:
        with self._session() as session:
            return int(session.execute(delete(SchedulerLock).where(SchedulerLock.expires_at <= self._clock())).rowcount or 0)

    def ping(self) -> None:
        from sqlalchemy import select

        with self._session() as session:
            session.execute(select(SchedulerLock.key).limit(1))
