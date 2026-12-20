"""Public contracts of the event system.

Listener forms accepted by ``EventDispatcher.listen``:

* a **class** with ``handle(self, event)`` (sync or ``async``) - resolved from
  the container, constructor dependencies injected;
* an **instance** with ``handle(self, event)``;
* a plain **callable** ``fn(event)`` (sync or ``async``).

``listen_to`` / ``priority`` class attributes are used by automatic discovery.
"""

from typing import Any, ClassVar, Protocol, runtime_checkable


@runtime_checkable
class Listener(Protocol):
    """Anything with a ``handle(event)`` method (sync or async)."""

    def handle(self, event: Any) -> Any: ...


class ShouldQueue:
    """Marker base class: *this listener should run in the background*.

    A listener opts in explicitly - by inheriting this marker or by setting
    ``queue = True`` / ``queue = "name"`` on its class. The dispatcher then hands
    it to its :class:`ListenerQueue` (the background queue, when ``QUEUE_ENABLED``
    is true; see ``app/queue/events.py``) instead of running it in-line.
    Nothing is queued automatically. When no queue is configured the dispatcher
    runs the listener in-line and logs a warning once, so behaviour is never
    silently dropped.
    """

    #: Name of the queue the listener wants (``None`` = the queue's default).
    queue: ClassVar[str | None] = None


class ListenerQueue(Protocol):
    """What a queue integration implements (see ``app/queue/events.py``).

    ``enqueue`` receives the listener *class* and the event; serializing the
    event and rebuilding the listener in a worker are the queue's concern.
    """

    async def enqueue(self, listener: type, event: object, *, queue: str | None) -> None: ...
