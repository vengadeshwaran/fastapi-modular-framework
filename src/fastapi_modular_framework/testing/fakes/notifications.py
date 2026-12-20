"""FakeNotificationManager: records notifications, delivers nothing.

No mail, SMS or push driver is ever created or called, so no SMTP/Firebase/Twilio configuration or
credentials are needed. It *is* a :class:`NotificationManager`, so ``send``/``send_many`` have the same
signatures, the same validation of the notification and recipient, and raise
:class:`NotificationDeliveryError` when a simulated channel failure occurs (unless ``raise_on_failure=False``).

    notifications = FakeNotificationManager()
    await notifications.send(user, WelcomeNotification())
    notifications.assert_sent(WelcomeNotification)
    notifications.assert_sent_to(user_id=1)

    notifications.fail_channel("mail", error="SMTP down")     # simulate a channel failure
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
import uuid

from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.dispatcher import NotificationDispatcher
from fastapi_modular_framework.notifications.exceptions import InvalidNotificationError, NotificationDeliveryError
from fastapi_modular_framework.notifications.manager import NotificationManager
from fastapi_modular_framework.notifications.recipients import Recipient, recipient_of
from fastapi_modular_framework.notifications.registry import ChannelRegistry, NotificationRegistry
from fastapi_modular_framework.notifications.results import FAILED, QUEUED, SENT, ChannelResult, NotificationResult
from fastapi_modular_framework.testing.exceptions import FakeAssertionError

DEFAULT_CHANNEL = "database"


@dataclass(frozen=True)
class SentNotification:
    notification: Notification
    notifiable: Any
    recipient: Recipient
    channels: tuple[str, ...]
    result: NotificationResult
    queued: bool

    @property
    def name(self) -> str:
        return type(self.notification).resolved_name()


class FakeNotificationManager(NotificationManager):
    def __init__(self, *, default_channel: str = DEFAULT_CHANNEL, container: Container | None = None) -> None:
        channels = ChannelRegistry()
        super().__init__(NotificationRegistry(), channels, NotificationDispatcher(channels, default_channel=default_channel), container=container)
        self.default_channel = default_channel
        self.sent: list[SentNotification] = []
        self._failures: dict[str, tuple[str, str]] = {}

    # -- simulation ----------------------------------------------------------------------------------
    def fail_channel(self, channel: str, *, error: str = "Simulated delivery failure", error_class: str = "SimulatedFailure") -> None:
        """Every delivery on ``channel`` now fails (the result carries ``error``; nothing is raised from the channel)."""
        self._failures[channel] = (error_class, error)

    def restore_channel(self, channel: str | None = None) -> None:
        if channel is None:
            self._failures.clear()
        else:
            self._failures.pop(channel, None)

    # -- sending (no delivery) ----------------------------------------------------------------------------
    async def _send_one(self, notifiable: Any, notification: Notification, queue: bool | None) -> NotificationResult:
        if not isinstance(notification, Notification):
            raise InvalidNotificationError("send() needs a Notification instance.")
        recipient = recipient_of(notifiable)
        channels = tuple(notification.via(notifiable) or [self.default_channel])
        use_queue = self.queue_by_default if queue is None else queue
        results: list[ChannelResult] = []
        for channel in channels:
            if channel in self._failures:
                kind, message = self._failures[channel]
                results.append(ChannelResult(channel, FAILED, error_class=kind, error=message))
            else:
                results.append(ChannelResult(channel, QUEUED if use_queue else SENT))
        result = NotificationResult(str(uuid.uuid4()), type(notification).resolved_name(), recipient.key, tuple(results))
        self.sent.append(SentNotification(notification, notifiable, recipient, channels, result, bool(use_queue)))
        return result

    async def check(self) -> list[tuple[str, bool, str]]:
        return []

    # -- inspection ---------------------------------------------------------------------------------------------
    def of(self, notification_class: type[Notification]) -> list[SentNotification]:
        return [s for s in self.sent if isinstance(s.notification, notification_class)]

    def recipients(self, notification_class: type[Notification] | None = None) -> list[str]:
        items = self.sent if notification_class is None else self.of(notification_class)
        return [s.recipient.key for s in items]

    def channels_used(self, notification_class: type[Notification] | None = None) -> list[str]:
        items = self.sent if notification_class is None else self.of(notification_class)
        return [c for s in items for c in s.channels]

    # -- assertions -------------------------------------------------------------------------------------------------
    def assert_sent(
        self, notification_class: type[Notification], *, times: int | None = None,
        channel: str | None = None, where: Callable[[SentNotification], bool] | None = None,
    ) -> None:
        matches = [
            s for s in self.of(notification_class)
            if (channel is None or channel in s.channels) and (where is None or where(s))
        ]
        if not matches:
            raise FakeAssertionError(f"Expected {notification_class.__name__} to be sent; sent: {self._names()}")
        if times is not None and len(matches) != times:
            raise FakeAssertionError(f"Expected {notification_class.__name__} {times} time(s), got {len(matches)}")

    def assert_not_sent(self, notification_class: type[Notification]) -> None:
        if self.of(notification_class):
            raise FakeAssertionError(f"Expected {notification_class.__name__} not to be sent, but it was {len(self.of(notification_class))} time(s)")

    def assert_sent_to(self, *, user_id: int | str | None = None, notifiable_type: str = "user", notification: type[Notification] | None = None) -> None:
        wanted = f"{notifiable_type}:{user_id}"
        keys = self.recipients(notification)
        if wanted not in keys:
            raise FakeAssertionError(f"Expected a notification to {wanted}; recipients: {keys}")

    def assert_count(self, count: int) -> None:
        if len(self.sent) != count:
            raise FakeAssertionError(f"Expected {count} notification(s), got {len(self.sent)}: {self._names()}")

    def assert_nothing_sent(self) -> None:
        self.assert_count(0)

    def _names(self) -> list[str]:
        return [s.name for s in self.sent]

    def clear(self) -> None:
        self.sent.clear()

