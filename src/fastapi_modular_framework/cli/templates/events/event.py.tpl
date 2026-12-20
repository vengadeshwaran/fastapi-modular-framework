"""{{ name }}: an event.

Events are small immutable messages describing something that happened. Carry
plain data only (ids, strings, numbers) - never a database session or request.

Dispatch it from a service or controller::

    await dispatcher.dispatch({{ name }}(...))          # async code
    dispatcher.dispatch_sync({{ name }}(...))           # plain sync code

Listeners are registered explicitly (``EventServiceProvider.LISTENERS``) or
discovered when ``EVENT_AUTO_DISCOVERY=true``. The event name is
``"{{ event_name }}"`` (set ``event_name`` below to change it).
"""

from dataclasses import dataclass

from fastapi_modular_framework.events import Event


@dataclass(frozen=True)
class {{ name }}(Event):
    """Describe what happened."""

    # event_name = "{{ event_name }}"  # derived from the class name; uncomment to override
    # TODO: add plain-data fields, e.g.
    # user_id: int
    # email: str
