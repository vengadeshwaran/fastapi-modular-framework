"""Event naming convention and wildcard matching.

Event names are dot-separated lowercase segments: ``domain.action``.

* Derived automatically from the class name: the first word is the domain,
  the remaining words form the action joined by ``_``::

      UserRegistered       -> "user.registered"
      OrderPaymentFailed   -> "order.payment_failed"
      Started              -> "started"

* Override with ``event_name = "billing.invoice_paid"`` on the class.

Wildcard patterns (listeners only) work **per segment**, never as regex, so
matching is a linear walk over a few segments:

* ``*``  matches exactly one segment      (``user.*`` -> ``user.registered``)
* ``**`` as the *last* segment matches one or more remaining segments
         (``user.**`` -> ``user.registered`` and ``user.profile.updated``);
         alone it matches every event.
"""

import re
from typing import Any

from fastapi_modular_framework.events.exceptions import InvalidEventNameError

MAX_NAME_LENGTH = 100
MAX_SEGMENTS = 6
_SEGMENT = re.compile(r"^[a-z][a-z0-9_]*$")
_WORD = re.compile(r"[A-Z]+(?![a-z])\d*|[A-Z]?[a-z]+\d*")


def validate_event_name(name: object) -> str:
    """Return ``name`` if it follows the convention, else raise."""
    if not isinstance(name, str) or not name or len(name) > MAX_NAME_LENGTH:
        raise InvalidEventNameError(
            f"Event name must be a non-empty string of at most {MAX_NAME_LENGTH} characters."
        )
    segments = name.split(".")
    if len(segments) > MAX_SEGMENTS or not all(_SEGMENT.match(s) for s in segments):
        raise InvalidEventNameError(
            "Event names are dot-separated lowercase segments such as 'user.registered' "
            f"(letters, digits and '_', at most {MAX_SEGMENTS} segments)."
        )
    return name


def derive_event_name(class_name: str) -> str:
    """Derive ``domain.action`` from a PascalCase class name."""
    words = [w.lower() for w in _WORD.findall(class_name)]
    if not words:
        raise InvalidEventNameError(
            f"Cannot derive an event name from '{class_name}'; set event_name on the class."
        )
    name = words[0] if len(words) == 1 else f"{words[0]}.{'_'.join(words[1:])}"
    try:
        return validate_event_name(name)
    except InvalidEventNameError as exc:
        raise InvalidEventNameError(
            f"Cannot derive a valid event name from '{class_name}'; set event_name on the class."
        ) from exc


def event_name_of(event_or_class: Any) -> str:
    """Return the (validated) event name of an event instance or class."""
    cls = event_or_class if isinstance(event_or_class, type) else type(event_or_class)
    explicit = getattr(cls, "event_name", None)
    if explicit is not None:
        return validate_event_name(explicit)
    return derive_event_name(cls.__name__)


def is_pattern(text: str) -> bool:
    """Return True if ``text`` contains a wildcard segment."""
    return "*" in text


def validate_pattern(pattern: object) -> str:
    """Validate an exact name or a wildcard pattern."""
    if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_NAME_LENGTH:
        raise InvalidEventNameError("Event pattern must be a non-empty string.")
    segments = pattern.split(".")
    if len(segments) > MAX_SEGMENTS:
        raise InvalidEventNameError(f"Event patterns have at most {MAX_SEGMENTS} segments.")
    for index, segment in enumerate(segments):
        if segment == "*":
            continue
        if segment == "**":
            if index != len(segments) - 1:
                raise InvalidEventNameError("'**' is only allowed as the last segment.")
            continue
        if not _SEGMENT.match(segment):
            raise InvalidEventNameError(
                "Event patterns use lowercase segments, '*' (one segment) "
                "or a trailing '**' (one or more segments)."
            )
    return pattern


def matches(pattern: str, name: str) -> bool:
    """Return whether ``name`` matches ``pattern`` (both already validated)."""
    pattern_parts = pattern.split(".")
    name_parts = name.split(".")
    for index, part in enumerate(pattern_parts):
        if part == "**":
            return len(name_parts) > index
        if index >= len(name_parts):
            return False
        if part != "*" and part != name_parts[index]:
            return False
    return len(pattern_parts) == len(name_parts)
