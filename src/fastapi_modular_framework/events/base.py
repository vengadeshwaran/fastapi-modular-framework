"""Base class for events (optional: any plain object can be dispatched).

An event is an immutable-by-convention message describing *something that
happened*, carrying only plain data (ids, strings, numbers) - never database
sessions, requests or other framework objects. Prefer a frozen dataclass::

    @dataclass(frozen=True)
    class UserRegistered(Event):
        user_id: int
        email: str

``Event`` only adds a stable :attr:`event_name` (see :mod:`fastapi_modular_framework.events.naming`)
and a ``repr`` that never shows payload values, so an accidental ``%r`` in a
log line cannot leak personal data. (A ``@dataclass`` generates its own
``__repr__``; pass ``repr=False`` if the payload is sensitive. The dispatcher
itself never logs ``repr(event)``.)
"""

from typing import Any, ClassVar

from fastapi_modular_framework.events.naming import derive_event_name, validate_event_name


class Event:
    """Optional base class giving an event class a validated name."""

    event_name: ClassVar[str]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "event_name" in cls.__dict__:
            validate_event_name(cls.__dict__["event_name"])
        else:
            cls.event_name = derive_event_name(cls.__name__)

    def __repr__(self) -> str:
        fields = ", ".join(sorted(vars(self))) if hasattr(self, "__dict__") else ""
        return f"{type(self).__name__}(<payload hidden; fields: {fields}>)"
