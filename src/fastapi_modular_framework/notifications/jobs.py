"""Queued notification delivery: one :class:`SendNotificationJob` per channel.

Reuses the existing queue (QueueManager, JobRegistry, drivers, workers, retry/backoff); there
is no second queue. The payload holds only the registered notification name, its JSON-safe
public attributes, the recipient's type and id, the channel and the notification id - never
objects, addresses, tokens or credentials. A worker rebuilds the notification from the trusted
registry and reloads the recipient by id.

At-least-once: a retry (or a crash after sending but before the job completed) can deliver
twice. The ``database`` channel is idempotent (the notification id is the row id); mail, SMS and
push are not - write ``to_*`` so that an occasional duplicate is acceptable.
"""

from typing import Any

from fastapi_modular_framework.notifications.manager import NotificationManager
from fastapi_modular_framework.queue.exceptions import DuplicateJobError
from fastapi_modular_framework.queue.job import Job
from fastapi_modular_framework.queue.manager import QueueManager


class SendNotificationJob(Job):
    job_name = "notifications.deliver"

    def __init__(self, notification: str, data: dict[str, Any], notifiable_type: str, notifiable_id: str,
                 channel: str, notification_id: str) -> None:
        self.notification = notification
        self.data = data
        self.notifiable_type = notifiable_type
        self.notifiable_id = notifiable_id
        self.channel = channel
        self.notification_id = notification_id

    async def handle(self, manager: NotificationManager) -> None:
        await manager.deliver_queued(
            self.notification, self.data, self.notifiable_type, self.notifiable_id, self.channel, self.notification_id
        )


class QueueNotificationGateway:
    """Implements the manager's ``QueueGateway`` on top of ``QueueManager``."""

    def __init__(self, queue: QueueManager) -> None:
        self._queue = queue

    async def dispatch(self, notification: str, data: dict[str, Any], notifiable_type: str, notifiable_id: str,
                       channel: str, notification_id: str, queue: str | None) -> None:
        job = SendNotificationJob(notification, data, notifiable_type, notifiable_id, channel, notification_id)
        await self._queue.dispatch(job, queue=queue)


def register_job(queue: QueueManager) -> None:
    """Make ``SendNotificationJob`` a trusted job (idempotent)."""
    try:
        queue.register(SendNotificationJob)
    except DuplicateJobError:
        pass
