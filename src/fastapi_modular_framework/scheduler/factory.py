"""Builds scheduler components from settings (nothing connects until first use)."""

from typing import Any

from sqlalchemy.orm import sessionmaker

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.scheduler.drivers import create_lock_backend
from fastapi_modular_framework.scheduler.executor import TaskExecutor
from fastapi_modular_framework.scheduler.history import HistoryStore, create_history
from fastapi_modular_framework.scheduler.locks import LockBackend, LockManager
from fastapi_modular_framework.scheduler.runner import SchedulerRunner, TaskDispatcher
from fastapi_modular_framework.scheduler.scheduler import Scheduler


def create_scheduler(settings: Settings) -> Scheduler:
    return Scheduler(settings.SCHEDULER_TIMEZONE)


def create_backend(settings: Settings, container: Container) -> LockBackend:
    sessions = container.resolve(sessionmaker) if settings.SCHEDULER_LOCK_DRIVER == "database" else None
    return create_lock_backend(settings, sessions)


def create_history_store(settings: Settings, container: Container) -> HistoryStore:
    sessions = container.resolve(sessionmaker) if settings.SCHEDULER_HISTORY_ENABLED else None
    return create_history(settings, sessions)


def create_executor(settings: Settings, container: Container) -> TaskExecutor:
    return TaskExecutor(container, default_timeout=settings.SCHEDULER_TASK_TIMEOUT)


def create_runner(settings: Settings, container: Container, dispatcher: TaskDispatcher | None = None) -> SchedulerRunner:
    return SchedulerRunner(
        container.resolve(Scheduler),
        container.resolve(TaskExecutor),
        LockManager(container.resolve(LockBackend)),
        container.resolve(HistoryStore),
        lock_ttl=settings.SCHEDULER_LOCK_TTL,
        grace=settings.SCHEDULER_MISFIRE_GRACE,
        failure_policy=settings.SCHEDULER_FAILURE_POLICY,
        retention_days=settings.SCHEDULER_HISTORY_RETENTION_DAYS,
        dispatcher=dispatcher,
    )
