"""Runs one notification through its channels with **per-channel isolation**.

Each channel is attempted independently (in the order ``via()`` lists them), under its own
timeout. A failure becomes a structured :class:`ChannelResult` - the other channels still
run - and is never swallowed: the manager raises :class:`NotificationDeliveryError`
(carrying every result) unless the caller opted out. Only fixed/safe messages are recorded;
unexpected exceptions are reduced to their class name (details only at DEBUG log level).
"""

import asyncio
import logging
import time
from typing import Any

from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.exceptions import (
    DeliveryTimeoutError,
    InvalidNotificationError,
    NotificationException,
)
from fastapi_modular_framework.notifications.registry import ChannelRegistry, validate_channel_name
from fastapi_modular_framework.notifications.results import FAILED, SENT, ChannelResult

logger = logging.getLogger(__name__)


class NotificationDispatcher:
    def __init__(self, channels: ChannelRegistry, *, timeout: int = 15, default_channel: str = "database") -> None:
        self.channels = channels
        self.timeout = timeout
        self.default_channel = default_channel

    def channels_for(self, notification: Notification, notifiable: Any) -> list[str]:
        """The validated, de-duplicated channel names for this recipient."""
        wanted = notification.via(notifiable)
        names = [self.default_channel] if wanted is None else wanted
        if not isinstance(names, (list, tuple)) or not names:
            raise InvalidNotificationError(f"{type(notification).__name__}.via() must return a non-empty list of channel names.")
        unique: list[str] = []
        for name in names:
            validate_channel_name(name)
            if name not in unique:
                unique.append(name)
        return unique

    async def deliver(self, notification: Notification, notifiable: Any, channel: str, notification_id: str) -> ChannelResult:
        """Deliver on one channel; never raises for delivery problems (cancellation still propagates)."""
        began = time.monotonic()
        name = type(notification).resolved_name()
        try:
            instance = self.channels.get(channel)
            detail = await asyncio.wait_for(
                instance.send(notification, notifiable, notification_id=notification_id), self.timeout
            )
        except asyncio.TimeoutError:
            logger.error("Notification %s on channel %s timed out after %ss.", name, channel, self.timeout)
            return self._failed(channel, DeliveryTimeoutError(), began)
        except NotificationException as exc:
            logger.error("Notification %s on channel %s failed: %s", name, channel, type(exc).__name__)
            return self._failed(channel, exc, began)
        except Exception as exc:  # noqa: BLE001 - isolate every other channel from a misbehaving one
            logger.error("Notification %s on channel %s failed unexpectedly: %s", name, channel, type(exc).__name__)
            logger.debug("Notification %s channel %s traceback", name, channel, exc_info=True)
            return ChannelResult(
                channel, FAILED, error_class=type(exc).__name__, error="The channel failed unexpectedly.",
                duration_ms=self._ms(began),
            )
        return ChannelResult(channel, SENT, detail=detail or {}, duration_ms=self._ms(began))

    async def deliver_all(
        self, notification: Notification, notifiable: Any, channels: list[str], notification_id: str
    ) -> list[ChannelResult]:
        return [await self.deliver(notification, notifiable, channel, notification_id) for channel in channels]

    @staticmethod
    def _ms(began: float) -> int:
        return int((time.monotonic() - began) * 1000)

    def _failed(self, channel: str, exc: NotificationException, began: float) -> ChannelResult:
        return ChannelResult(channel, FAILED, error_class=type(exc).__name__, error=exc.message, duration_ms=self._ms(began))
