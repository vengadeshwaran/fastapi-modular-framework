"""The ``database`` channel: stores the notification for in-app display (bell icon, inbox).

The payload comes from ``to_database()`` (a dict). It is validated (JSON types, no
credential-looking keys, size limit) before it is stored, and only the recipient's type and
id are saved - never an email or phone number. The notification id is the primary key, so a
retried queue job cannot create a duplicate row.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from fastapi_modular_framework.notifications.contracts import Channel
from fastapi_modular_framework.notifications.exceptions import ChannelDeliveryError, InvalidRecipientError
from fastapi_modular_framework.notifications.payload import validate_payload
from fastapi_modular_framework.notifications.recipients import recipient_of
from fastapi_modular_framework.notifications.repositories.notification_repository import NotificationRepository
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError


class DatabaseChannel(Channel):
    name = "database"

    def __init__(self, session_factory: Callable[[], Session], *, max_payload_size: int = 65_536) -> None:
        self._factory = session_factory
        self._max = max_payload_size

    async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
        recipient = recipient_of(notifiable)
        if recipient.anonymous:
            raise InvalidRecipientError("The database channel needs a stored recipient, not an anonymous one.")
        data = validate_payload(notification.message_for("database", notifiable), max_bytes=self._max, label="database payload")
        kind = type(notification).resolved_name()
        try:
            created = await asyncio.to_thread(self._store, notification_id, recipient.type, recipient.id, kind, data)
        except DatabaseOperationError:
            raise ChannelDeliveryError("The notification could not be stored in the database.") from None
        except Exception as exc:  # noqa: BLE001 - connection problems etc.
            raise ChannelDeliveryError("The notification could not be stored in the database.") from exc
        return {"created": created}

    def _store(self, notification_id: str, owner_type: str, owner_id: str, kind: str, data: str) -> bool:
        session = self._factory()
        try:
            _, created = NotificationRepository(session).create(
                id=notification_id, notifiable_type=owner_type, notifiable_id=owner_id, type=kind, data=data
            )
            return created
        finally:
            session.close()

    def check(self) -> None:
        from sqlalchemy import select

        from fastapi_modular_framework.notifications.models.notification import NotificationRecord

        session = self._factory()
        try:
            session.execute(select(NotificationRecord.id).limit(1))
        except Exception as exc:  # noqa: BLE001
            raise ChannelDeliveryError("The notifications table is not reachable (did you run 'python manage.py migrate'?).") from exc
        finally:
            session.close()
