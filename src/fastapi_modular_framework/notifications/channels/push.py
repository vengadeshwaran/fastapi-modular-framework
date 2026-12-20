"""The ``push`` channel: one message to every device token of the recipient."""

from typing import Any

from fastapi_modular_framework.notifications.contracts import Channel, PushDriver
from fastapi_modular_framework.notifications.exceptions import ChannelDeliveryError, InvalidRecipientError
from fastapi_modular_framework.notifications.messages import PushMessage, normalize_device_tokens
from fastapi_modular_framework.notifications.recipients import route_for


class PushChannel(Channel):
    name = "push"

    def __init__(self, driver: PushDriver) -> None:
        self.driver = driver

    async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
        raw = route_for(notifiable, "push")
        if not raw:
            raise InvalidRecipientError("The recipient has no device tokens.")
        tokens = normalize_device_tokens(raw)
        message = PushMessage.from_value(notification.message_for("push", notifiable))
        delivery = await self.driver.send(tokens, message)
        if delivery.success == 0:
            raise ChannelDeliveryError("The push provider rejected every device.")
        return {"devices": len(tokens), "success": delivery.success, "failure": delivery.failure, "invalid_tokens": len(delivery.invalid_tokens)}

    def check(self) -> None:
        self.driver.check()

    def close(self) -> None:
        self.driver.close()
