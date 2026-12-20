"""Recipients: how an arbitrary "notifiable" object is identified and addressed.

Any object can be notified (usually the ``User`` model). It is *identified* by a
type name and an id - this is all that is ever stored or queued, never its email or
phone - and *addressed* per channel by the first of:

1. a method ``route_notification_for_<channel>()`` (``..._mail``, ``..._sms``, ``..._push``);
2. a conventional attribute: ``email`` (mail), ``phone_number`` / ``phone`` (sms),
   ``device_tokens`` (push).

Anonymous (on-demand) recipients - ``AnonymousNotifiable({"mail": "a@b.c"})`` - can be
sent to immediately but never queued or stored in the database channel.
"""

from dataclasses import dataclass, field
import re
from typing import Any

from fastapi_modular_framework.notifications.exceptions import InvalidRecipientError

_CONVENTIONAL_ATTRIBUTES = {
    "mail": ("email",),
    "sms": ("phone_number", "phone"),
    "push": ("device_tokens",),
}
_TYPE_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True)
class AnonymousNotifiable:
    """An address without a stored identity: ``AnonymousNotifiable({"mail": "a@b.c"})``."""

    routes: dict[str, Any] = field(default_factory=dict, repr=False)  # never printed

    def route_for(self, channel: str) -> Any:
        return self.routes.get(channel)


@dataclass(frozen=True)
class Recipient:
    type: str
    id: str
    anonymous: bool = False

    @property
    def key(self) -> str:
        return f"{self.type}:{self.id}"


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def recipient_of(notifiable: Any) -> Recipient:
    """Identify ``notifiable`` (type + id only)."""
    if isinstance(notifiable, AnonymousNotifiable):
        return Recipient("anonymous", "-", anonymous=True)
    if notifiable is None or isinstance(notifiable, (str, bytes, int, float, bool, list, dict, tuple, set)):
        raise InvalidRecipientError("A notifiable must be an object with an id (for example a User).")
    kind = getattr(notifiable, "notifiable_type", None) or _snake(type(notifiable).__name__)
    if not isinstance(kind, str) or not _TYPE_PATTERN.fullmatch(kind):
        raise InvalidRecipientError("The notifiable type must be a lowercase identifier.")
    raw = getattr(notifiable, "notifiable_id", None)
    raw = raw() if callable(raw) else raw
    raw = getattr(notifiable, "id", None) if raw is None else raw
    if isinstance(raw, bool) or not isinstance(raw, (int, str)) or not str(raw).strip() or len(str(raw)) > 64:
        raise InvalidRecipientError("The notifiable needs an integer or string id (max 64 characters).")
    return Recipient(kind, str(raw))


def route_for(notifiable: Any, channel: str) -> Any:
    """The address data for ``channel`` (an email, a phone number, device tokens...), or ``None``."""
    if isinstance(notifiable, AnonymousNotifiable):
        return notifiable.route_for(channel)
    method = getattr(notifiable, f"route_notification_for_{channel}", None)
    if callable(method):
        return method()
    for attribute in _CONVENTIONAL_ATTRIBUTES.get(channel, ()):
        value = getattr(notifiable, attribute, None)
        if value is not None:
            return value() if callable(value) else value
    return None
