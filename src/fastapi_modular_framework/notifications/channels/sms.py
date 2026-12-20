"""The ``sms`` channel: validates the number (E.164) and length, then calls an SmsDriver."""

from typing import Any

from fastapi_modular_framework.notifications.contracts import Channel, SmsDriver
from fastapi_modular_framework.notifications.exceptions import InvalidRecipientError
from fastapi_modular_framework.notifications.messages import SmsMessage
from fastapi_modular_framework.notifications.recipients import route_for


class SmsChannel(Channel):
    name = "sms"

    def __init__(self, driver: SmsDriver, *, max_length: int = 1600) -> None:
        self.driver = driver
        self._max_length = max_length

    async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
        number = route_for(notifiable, "sms")
        if not number:
            raise InvalidRecipientError("The recipient has no phone number.")
        message = SmsMessage.from_value(notification.message_for("sms", notifiable), to=number, max_length=self._max_length)
        detail = await self.driver.send(message)
        safe = {k: v for k, v in (detail or {}).items() if k == "id" and isinstance(v, str)}
        return {"length": len(message.body), **safe}

    def check(self) -> None:
        self.driver.check()

    def close(self) -> None:
        self.driver.close()
