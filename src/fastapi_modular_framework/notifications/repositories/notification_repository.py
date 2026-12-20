"""SQLAlchemy queries for stored notifications.

Every read/update/delete is **scoped to the owner** (``notifiable_type`` + ``notifiable_id``):
knowing a notification id is not enough to read or change someone else's notification.
All timestamps are timezone-aware UTC.
"""

from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.notifications.models.notification import NotificationRecord
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError


def _now() -> datetime:
    return datetime.now(timezone.utc)


class NotificationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _owned(self, owner_type: str, owner_id: str) -> tuple[object, object]:
        return NotificationRecord.notifiable_type == owner_type, NotificationRecord.notifiable_id == owner_id

    def create(
        self, *, id: str, notifiable_type: str, notifiable_id: str, type: str, data: str,
        created_at: datetime | None = None, commit: bool = True,
    ) -> tuple[NotificationRecord, bool]:
        """Insert; returns ``(record, created)``. A repeated ``id`` (queue retry) is a no-op: ``created=False``."""
        existing = self.db.get(NotificationRecord, id)
        if existing is not None:
            return existing, False
        record = NotificationRecord(
            id=id, notifiable_type=notifiable_type, notifiable_id=notifiable_id, type=type, data=data,
            created_at=created_at or _now(),
        )
        try:
            self.db.add(record)
            self.db.commit() if commit else self.db.flush()
        except IntegrityError:
            self.db.rollback()  # lost a race with a concurrent retry of the same notification
            existing = self.db.get(NotificationRecord, id)
            if existing is None:
                raise DatabaseOperationError("Could not store the notification.") from None
            return existing, False
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Could not store the notification.") from exc
        return record, True

    def list(
        self, owner_type: str, owner_id: str, *, unread_only: bool = False, type: str | None = None,
        offset: int = 0, limit: int = 20,
    ) -> list[NotificationRecord]:
        statement = select(NotificationRecord).where(*self._owned(owner_type, owner_id))  # type: ignore[arg-type]
        if unread_only:
            statement = statement.where(NotificationRecord.read_at.is_(None))
        if type:
            statement = statement.where(NotificationRecord.type == type)
        statement = statement.order_by(NotificationRecord.created_at.desc(), NotificationRecord.id).offset(offset).limit(limit)
        return list(self._run(lambda: self.db.scalars(statement).all()))

    def count(self, owner_type: str, owner_id: str, *, unread_only: bool = False, type: str | None = None) -> int:
        statement = select(func.count()).select_from(NotificationRecord).where(*self._owned(owner_type, owner_id))  # type: ignore[arg-type]
        if unread_only:
            statement = statement.where(NotificationRecord.read_at.is_(None))
        if type:
            statement = statement.where(NotificationRecord.type == type)
        return int(self._run(lambda: self.db.scalar(statement)) or 0)

    def get(self, owner_type: str, owner_id: str, notification_id: str) -> NotificationRecord | None:
        statement = select(NotificationRecord).where(NotificationRecord.id == notification_id, *self._owned(owner_type, owner_id))  # type: ignore[arg-type]
        return self._run(lambda: self.db.scalars(statement).first())

    def mark_read(self, owner_type: str, owner_id: str, notification_id: str) -> bool:
        """Mark one as read (idempotent: already-read keeps its original ``read_at``). False if not found."""
        if self.get(owner_type, owner_id, notification_id) is None:
            return False
        self._write(
            update(NotificationRecord)
            .where(NotificationRecord.id == notification_id, NotificationRecord.read_at.is_(None), *self._owned(owner_type, owner_id))  # type: ignore[arg-type]
            .values(read_at=_now())
        )
        return True

    def mark_all_read(self, owner_type: str, owner_id: str, *, type: str | None = None) -> int:
        statement = update(NotificationRecord).where(NotificationRecord.read_at.is_(None), *self._owned(owner_type, owner_id))  # type: ignore[arg-type]
        if type:
            statement = statement.where(NotificationRecord.type == type)
        return self._write(statement.values(read_at=_now()))

    def delete(self, owner_type: str, owner_id: str, notification_id: str) -> bool:
        return bool(self._write(delete(NotificationRecord).where(NotificationRecord.id == notification_id, *self._owned(owner_type, owner_id))))  # type: ignore[arg-type]

    def _run(self, action):  # type: ignore[no-untyped-def]
        try:
            return action()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("A notification query failed.") from exc

    def _write(self, statement) -> int:  # type: ignore[no-untyped-def]
        try:
            result = self.db.execute(statement)
            self.db.commit()
            return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("A notification update failed.") from exc
