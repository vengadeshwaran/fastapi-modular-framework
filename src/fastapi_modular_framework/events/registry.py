"""Listener registry: which listeners are subscribed to which events.

One registry belongs to one dispatcher (hence one application); there is no
module-level state. Matching order is deterministic: higher ``priority``
first, then registration order.

Subscriptions may be:

* an **event class** - matches events of that class *and its subclasses*;
* an **exact name** string (``"user.registered"``);
* a **wildcard pattern** string (``"user.*"``, ``"audit.**"``).
"""

from dataclasses import dataclass, field
import inspect
import threading
from typing import Any

from fastapi_modular_framework.events.exceptions import DuplicateListenerError, InvalidListenerError, InvalidEventNameError
from fastapi_modular_framework.events.naming import is_pattern, matches, validate_pattern

Subscription = type | str


def describe(obj: Any) -> str:
    """Human-readable, payload-free identity of a listener/event class or callable."""
    target = obj if isinstance(obj, type) or inspect.isroutine(obj) else type(obj)
    module = getattr(target, "__module__", "?")
    return f"{module}.{getattr(target, '__qualname__', repr(type(target).__name__))}"


def subscription_label(subscription: Subscription) -> str:
    """Printable form of a subscription."""
    return subscription if isinstance(subscription, str) else describe(subscription)


@dataclass(eq=False)
class Registration:
    """One listener subscribed to one event class / name / pattern."""

    sequence: int
    subscription: Subscription
    listener: Any
    priority: int = 0
    shared: bool = False
    run_in_thread: bool = True
    instance: Any = field(default=None, repr=False)  # cached shared instance

    @property
    def listener_name(self) -> str:
        return describe(self.listener)


def validate_listener(listener: object) -> None:
    """Reject listeners that cannot possibly be called."""
    if isinstance(listener, type):
        if not callable(getattr(listener, "handle", None)):
            raise InvalidListenerError(
                f"Listener class {listener.__name__} must define a handle(self, event) method."
            )
    elif not (callable(getattr(listener, "handle", None)) or callable(listener)):
        raise InvalidListenerError(
            f"Listener {type(listener).__name__} is neither callable nor has a handle() method."
        )


class ListenerRegistry:
    """Thread-safe store of :class:`Registration` objects."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sequence = 0
        self._by_class: dict[type, list[Registration]] = {}
        self._by_name: dict[str, list[Registration]] = {}
        self._patterns: list[Registration] = []

    # -- helpers -------------------------------------------------------------------

    def _bucket(self, subscription: Subscription, create: bool) -> list[Registration] | None:
        if isinstance(subscription, type):
            store: dict[Any, list[Registration]] = self._by_class
        elif isinstance(subscription, str):
            validate_pattern(subscription)
            if is_pattern(subscription):
                return self._patterns
            store = self._by_name
        else:
            raise InvalidEventNameError(
                "Subscribe to an event class or to an event name/pattern string."
            )
        if create:
            return store.setdefault(subscription, [])
        return store.get(subscription)

    # -- mutation --------------------------------------------------------------------

    def add(
        self,
        subscription: Subscription,
        listener: Any,
        *,
        priority: int = 0,
        shared: bool = False,
        run_in_thread: bool = True,
    ) -> Registration:
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise InvalidListenerError("Listener priority must be an integer.")
        validate_listener(listener)
        with self._lock:
            bucket = self._bucket(subscription, create=True)
            assert bucket is not None
            for existing in bucket:
                if existing.subscription == subscription and existing.listener is listener:
                    raise DuplicateListenerError(
                        f"{describe(listener)} is already registered for "
                        f"{subscription_label(subscription)}."
                    )
            self._sequence += 1
            registration = Registration(
                self._sequence, subscription, listener, priority, shared, run_in_thread
            )
            bucket.append(registration)
            return registration

    def remove(self, subscription: Subscription, listener: Any = None) -> int:
        """Remove one listener (or all when ``listener`` is None); return the count."""
        with self._lock:
            bucket = self._bucket(subscription, create=False)
            if not bucket:
                return 0
            keep = [
                r for r in bucket
                if not (r.subscription == subscription and (listener is None or r.listener is listener))
            ]
            removed = len(bucket) - len(keep)
            bucket[:] = keep
            if not bucket:
                if isinstance(subscription, type):
                    self._by_class.pop(subscription, None)
                elif isinstance(subscription, str) and not is_pattern(subscription):
                    self._by_name.pop(subscription, None)
            return removed

    def clear(self) -> None:
        with self._lock:
            self._by_class.clear()
            self._by_name.clear()
            self._patterns.clear()

    # -- queries --------------------------------------------------------------------------

    def match(self, event_class: type, event_name: str) -> list[Registration]:
        """Registrations for an event of ``event_class`` named ``event_name``,
        in execution order."""
        with self._lock:
            found: list[Registration] = []
            for klass in event_class.__mro__:
                if klass is not object:
                    found.extend(self._by_class.get(klass, ()))
            found.extend(self._by_name.get(event_name, ()))
            found.extend(r for r in self._patterns if matches(str(r.subscription), event_name))
        found.sort(key=lambda r: (-r.priority, r.sequence))
        # A listener runs once per dispatch even if several subscriptions match.
        seen: set[int] = set()
        unique = []
        for registration in found:
            if id(registration.listener) not in seen:
                seen.add(id(registration.listener))
                unique.append(registration)
        return unique

    def all(self) -> list[Registration]:
        """Every registration in execution-order (priority, then registration)."""
        with self._lock:
            everything = [r for b in self._by_class.values() for r in b]
            everything += [r for b in self._by_name.values() for r in b]
            everything += self._patterns
        everything.sort(key=lambda r: (-r.priority, r.sequence))
        return everything

    def __len__(self) -> int:
        return len(self.all())
