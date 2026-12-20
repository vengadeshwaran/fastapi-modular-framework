"""The ``mail`` channel: validates the message, renders templates and hands it to a MailDriver.

Delivery itself (SMTP, an API provider...) lives in the driver, keeping the channel and
the manager independent of any provider.
"""

from dataclasses import replace
from typing import Any

from fastapi_modular_framework.notifications.contracts import Channel, MailDriver
from fastapi_modular_framework.notifications.exceptions import AttachmentError, InvalidRecipientError
from fastapi_modular_framework.notifications.messages import MailMessage, validate_email_address
from fastapi_modular_framework.notifications.recipients import route_for
from fastapi_modular_framework.notifications.templates import TemplateRenderer


class MailChannel(Channel):
    name = "mail"

    def __init__(self, driver: MailDriver, *, renderer: TemplateRenderer | None = None, max_attachment_size: int = 5_242_880) -> None:
        self.driver = driver
        self._renderer = renderer
        self._max_attachment = max_attachment_size

    async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
        route = route_for(notifiable, "mail")
        if not route:
            raise InvalidRecipientError("The recipient has no email address.")
        address = validate_email_address(route)
        message = MailMessage.from_value(notification.message_for("mail", notifiable))
        message = self._render(message)
        total = sum(len(a.content) for a in message.attachments)
        if total > self._max_attachment:
            raise AttachmentError(f"The attachments total {total} bytes; the limit is {self._max_attachment}.")
        await self.driver.send(address, message)
        return {"recipients": 1 + len(message.cc) + len(message.bcc), "attachments": len(message.attachments)}

    def _render(self, message: MailMessage) -> MailMessage:
        if message.template is None:
            return message
        if self._renderer is None:
            raise InvalidRecipientError("Templates are not available.")  # pragma: no cover - the provider always sets a renderer
        rendered = self._renderer.render(message.template, message.context)
        return replace(
            message,
            body=message.body or rendered.text or "",
            html=message.html if message.html is not None else rendered.html,
            template=None,
            context={},
        ).validated()

    def check(self) -> None:
        self.driver.check()

    def close(self) -> None:
        self.driver.close()
