"""The notification manager: the one object applications use.

    await notifications.send(user, WelcomeNotification())
    await notifications.send_many(users, WelcomeNotification())
    await notifications.send(user, WelcomeNotification(), queue=True)   # one queue job per channel

* **Immediate** (default): every channel in ``via()`` is attempted, independently; the
  returned :class:`NotificationResult` lists each channel's outcome. If a channel failed a
  :class:`NotificationDeliveryError` (with the full result) is raised *after* all channels ran,
  unless ``raise_on_failure=False``.
* **Queued** (``queue=True``, or ``NOTIFICATION_QUEUE_ENABLED``): one job per channel is dispatched
  through the existing queue, so each channel retries (queue backoff) and fails independently.
  Only the registered notification *name*, its JSON-safe public attributes and the recipient's
  *type + id* are stored - never objects, addresses or credentials. A worker rebuilds everything
  from trusted registries. Delivery is **at-least-once**: a retried or duplicated job may deliver
  twice (the database channel is idempotent; mail/SMS/push are not).
* Everything belongs to the instance - there is no global state, so applications are isolated.
"""

import asyncio
from collections.abc import Callable, Iterable
import logging
from typing import Any, Protocol
import uuid

from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.contracts import Channel
from fastapi_modular_framework.notifications.dispatcher import NotificationDispatcher
from fastapi_modular_framework.notifications.exceptions import (
    InvalidNotificationError,
    InvalidRecipientError,
    NotificationConfigurationError,
    NotificationDeliveryError,
    NotificationException,
    RecipientNotFoundError,
)
from fastapi_modular_framework.notifications.payload import ensure_rebuildable, public_data
from fastapi_modular_framework.notifications.recipients import recipient_of
from fastapi_modular_framework.notifications.registry import ChannelRegistry, NotificationRegistry
from fastapi_modular_framework.notifications.results import FAILED, QUEUED, ChannelResult, NotificationResult

logger = logging.getLogger(__name__)

#: ``(id, resolve) -> notifiable | None``; ``resolve(Type)`` returns a scoped dependency (e.g. a Session).
NotifiableResolver = Callable[[str, Callable[[type], Any]], Any]


class QueueGateway(Protocol):
    async def dispatch(self, notification: str, data: dict[str, Any], notifiable_type: str, notifiable_id: str,
                       channel: str, notification_id: str, queue: str | None) -> None: ...


class NotificationManager:
    def __init__(
        self,
        registry: NotificationRegistry,
        channels: ChannelRegistry,
        dispatcher: NotificationDispatcher,
        *,
        container: Container | None = None,
        gateway: QueueGateway | None = None,
        queue_by_default: bool = False,
        max_payload_size: int = 65_536,
    ) -> None:
        self.registry = registry
        self.channels = channels
        self.dispatcher = dispatcher
        self.container = container
        self.gateway = gateway
        self.queue_by_default = queue_by_default
        self.max_payload_size = max_payload_size
        self._resolvers: dict[str, NotifiableResolver] = {}

    # -- registration -------------------------------------------------------------------
    def register(self, *notifications: type[Notification]) -> None:
        self.registry.register(*notifications)

    def register_channel(self, channel: Channel) -> None:
        self.channels.register(channel)

    def register_notifiable(self, notifiable_type: str, resolver: NotifiableResolver) -> None:
        """Teach the manager how a queue worker reloads a recipient of this type from its id."""
        self._resolvers[notifiable_type] = resolver

    def notifiable_types(self) -> tuple[str, ...]:
        return tuple(self._resolvers)

    # -- sending ------------------------------------------------------------------------
    async def send(
        self, notifiable: Any, notification: Notification, *, queue: bool | None = None, raise_on_failure: bool = True
    ) -> NotificationResult:
        result = await self._send_one(notifiable, notification, queue)
        if raise_on_failure and not result.ok:
            raise NotificationDeliveryError(result=result)
        return result

    async def send_many(
        self, notifiables: Iterable[Any], notification: Notification, *, queue: bool | None = None, raise_on_failure: bool = True
    ) -> list[NotificationResult]:
        """Send to every recipient; one recipient's failure never stops the others."""
        results = [await self._send_one(n, notification, queue) for n in notifiables]
        if raise_on_failure and any(not r.ok for r in results):
            raise NotificationDeliveryError(
                f"{sum(1 for r in results if not r.ok)} of {len(results)} recipients had a failed channel.", results=tuple(results)
            )
        return results

    async def _send_one(self, notifiable: Any, notification: Notification, queue: bool | None) -> NotificationResult:
        if not isinstance(notification, Notification):
            raise InvalidNotificationError("send() needs a Notification instance.")
        recipient = recipient_of(notifiable)
        name = type(notification).resolved_name()
        notification_id = str(uuid.uuid4())
        channels = self.dispatcher.channels_for(notification, notifiable)
        use_queue = self.queue_by_default if queue is None else queue
        if use_queue:
            results = await self._enqueue(notification, notifiable, channels, notification_id)
        else:
            results = await self.dispatcher.deliver_all(notification, notifiable, channels, notification_id)
        return NotificationResult(notification_id, name, recipient.key, tuple(results))

    # -- queued delivery: dispatching side -------------------------------------------------
    async def _enqueue(self, notification: Notification, notifiable: Any, channels: list[str], notification_id: str) -> list[ChannelResult]:
        if self.gateway is None:
            raise NotificationConfigurationError("Queued notifications need the queue: set QUEUE_ENABLED=true (or send with queue=False).")
        recipient = recipient_of(notifiable)
        if recipient.anonymous:
            raise InvalidRecipientError("Anonymous recipients cannot be queued (only stored recipients, by id).")
        if recipient.type not in self._resolvers:
            raise InvalidRecipientError(
                f"Recipients of type '{recipient.type}' cannot be queued: register a notifiable resolver for it "
                "(NotificationServiceProvider.NOTIFIABLES)."
            )
        name = self.registry.name_for(notification)  # must be a trusted, registered class
        data = public_data(notification)
        ensure_rebuildable(type(notification), data)
        from fastapi_modular_framework.notifications.payload import validate_payload

        validate_payload(data, max_bytes=self.max_payload_size, label="notification data")
        results: list[ChannelResult] = []
        for channel in channels:
            if not self.channels.has(channel):
                results.append(ChannelResult(channel, FAILED, error_class="UnknownChannelError", error=f"The '{channel}' channel is not registered."))
                continue
            try:
                await self.gateway.dispatch(name, data, recipient.type, recipient.id, channel, notification_id, type(notification).queue_name)
            except Exception as exc:  # noqa: BLE001 - one channel's dispatch failure must not stop the others
                logger.error("Notification %s could not be queued for channel %s: %s", name, channel, type(exc).__name__)
                results.append(ChannelResult(channel, FAILED, error_class=type(exc).__name__, error="The notification could not be queued."))
            else:
                results.append(ChannelResult(channel, QUEUED))
        return results

    # -- queued delivery: worker side -------------------------------------------------------
    async def deliver_queued(
        self, name: str, data: dict[str, Any], notifiable_type: str, notifiable_id: str, channel: str, notification_id: str
    ) -> ChannelResult:
        """Deliver one queued channel. Raises on failure so the queue retries it (at-least-once)."""
        from fastapi_modular_framework.queue.serializers import rebuild

        cls = self.registry.get(name)  # trusted registry only; unknown names fail the job
        resolver = self._resolvers.get(notifiable_type)
        if resolver is None or self.container is None:
            raise InvalidRecipientError(f"Recipients of type '{notifiable_type}' cannot be loaded in this application.")
        try:
            notification = rebuild(cls, data)
        except ValueError as exc:
            raise InvalidNotificationError(f"{cls.__name__} could not be rebuilt from its queued data.") from exc
        container = self.container
        with container.create_scope() as scope:
            notifiable = await asyncio.to_thread(resolver, notifiable_id, lambda token: container.resolve(token, scope=scope))
            if notifiable is None:
                raise RecipientNotFoundError()
            result = await self.dispatcher.deliver(notification, notifiable, channel, notification_id)
        if result.failed:
            raise NotificationDeliveryError(
                f"Channel '{channel}' failed ({result.error_class}): {result.error}",
                result=NotificationResult(notification_id, name, f"{notifiable_type}:{notifiable_id}", (result,)),
            )
        return result

    # -- inspection ---------------------------------------------------------------------
    async def check(self) -> list[tuple[str, bool, str]]:
        """Run every channel's own check (may connect): ``[(channel, ok, message)]``."""
        out: list[tuple[str, bool, str]] = []
        for channel in self.channels.all():
            try:
                await asyncio.wait_for(asyncio.to_thread(channel.check), self.dispatcher.timeout)
                out.append((channel.name, True, "OK"))
            except asyncio.TimeoutError:
                out.append((channel.name, False, "timed out"))
            except NotificationException as exc:
                out.append((channel.name, False, exc.message))
            except Exception as exc:  # noqa: BLE001
                out.append((channel.name, False, type(exc).__name__))
        return out

    def close(self) -> None:
        self.channels.close()


