"""{{ class_name }}: listens for {{ event_class }}.

Registering it (nothing is registered automatically):

* explicitly - add ``({{ event_class }}, {{ class_name }})`` to ``LISTENERS`` in
  ``{{ app_package }}/providers/events.py``, or
* by discovery - set ``EVENT_AUTO_DISCOVERY=true`` (``listen_to`` below is used).

Constructor parameters are resolved from the application container by their
type annotation, e.g. ``def __init__(self, cache: CacheManager)``.
"""

from {{ app_package }}.events.{{ event_module }} import {{ event_class }}


class {{ class_name }}:
    """Reacts to {{ event_class }}."""

    listen_to = {{ event_class }}
    priority = 0  # higher runs first

    async def handle(self, event: {{ event_class }}) -> None:
        """Handle the event. May be ``async def`` or a plain ``def``."""
        # TODO: implement. Raise to signal failure (see EVENT_LISTENER_FAILURE_POLICY).
