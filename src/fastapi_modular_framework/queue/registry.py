"""Trusted job registry.

Only job classes registered here can be dispatched or executed. A stored job
names its class by *registered name*; resolution is a dictionary lookup, never
an import by string, so stored data cannot cause arbitrary code to run.
One registry belongs to one queue manager (one application).
"""

import threading

from fastapi_modular_framework.queue.exceptions import DuplicateJobError, InvalidJobError, UnknownJobError
from fastapi_modular_framework.queue.job import Job, validate_options


class JobRegistry:
    def __init__(self) -> None:
        self._by_name: dict[str, type[Job]] = {}
        self._lock = threading.Lock()

    def register(self, job_class: type[Job]) -> None:
        if not (isinstance(job_class, type) and issubclass(job_class, Job)):
            raise InvalidJobError("Only subclasses of Job can be registered.")
        if job_class.handle is Job.handle:
            raise InvalidJobError(f"{job_class.__name__} must implement handle().")
        validate_options(job_class.class_options(), job_class.__name__)
        name = job_class.resolved_name()
        with self._lock:
            existing = self._by_name.get(name)
            if existing is not None:
                raise DuplicateJobError(
                    f"A job named '{name}' is already registered"
                    + (" (the same class)." if existing is job_class else " by a different class.")
                )
            self._by_name[name] = job_class

    def get(self, name: str) -> type[Job]:
        try:
            return self._by_name[name]
        except KeyError:
            raise UnknownJobError(f"No registered job is named '{name}'.") from None

    def name_for(self, job: Job | type[Job]) -> str:
        cls = job if isinstance(job, type) else type(job)
        name = cls.resolved_name()
        if self._by_name.get(name) is not cls:
            raise UnknownJobError(
                f"{cls.__name__} is not registered; add it to QueueServiceProvider.JOBS."
            )
        return name

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_name))

    def clear(self) -> None:
        with self._lock:
            self._by_name.clear()

    def __len__(self) -> int:
        return len(self._by_name)
