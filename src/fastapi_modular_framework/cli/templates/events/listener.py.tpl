"""{{ class_name }}: an event listener.

Registering it (nothing is registered automatically):

* explicitly - add ``(EventClass, {{ class_name }})`` to ``LISTENERS`` in
  ``{{ app_package }}/providers/events.py``, or
* by discovery (``EVENT_AUTO_DISCOVERY=true``) - uncomment ``listen_to`` below.

Constructor parameters are resolved from the application container by their
type annotation, e.g. ``def __init__(self, cache: CacheManager)``.
"""

from typing import Any


class {{ class_name }}:
    """Reacts to an event."""

    # listen_to = UserRegistered   # an event class, "user.registered" or "user.*"
    # priority = 0                  # higher runs first

    async def handle(self, event: Any) -> None:
        """Handle the event. May be ``async def`` or a plain ``def``."""
        # TODO: implement. Raise to signal failure (see EVENT_LISTENER_FAILURE_POLICY).
