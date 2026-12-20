"""Task scheduler (optional; off unless ``SCHEDULER_ENABLED=true``).

Imports are lazy so importing ``fastapi_modular_framework.scheduler`` never loads the cron library,
Redis, SQLAlchemy models or any driver::

    from fastapi_modular_framework.scheduler import Scheduler
"""

from typing import Any

__all__ = ["CronSchedule", "Scheduler", "SchedulerRunner", "SchedulerWorker", "TaskDefinition"]

_EXPORTS = {
    "CronSchedule": "fastapi_modular_framework.scheduler.cron",
    "Scheduler": "fastapi_modular_framework.scheduler.scheduler",
    "SchedulerRunner": "fastapi_modular_framework.scheduler.runner",
    "SchedulerWorker": "fastapi_modular_framework.scheduler.worker",
    "TaskDefinition": "fastapi_modular_framework.scheduler.task",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'fastapi_modular_framework.scheduler' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(module), name)
