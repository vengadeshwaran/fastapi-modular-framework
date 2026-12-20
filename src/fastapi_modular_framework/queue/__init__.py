"""Background jobs and queues.

Importing this package loads nothing: names are resolved lazily on first
access, so an application that does not use the queue never imports its
drivers, worker or optional dependencies.
"""

from importlib import import_module
from typing import Any

_EXPORTS = {
    "Job": "fastapi_modular_framework.queue.job",
    "JobOptions": "fastapi_modular_framework.queue.job",
    "QueueManager": "fastapi_modular_framework.queue.manager",
    "QueueDriver": "fastapi_modular_framework.queue.contracts",
    "Worker": "fastapi_modular_framework.queue.worker",
    "JobRegistry": "fastapi_modular_framework.queue.registry",
    "RetryPolicy": "fastapi_modular_framework.queue.retry",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        return getattr(import_module(_EXPORTS[name]), name)
    raise AttributeError(f"module 'fastapi_modular_framework.queue' has no attribute {name!r}")
