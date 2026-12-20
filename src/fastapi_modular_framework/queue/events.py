"""Queued event listeners (the bridge between the event system and the queue).

Opt in per listener class - nothing is queued unless asked for::

    class SendWelcomeEmail:           # or: class SendWelcomeEmail(ShouldQueue)
        queue = True                  # True = default queue, or "emails"
        max_attempts = 5              # optional, same options as a Job
        async def handle(self, event: UserRegistered): ...

When such a listener is reached by ``dispatcher.dispatch(event)``, the dispatcher
hands it to :class:`QueuedListenerAdapter`, which stores a :class:`ListenerJob`
(listener name, event class name, event payload) instead of running it. A worker
later rebuilds the event and runs the listener through the same dispatcher
(constructor injection and a fresh DI scope as usual).

Safety: the event payload must be JSON-safe (same rules as job payloads); only
*public attributes / dataclass fields* are stored; the listener and the event
class are looked up among the **registrations of the worker's own dispatcher**
(an event class must be - or inherit from - a class the listener subscribed to
explicitly), never imported from stored text. A listener must subscribe to an
event *class* (not only to a name/pattern) to be queueable.

Failure behaviour: if storing the job fails (queue down, payload not
serializable) the error is treated like any listener failure - logged and
recorded (``continue``) or re-raised (``fail_fast``) - and the event is *not*
silently lost or run in-line.
"""

from typing import Any

from fastapi_modular_framework.events.dispatcher import EventDispatcher
from fastapi_modular_framework.events.registry import describe
from fastapi_modular_framework.queue.exceptions import DuplicateJobError, InvalidJobError, JobPayloadError, QueueException
from fastapi_modular_framework.queue.job import Backoff, Job, JobOptions, validate_options
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.queue.serializers import extract_payload, rebuild

_MAX_HIERARCHY = 500


def _subclasses(cls: type) -> list[type]:
    found, pending = [cls], [cls]
    while pending and len(found) < _MAX_HIERARCHY:
        for sub in pending.pop().__subclasses__():
            if sub not in found:
                found.append(sub)
                pending.append(sub)
    return found


def listener_options(listener: type) -> JobOptions:
    """Job options declared as class attributes on a queued listener."""
    queue = getattr(listener, "queue", None)
    return validate_options(
        JobOptions(
            queue=queue if isinstance(queue, str) else None,
            priority=getattr(listener, "priority", 0),
            max_attempts=getattr(listener, "max_attempts", None),
            timeout=getattr(listener, "timeout", None),
            retry_after=getattr(listener, "retry_after", None),
            backoff=getattr(listener, "backoff", None),
        ),
        describe(listener),
    )


class ListenerJob(Job):
    """Internal job that runs one queued listener (registered automatically)."""

    job_name = "events.queued_listener"

    def __init__(self, listener: str, event_class: str, event: dict[str, Any], listener_options: dict[str, Any] | None = None) -> None:
        self.listener = listener
        self.event_class = event_class
        self.event = event
        self.listener_options = listener_options or {}

    def options(self) -> JobOptions:
        data = self.listener_options
        backoff: Backoff = tuple(data["backoff"]) if isinstance(data.get("backoff"), list) else data.get("backoff")
        return validate_options(
            JobOptions(
                queue=data.get("queue"), priority=data.get("priority", 0), max_attempts=data.get("max_attempts"),
                timeout=data.get("timeout"), retry_after=data.get("retry_after"), backoff=backoff,
            ),
            "ListenerJob",
        )

    async def handle(self, dispatcher: EventDispatcher) -> None:
        listener_cls, event_cls = self._trusted(dispatcher)
        await dispatcher.invoke_listener(listener_cls, rebuild(event_cls, self.event))

    def _trusted(self, dispatcher: EventDispatcher) -> tuple[type, type]:
        for registration in dispatcher.registrations():
            listener = registration.listener
            if not (isinstance(listener, type) and describe(listener) == self.listener):
                continue
            subscription = registration.subscription
            if not isinstance(subscription, type):
                continue
            for candidate in _subclasses(subscription):
                if describe(candidate) == self.event_class:
                    return listener, candidate
        raise JobPayloadError(
            "The queued listener or its event class is not registered in this application."
        )


class QueuedListenerAdapter:
    """Implements :class:`fastapi_modular_framework.events.contracts.ListenerQueue` on top of a QueueManager."""

    def __init__(self, manager: QueueManager, dispatcher: EventDispatcher) -> None:
        self._manager = manager
        self._dispatcher = dispatcher
        try:
            manager.register(ListenerJob)
        except DuplicateJobError:
            pass  # already registered (idempotent attach)

    async def enqueue(self, listener: type, event: object, *, queue: str | None) -> None:
        if not any(
            r.listener is listener and isinstance(r.subscription, type) and isinstance(event, r.subscription)
            for r in self._dispatcher.registrations()
        ):
            raise QueueException(
                f"{describe(listener)} can only be queued when it subscribes to an event class "
                "that matches this event (not just a name or wildcard)."
            )
        try:
            options = listener_options(listener)
        except InvalidJobError:
            raise
        data = {
            "queue": options.queue, "priority": options.priority, "max_attempts": options.max_attempts,
            "timeout": options.timeout, "retry_after": options.retry_after,
            "backoff": list(options.backoff) if isinstance(options.backoff, tuple) else options.backoff,
        }
        job = ListenerJob(describe(listener), describe(type(event)), extract_payload(event), data)
        await self._manager.dispatch(job, queue=queue)
