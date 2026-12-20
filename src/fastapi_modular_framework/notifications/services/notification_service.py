"""Business logic for stored notifications (list, read, mark read, delete).

Typical use in an endpoint, with the request's own session::

    service = NotificationService(NotificationRepository(session))
    page = service.list_for(current_user, unread_only=True, page=1, per_page=20)
"""

from datetime import datetime, timezone
import json
from typing import Any

from fastapi_modular_framework.notifications.exceptions import InvalidNotificationError
from fastapi_modular_framework.notifications.recipients import recipient_of
from fastapi_modular_framework.notifications.repositories.notification_repository import NotificationRepository
from fastapi_modular_framework.notifications.schemas.notification import NotificationPage, NotificationRead

MAX_PER_PAGE = 100


def _utc(value: datetime | None) -> datetime | None:
    """Timestamps are stored in UTC; SQLite returns them naive, so make them aware again."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _read(record: Any) -> NotificationRead:
    return NotificationRead(
        id=record.id, type=record.type, data=json.loads(record.data), read_at=_utc(record.read_at), created_at=_utc(record.created_at)
    )


class NotificationService:
    def __init__(self, repository: NotificationRepository) -> None:
        self.repository = repository

    @staticmethod
    def _owner(notifiable: Any) -> tuple[str, str]:
        recipient = recipient_of(notifiable)
        if recipient.anonymous:
            raise InvalidNotificationError("Anonymous recipients have no stored notifications.")
        return recipient.type, recipient.id

    def list_for(
        self, notifiable: Any, *, unread_only: bool = False, type: str | None = None, page: int = 1, per_page: int = 20
    ) -> NotificationPage:
        if page < 1 or not 1 <= per_page <= MAX_PER_PAGE:
            raise InvalidNotificationError(f"page must be >= 1 and per_page between 1 and {MAX_PER_PAGE}.")
        owner = self._owner(notifiable)
        records = self.repository.list(*owner, unread_only=unread_only, type=type, offset=(page - 1) * per_page, limit=per_page)
        return NotificationPage(
            items=[_read(r) for r in records],
            total=self.repository.count(*owner, unread_only=unread_only, type=type),
            unread=self.repository.count(*owner, unread_only=True, type=type),
            page=page,
            per_page=per_page,
        )

    def unread_count(self, notifiable: Any) -> int:
        return self.repository.count(*self._owner(notifiable), unread_only=True)

    def get(self, notifiable: Any, notification_id: str) -> NotificationRead | None:
        record = self.repository.get(*self._owner(notifiable), notification_id)
        return _read(record) if record else None

    def mark_as_read(self, notifiable: Any, notification_id: str) -> bool:
        return self.repository.mark_read(*self._owner(notifiable), notification_id)

    def mark_all_as_read(self, notifiable: Any, *, type: str | None = None) -> int:
        return self.repository.mark_all_read(*self._owner(notifiable), type=type)

    def delete(self, notifiable: Any, notification_id: str) -> bool:
        return self.repository.delete(*self._owner(notifiable), notification_id)


