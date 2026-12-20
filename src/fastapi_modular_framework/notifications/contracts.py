"""Contracts: what a channel and each provider driver must implement.

Adding a provider (Twilio, SES, OneSignal ...) means implementing one of the driver
ABCs below and registering a factory in your provider - the notification core never changes.
Drivers are async; blocking SDKs should run in ``asyncio.to_thread``. Drivers must raise
:class:`~fastapi_modular_framework.notifications.exceptions.ChannelDeliveryError` (or a subclass) with a safe,
fixed message on failure - never include credentials, addresses or message bodies.
"""

import abc
from dataclasses import dataclass, field
from typing import Any, ClassVar

from fastapi_modular_framework.notifications.messages import MailMessage, PushMessage, SmsMessage


class Channel(abc.ABC):
    """A delivery channel (``database``, ``mail``, ``sms``, ``push`` or your own)."""

    name: ClassVar[str] = "abstract"

    @abc.abstractmethod
    async def send(self, notification: Any, notifiable: Any, *, notification_id: str) -> dict[str, Any]:
        """Deliver once. Returns small non-sensitive detail (counts, ids); raises on failure."""

    def check(self) -> None:
        """Raise if the channel cannot work (configuration / connectivity); default: fine."""

    def close(self) -> None:
        """Release resources (idempotent)."""


class MailDriver(abc.ABC):
    name: ClassVar[str] = "abstract"

    @abc.abstractmethod
    async def send(self, to: str, message: MailMessage) -> None:
        """Send one validated message to one recipient (``message.cc``/``bcc`` included)."""

    def check(self) -> None:
        """Verify configuration/connectivity (may connect); raise ChannelDeliveryError."""

    def close(self) -> None: ...


class SmsDriver(abc.ABC):
    name: ClassVar[str] = "abstract"

    @abc.abstractmethod
    async def send(self, message: SmsMessage) -> dict[str, Any]:
        """Send one validated SMS; may return ``{"id": provider_message_id}``."""

    def check(self) -> None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class PushDelivery:
    success: int
    failure: int
    invalid_tokens: tuple[str, ...] = field(default=(), repr=False)  # tokens the provider says to remove (never logged)


class PushDriver(abc.ABC):
    name: ClassVar[str] = "abstract"

    @abc.abstractmethod
    async def send(self, tokens: list[str], message: PushMessage) -> PushDelivery:
        """Send to several devices; per-device failures are reported, not raised."""

    def check(self) -> None: ...

    def close(self) -> None: ...
