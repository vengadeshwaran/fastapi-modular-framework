"""Event provider: one dispatcher (and registry) per application instance.

* ``register()`` binds :class:`EventDispatcher` as a singleton built from this
  application's own settings and container - nothing is shared between apps.
* ``boot()`` (all bindings exist) registers the explicit ``LISTENERS`` mapping
  and, only if ``EVENT_AUTO_DISCOVERY`` is true, runs discovery.
* ``shutdown()`` closes the dispatcher and drops every listener reference.

Explicit registration - edit ``LISTENERS`` (or call ``dispatcher.listen`` from
your own provider's ``boot()``)::

    LISTENERS = (
        (UserRegistered, SendWelcomeEmailListener),
        ("user.*", AuditUserActivityListener),
    )
"""

import logging
from typing import Any, ClassVar, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.events.discovery import discover_listeners
from fastapi_modular_framework.events.dispatcher import EventDispatcher, FailurePolicy
from fastapi_modular_framework.framework.container import Resolver
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class EventServiceProvider(ServiceProvider):
    """Binds :class:`EventDispatcher` (singleton) and registers listeners."""

    #: ``(event class | name | pattern, listener)`` pairs registered at boot.
    LISTENERS: ClassVar[tuple[tuple[Any, Any], ...]] = ()

    _dispatcher: EventDispatcher | None = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def register(self) -> None:
        self.container.singleton(EventDispatcher, self._build_dispatcher)

    def boot(self) -> None:
        settings = self._settings
        if not settings.EVENTS_ENABLED:
            logger.info("Events are disabled (EVENTS_ENABLED=false).")
            return
        dispatcher = self.container.resolve(EventDispatcher)
        for subscription, listener in self.LISTENERS:
            dispatcher.listen(subscription, listener)
        if settings.EVENT_AUTO_DISCOVERY:
            report = discover_listeners(dispatcher)
            logger.info(
                "Event discovery: %d listener(s) registered from %d module(s)",
                len(report.registered),
                report.modules_imported,
            )

    def shutdown(self) -> None:
        dispatcher, self._dispatcher = self._dispatcher, None
        if dispatcher is not None:
            dispatcher.close()

    def _build_dispatcher(self, _: Resolver) -> EventDispatcher:
        settings = self._settings
        self._dispatcher = EventDispatcher(
            self.container,
            enabled=settings.EVENTS_ENABLED,
            failure_policy=cast(FailurePolicy, settings.EVENT_LISTENER_FAILURE_POLICY),
        )
        return self._dispatcher
