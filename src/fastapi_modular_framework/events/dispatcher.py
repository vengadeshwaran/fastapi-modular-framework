"""Event dispatcher.

Dispatch policy (read this before relying on ordering or failure handling)
===========================================================================

**Order.** Listeners run **sequentially, one at a time**, never concurrently:
higher ``priority`` first, ties in registration order. Class subscriptions,
exact-name subscriptions and wildcard subscriptions are merged into that one
ordering. A listener runs once per dispatch even if several of its
subscriptions match.

**Sync and async.** ``await dispatcher.dispatch(event)`` awaits async
listeners on the running loop and, by default, runs *sync* listeners in a
worker thread (``run_in_thread=True``) so blocking I/O never stalls the event
loop. Pass ``run_in_thread=False`` to ``listen`` for tiny, non-blocking sync
listeners. ``dispatcher.dispatch_sync(event)`` is for plain sync code (a
``def`` endpoint, a CLI command): it starts its own loop with ``asyncio.run``
and **raises** :class:`EventContextError` when called from inside a running
loop - use ``await dispatch`` there.

**Failures** (``EVENT_LISTENER_FAILURE_POLICY`` or the ``failure_policy``
argument):

* ``continue`` (default) - a failing listener is logged (with traceback), the
  failure is recorded in :class:`DispatchResult.failures`, and the remaining
  listeners still run. ``dispatch`` returns normally; inspect ``result.ok``.
* ``fail_fast`` - the first failure stops the dispatch and the **original
  exception is re-raised unchanged**; later listeners do not run. Use it when
  a listener may veto an operation.

``BaseException`` (``CancelledError``, ``KeyboardInterrupt``) is never
swallowed in either mode. Failures are always logged; nothing is dropped.

**Scope.** Each dispatch opens one DI scope, so listeners may depend on
scoped services (e.g. a database ``Session``): they get their own, closed when
the dispatch ends - not the request's session.

**Logging.** Only the event name, listener name and exception *type* are
logged; the event payload is never logged.

**Queues.** Listeners inheriting :class:`~fastapi_modular_framework.events.contracts.ShouldQueue`
are passed to the optional :class:`~fastapi_modular_framework.events.contracts.ListenerQueue`.
No queue exists yet; without one they run in-line (with a one-time warning).
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import inspect
import logging
import threading
from typing import Any, Final, Literal

from fastapi_modular_framework.events.contracts import ListenerQueue, ShouldQueue
from fastapi_modular_framework.events.exceptions import (
    DuplicateListenerError,
    EventContextError,
    EventDispatcherClosedError,
    InvalidEventError,
    ListenerResolutionError,
)
from fastapi_modular_framework.events.naming import event_name_of
from fastapi_modular_framework.events.registry import (
    ListenerRegistry,
    Registration,
    Subscription,
    describe,
    subscription_label,
)
from fastapi_modular_framework.framework.autowire import (
    UnresolvableAnnotationsError,
    UnresolvableParameterError,
    resolve_arguments,
)
from fastapi_modular_framework.framework.container import Container, ContainerError, Scope

logger = logging.getLogger(__name__)

FailurePolicy = Literal["continue", "fail_fast"]
FAILURE_POLICIES: tuple[str, ...] = ("continue", "fail_fast")


@dataclass(frozen=True)
class ListenerFailure:
    """One listener that raised (the exception object is kept for inspection)."""

    listener: str
    error: Exception

    @property
    def error_type(self) -> str:
        return type(self.error).__name__


@dataclass(frozen=True)
class DispatchResult:
    """Outcome of one dispatch."""

    event_name: str
    handled: tuple[str, ...] = ()
    failures: tuple[ListenerFailure, ...] = ()
    queued: tuple[str, ...] = ()
    skipped: bool = False  # events are disabled

    @property
    def ok(self) -> bool:
        return not self.failures


@dataclass(frozen=True)
class ListenerInfo:
    """Read-only description of a registration (for inspection / ``event:list``)."""

    subscription: str
    kind: Literal["class", "name", "pattern"]
    listener: str
    priority: int


class EventDispatcher:
    """Per-application dispatcher; owns its own :class:`ListenerRegistry`."""

    def __init__(
        self,
        container: Container,
        *,
        enabled: bool = True,
        failure_policy: FailurePolicy = "continue",
        queue: ListenerQueue | None = None,
    ) -> None:
        if failure_policy not in FAILURE_POLICIES:
            raise ValueError(f"failure_policy must be one of {FAILURE_POLICIES}.")
        self._container = container
        self._registry = ListenerRegistry()
        self._enabled = enabled
        self._policy: FailurePolicy = failure_policy
        self._queue = queue
        self._closed = False
        self._warned_inline: set[int] = set()
        self._lock = threading.Lock()

    # -- introspection ----------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def failure_policy(self) -> FailurePolicy:
        return self._policy

    @property
    def closed(self) -> bool:
        return self._closed

    def __repr__(self) -> str:
        return f"EventDispatcher(listeners={len(self._registry)}, policy={self._policy!r})"

    # -- registration ----------------------------------------------------------------

    def listen(
        self,
        subscription: Subscription,
        listener: Any,
        *,
        priority: int = 0,
        shared: bool = False,
        run_in_thread: bool = True,
    ) -> None:
        """Subscribe ``listener`` to an event class, event name or wildcard pattern.

        ``shared=True`` builds a class listener once and reuses it (it must not
        keep per-event state); by default a fresh instance serves each dispatch.
        Registering the same listener twice for the same subscription raises
        :class:`DuplicateListenerError`.
        """
        self._ensure_open()
        self._registry.add(
            subscription, listener, priority=priority, shared=shared, run_in_thread=run_in_thread
        )

    def forget(self, subscription: Subscription, listener: Any = None) -> int:
        """Remove ``listener`` (or every listener) of ``subscription``; return how many."""
        return self._registry.remove(subscription, listener)

    def has_listeners(self, event_or_name: Any) -> bool:
        """Whether dispatching ``event_or_name`` would reach any listener."""
        return bool(self._match(event_or_name))

    def listeners_for(self, event_or_name: Any) -> tuple[ListenerInfo, ...]:
        """Listeners that would run for an event instance/class or a name, in order."""
        return tuple(self._info(r) for r in self._match(event_or_name))

    def registered(self) -> tuple[ListenerInfo, ...]:
        """Every registration in execution order."""
        return tuple(self._info(r) for r in self._registry.all())

    def _match(self, event_or_name: Any) -> list[Registration]:
        if isinstance(event_or_name, str):
            return self._registry.match(object, event_or_name)  # name-based only
        cls = event_or_name if isinstance(event_or_name, type) else type(event_or_name)
        return self._registry.match(cls, event_name_of(cls))

    @staticmethod
    def _info(registration: Registration) -> ListenerInfo:
        sub = registration.subscription
        kind: Literal["class", "name", "pattern"] = (
            "class" if isinstance(sub, type) else "pattern" if "*" in str(sub) else "name"
        )
        return ListenerInfo(subscription_label(sub), kind, registration.listener_name, registration.priority)

    # -- dispatching --------------------------------------------------------------------

    async def dispatch(
        self, event: object, *, failure_policy: FailurePolicy | None = None
    ) -> DispatchResult:
        """Run every matching listener, sequentially. See the module docstring."""
        self._ensure_open()
        if event is None or isinstance(event, type):
            raise InvalidEventError("dispatch() needs an event instance, not a class or None.")
        policy = failure_policy or self._policy
        if policy not in FAILURE_POLICIES:
            raise ValueError(f"failure_policy must be one of {FAILURE_POLICIES}.")
        name = event_name_of(event)
        if not self._enabled:
            logger.debug("Events disabled; skipping %s", name)
            return DispatchResult(name, skipped=True)

        registrations = self._registry.match(type(event), name)
        if not registrations:
            logger.debug("No listeners for event %s", name)
            return DispatchResult(name)

        handled: list[str] = []
        failures: list[ListenerFailure] = []
        queued: list[str] = []
        with self._container.create_scope() as scope:
            for registration in registrations:
                label = registration.listener_name
                try:
                    if await self._maybe_queue(registration, event):
                        queued.append(label)
                        continue
                    target = self._resolve(registration, scope)
                    await self._invoke(target, registration, event)
                except Exception as exc:
                    # Observable: event + listener + exception type, with traceback;
                    # the payload is deliberately not logged.
                    logger.exception(
                        "Listener %s failed for event %s (%s)", label, name, type(exc).__name__
                    )
                    if policy == "fail_fast":
                        raise
                    failures.append(ListenerFailure(label, exc))
                else:
                    handled.append(label)
        return DispatchResult(name, tuple(handled), tuple(failures), tuple(queued))

    def dispatch_sync(
        self, event: object, *, failure_policy: FailurePolicy | None = None
    ) -> DispatchResult:
        """Dispatch from synchronous code (no running event loop in this thread)."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.dispatch(event, failure_policy=failure_policy))
        raise EventContextError(
            "dispatch_sync() cannot be used inside a running event loop; "
            "use 'await dispatcher.dispatch(event)' instead."
        )

    # -- lifecycle ------------------------------------------------------------------------------

    def use_queue(self, queue: ListenerQueue | None) -> None:
        """Attach the (future) queue integration for :class:`ShouldQueue` listeners."""
        self._queue = queue

    def registrations(self) -> tuple[Registration, ...]:
        """Every registration in execution order (listener classes included)."""
        return tuple(self._registry.all())

    async def invoke_listener(self, listener: type, event: object) -> None:
        """Run one registered listener class against ``event`` right now.

        Used by queue workers to run a queued listener. The listener must be
        registered on this dispatcher; the queue check is skipped (the call
        *is* the queued execution) and the usual per-run scope is opened.
        """
        self._ensure_open()
        registration = next((r for r in self._registry.all() if r.listener is listener), None)
        if registration is None:
            raise InvalidEventError("The listener is not registered on this dispatcher.")
        with self._container.create_scope() as scope:
            await self._invoke(self._resolve(registration, scope), registration, event)

    def close(self) -> None:
        """Drop every registration and refuse further use. Idempotent."""
        self._closed = True
        self._registry.clear()

    def _ensure_open(self) -> None:
        if self._closed:
            raise EventDispatcherClosedError()

    # -- internals --------------------------------------------------------------------------------

    async def _maybe_queue(self, registration: Registration, event: object) -> bool:
        listener = registration.listener
        queue_name = queue_name_of(listener)
        if queue_name is NOT_QUEUED:
            return False
        if self._queue is None:
            with self._lock:
                first = id(listener) not in self._warned_inline
                self._warned_inline.add(id(listener))
            if first:
                logger.warning(
                    "%s is marked ShouldQueue but no queue is configured; running it in-line.",
                    describe(listener),
                )
            return False
        await self._queue.enqueue(listener, event, queue=queue_name)
        return True

    def _resolve(self, registration: Registration, scope: Scope) -> Any:
        listener = registration.listener
        if not isinstance(listener, type):
            return listener  # instance or plain callable
        if registration.shared and registration.instance is not None:
            return registration.instance
        try:
            if self._container.has(listener):
                instance = self._container.resolve(listener, scope=scope)
            else:
                instance = self._autowire(listener, scope)
        except ListenerResolutionError:
            raise
        except ContainerError as exc:
            raise ListenerResolutionError(
                f"Listener {describe(listener)} could not be resolved: {exc}"
            ) from exc
        if registration.shared:
            registration.instance = instance
        return instance

    def _autowire(self, cls: type, scope: Scope) -> Any:
        """Build ``cls`` resolving typed constructor parameters from the container."""
        init = cls.__init__  # type: ignore[misc]
        if init is object.__init__:
            return cls()
        try:
            kwargs = resolve_arguments(init, self._container, scope, skip=1)
        except UnresolvableAnnotationsError as exc:
            raise ListenerResolutionError(
                f"Listener {describe(cls)} has constructor annotations that cannot be resolved."
            ) from exc
        except UnresolvableParameterError as exc:
            wanted = exc.type_name or "an untyped value"
            raise ListenerResolutionError(
                f"Cannot build listener {describe(cls)}: no binding for parameter "
                f"'{exc.parameter}' ({wanted}). Register it in a service provider."
            ) from exc
        return cls(**kwargs)

    async def _invoke(self, target: Any, registration: Registration, event: object) -> None:
        handler: Callable[[object], Any] = (
            target.handle if callable(getattr(target, "handle", None)) else target
        )
        if inspect.iscoroutinefunction(handler):
            await handler(event)
            return
        if registration.run_in_thread:
            result = await asyncio.to_thread(handler, event)
        else:
            result = handler(event)
        if inspect.isawaitable(result):  # a sync wrapper that returned a coroutine
            await _await(result)


NOT_QUEUED: Final = object()


def queue_name_of(listener: Any) -> Any:
    """Return the queue name (``None`` = default queue) if ``listener`` opted in to
    queueing, else :data:`NOT_QUEUED`.

    Opt-in is explicit: subclass :class:`ShouldQueue`, or set ``queue = True`` /
    ``queue = "name"`` on the listener class. Nothing is queued by default.
    """
    if not isinstance(listener, type):
        return NOT_QUEUED
    declared = getattr(listener, "queue", None)
    if isinstance(declared, str) and declared:
        return declared
    if declared is True or issubclass(listener, ShouldQueue):
        return None
    return NOT_QUEUED


async def _await(awaitable: Awaitable[Any]) -> Any:
    return await awaitable


__all__ = [
    "DispatchResult",
    "DuplicateListenerError",
    "EventDispatcher",
    "FAILURE_POLICIES",
    "FailurePolicy",
    "ListenerFailure",
    "ListenerInfo",
]
