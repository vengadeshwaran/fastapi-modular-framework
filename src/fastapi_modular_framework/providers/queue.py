"""Queue provider: one queue manager per application, only when enabled.

With ``QUEUE_ENABLED=false`` (default) this provider does nothing: no queue
module is imported, nothing is bound, no connection is made. When enabled:

* ``register()`` binds :class:`~fastapi_modular_framework.queue.manager.QueueManager` as a lazy
  per-application singleton (the driver is chosen by ``QUEUE_DRIVER``; the
  Redis client is imported/connected only on first use and only for ``redis``);
* ``boot()`` registers the trusted ``JOBS`` and, if the event system is enabled,
  lets listeners that opted in (``queue = True``) be queued;
* ``shutdown()`` closes the manager.

Jobs must be listed to be dispatched or run (workers boot the same providers)::

    JOBS = (SendWelcomeEmail, GenerateReport)

Migrations are never run automatically: create the tables with
``python manage.py migrate``.
"""

import logging
from typing import Any, ClassVar, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Resolver
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class QueueServiceProvider(ServiceProvider):
    #: Trusted job classes (the only ones a worker will ever run).
    JOBS: ClassVar[tuple[type, ...]] = ()

    _manager: Any = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def register(self) -> None:
        if not self._settings.QUEUE_ENABLED:
            return
        from fastapi_modular_framework.queue.manager import QueueManager  # lazy: only when enabled

        self.container.singleton(QueueManager, self._build_manager)

    def boot(self) -> None:
        settings = self._settings
        if not settings.QUEUE_ENABLED:
            return
        from fastapi_modular_framework.queue.manager import QueueManager

        manager = self.container.resolve(QueueManager)
        manager.register(*self.JOBS)
        if settings.EVENTS_ENABLED:
            from fastapi_modular_framework.events.dispatcher import EventDispatcher
            from fastapi_modular_framework.queue.events import QueuedListenerAdapter

            dispatcher = self.container.resolve(EventDispatcher)
            dispatcher.use_queue(QueuedListenerAdapter(manager, dispatcher))
        logger.info("Queue enabled (driver=%s, default=%s)", settings.QUEUE_DRIVER, settings.QUEUE_DEFAULT)

    def shutdown(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            manager.close()

    def _build_manager(self, resolver: Resolver) -> Any:
        from fastapi_modular_framework.queue.factory import create_queue_manager

        self._manager = create_queue_manager(self._settings, resolver)
        return self._manager
