"""FakeEventDispatcher: records events and (by default) does not run listeners.

It is a real :class:`EventDispatcher` (same ``listen`` API, validation and per-application registry),
so code under test registers listeners normally; in fake mode they are simply not executed::

    events = FakeEventDispatcher()
    await events.dispatch(UserRegistered(user_id=1))
    events.assert_dispatched(UserRegistered)

``run_listeners=True`` runs the registered listeners as production would, while still recording.
It never replaces the production dispatcher by itself: bind it explicitly (``bindings={EventDispatcher: events}``).
"""

from collections.abc import Callable
from typing import Any

from fastapi_modular_framework.events.dispatcher import DispatchResult, EventDispatcher, FailurePolicy
from fastapi_modular_framework.events.exceptions import InvalidEventError
from fastapi_modular_framework.events.naming import event_name_of
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.testing.exceptions import FakeAssertionError


class FakeEventDispatcher(EventDispatcher):
    def __init__(self, container: Container | None = None, *, run_listeners: bool = False) -> None:
        super().__init__(container or Container())
        self.run_listeners = run_listeners
        self.dispatched: list[object] = []

    async def dispatch(self, event: object, *, failure_policy: FailurePolicy | None = None) -> DispatchResult:
        self._ensure_open()
        if event is None or isinstance(event, type):
            raise InvalidEventError("dispatch() needs an event instance, not a class or None.")
        self.dispatched.append(event)
        if self.run_listeners:
            return await super().dispatch(event, failure_policy=failure_policy)
        return DispatchResult(event_name_of(event), skipped=True)  # recorded, listeners not run

    # -- inspection --------------------------------------------------------------------------------
    def of(self, event_class: type) -> list[object]:
        return [e for e in self.dispatched if isinstance(e, event_class)]

    def payload(self, event: object) -> dict[str, Any]:
        """Public attributes of a recorded event."""
        return {k: v for k, v in vars(event).items() if not k.startswith("_")}

    # -- assertions --------------------------------------------------------------------------------
    def assert_dispatched(self, event_class: type, *, times: int | None = None, where: Callable[[Any], bool] | None = None) -> None:
        matches = [e for e in self.of(event_class) if where is None or where(e)]
        if not matches:
            raise FakeAssertionError(f"Expected {event_class.__name__} to be dispatched; dispatched: {self._names()}")
        if times is not None and len(matches) != times:
            raise FakeAssertionError(f"Expected {event_class.__name__} {times} time(s), got {len(matches)}")

    def assert_not_dispatched(self, event_class: type) -> None:
        if self.of(event_class):
            raise FakeAssertionError(f"Expected {event_class.__name__} not to be dispatched, but it was {len(self.of(event_class))} time(s)")

    def assert_dispatch_count(self, count: int) -> None:
        if len(self.dispatched) != count:
            raise FakeAssertionError(f"Expected {count} dispatched event(s), got {len(self.dispatched)}: {self._names()}")

    def assert_nothing_dispatched(self) -> None:
        self.assert_dispatch_count(0)

    def _names(self) -> list[str]:
        return [type(e).__name__ for e in self.dispatched]

    def clear(self) -> None:
        self.dispatched.clear()
