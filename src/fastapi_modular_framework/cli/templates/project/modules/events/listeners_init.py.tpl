"""Register this project's listeners in ``LISTENERS``; the project's event provider hands them to the framework's
dispatcher at boot (``EventServiceProvider.LISTENERS``).

A listener is a class with ``handle(self, event)`` (sync or ``async``; constructor dependencies are injected), an
instance, or a plain callable::

    from {{ package }}.modules.events.events.user_registered import UserRegistered


    class SendWelcome:
        async def handle(self, event: UserRegistered) -> None: ...


    LISTENERS = (
        (UserRegistered, SendWelcome),
        ("user.*", AuditActivity),        # event names and wildcard patterns work too
    )

Import events and listeners here, not in the provider, so the framework is imported lazily.
Automatic discovery (``EVENT_AUTO_DISCOVERY``) scans only the framework's own listener package, not this one;
use ``LISTENERS``.
"""

from typing import Any

#: ``(event class | event name | pattern, listener)`` pairs.
LISTENERS: tuple[tuple[Any, Any], ...] = ()
