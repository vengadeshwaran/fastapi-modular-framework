"""Scheduler provider: one scheduler per application, only when enabled.

With ``SCHEDULER_ENABLED=false`` (default) this provider does nothing: no scheduler
module is imported, nothing is bound, no connection is made, and **no worker is ever
started by the web application** - run ``python manage.py schedule:work`` (or
``schedule:run`` from cron) as a separate process.

When enabled:

* ``register()`` binds ``Scheduler``, ``LockBackend``, ``HistoryStore``,
  ``TaskExecutor`` and ``SchedulerRunner`` as lazy per-application singletons;
* ``boot()`` calls :meth:`schedule` so you can define tasks, and - if the queue is
  enabled - registers the job used by ``queue=True`` tasks;
* ``shutdown()`` closes the lock backend and history store.

Define tasks by overriding :meth:`schedule` (the framework's equivalent of Laravel's
``Console\\Kernel::schedule``)::

    class SchedulerServiceProvider(ServiceProvider):
        def schedule(self, scheduler: Scheduler) -> None:
            scheduler.daily_at("09:00", name="daily-report", prevent_overlap=True)(send_report)
"""

import logging
from typing import TYPE_CHECKING, Any, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider

if TYPE_CHECKING:
    from fastapi_modular_framework.scheduler.scheduler import Scheduler

logger = logging.getLogger(__name__)


class SchedulerServiceProvider(ServiceProvider):
    _backend: Any = None
    _history: Any = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def schedule(self, scheduler: "Scheduler") -> None:
        """Define your tasks here (called once at boot when the scheduler is enabled)."""

    def register(self) -> None:
        if not self._settings.SCHEDULER_ENABLED:
            return
        from fastapi_modular_framework.scheduler import factory  # lazy: only when enabled
        from fastapi_modular_framework.scheduler.executor import TaskExecutor
        from fastapi_modular_framework.scheduler.history import HistoryStore
        from fastapi_modular_framework.scheduler.locks import LockBackend
        from fastapi_modular_framework.scheduler.runner import SchedulerRunner
        from fastapi_modular_framework.scheduler.scheduler import Scheduler

        settings, container = self._settings, self.container
        container.singleton(Scheduler, lambda r: factory.create_scheduler(settings))
        container.singleton(TaskExecutor, lambda r: factory.create_executor(settings, container))
        container.singleton(LockBackend, lambda r: self._build_backend(factory))
        container.singleton(HistoryStore, lambda r: self._build_history(factory))
        container.singleton(SchedulerRunner, lambda r: factory.create_runner(settings, container, self._dispatcher()))

    def boot(self) -> None:
        settings = self._settings
        if not settings.SCHEDULER_ENABLED:
            return
        from fastapi_modular_framework.scheduler.scheduler import Scheduler

        scheduler = self.container.resolve(Scheduler)
        self.schedule(scheduler)
        queued = [t for t in scheduler.tasks() if t.queued]
        if settings.QUEUE_ENABLED:
            from fastapi_modular_framework.queue.manager import QueueManager
            from fastapi_modular_framework.scheduler.queue_bridge import register_job

            register_job(self.container.resolve(QueueManager))
        elif queued:
            logger.warning(
                "%d scheduled task(s) use queue=True but QUEUE_ENABLED is false; they will fail until it is enabled.",
                len(queued),
            )
        logger.info(
            "Scheduler enabled (%d task(s), timezone=%s, locks=%s)",
            len(scheduler.tasks()), settings.SCHEDULER_TIMEZONE, settings.SCHEDULER_LOCK_DRIVER,
        )

    def shutdown(self) -> None:
        backend, self._backend = self._backend, None
        history, self._history = self._history, None
        for resource in (backend, history):
            if resource is not None:
                resource.close()

    # -- internals -----------------------------------------------------------------------
    def _build_backend(self, factory: Any) -> Any:
        self._backend = factory.create_backend(self._settings, self.container)
        return self._backend

    def _build_history(self, factory: Any) -> Any:
        self._history = factory.create_history_store(self._settings, self.container)
        return self._history

    def _dispatcher(self) -> Any:
        if not self._settings.QUEUE_ENABLED:
            return None
        from fastapi_modular_framework.queue.manager import QueueManager
        from fastapi_modular_framework.scheduler.executor import TaskExecutor
        from fastapi_modular_framework.scheduler.queue_bridge import QueueTaskDispatcher

        return QueueTaskDispatcher(self.container.resolve(QueueManager), self.container.resolve(TaskExecutor))
