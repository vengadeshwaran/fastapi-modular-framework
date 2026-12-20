"""Task definitions: what runs, when, and with which safety options."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import inspect
import re
from typing import Any

from fastapi_modular_framework.scheduler.cron import CronSchedule
from fastapi_modular_framework.scheduler.exceptions import InvalidTaskError

TASK_NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._:\-]{0,99}")
MAX_TIMEOUT_SECONDS = 86_400


def validate_task_name(name: object) -> str:
    """Task names: lowercase letters, digits and ``. _ : -`` (1-100 chars)."""
    if not isinstance(name, str) or not TASK_NAME_PATTERN.fullmatch(name):
        raise InvalidTaskError(
            "A task name must be 1-100 characters: lowercase letters, digits, '.', '_', ':' or '-', "
            "starting with a letter or digit."
        )
    return name


def default_name(handler: Callable[..., Any]) -> str:
    """``generate_report`` -> ``generate-report`` (used when no name is given)."""
    return validate_task_name(getattr(handler, "__name__", "").strip("_").replace("_", "-").lower())


@dataclass
class TaskDefinition:
    """One scheduled task.

    ``queue`` selects the execution mode: ``False`` runs the handler inline in the
    scheduler process; ``True`` (or a queue name) dispatches a background job that
    runs it in a queue worker. ``timeout``/``lock_ttl`` of ``None`` use the settings.
    """

    name: str
    schedule: CronSchedule
    handler: Callable[..., Any] = field(repr=False)
    description: str = ""
    enabled: bool = True
    timeout: int | None = None
    queue: bool | str = False
    prevent_overlap: bool = False
    lock_ttl: int | None = None
    args: tuple[Any, ...] = field(default=(), repr=False)  # never logged or stored
    kwargs: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def timezone(self) -> str:
        return self.schedule.timezone_name

    @property
    def expression(self) -> str:
        return self.schedule.expression

    @property
    def queued(self) -> bool:
        return self.queue is not False

    @property
    def mode(self) -> str:
        return "queued" if self.queued else "inline"

    @property
    def queue_name(self) -> str | None:
        return self.queue if isinstance(self.queue, str) else None

    @property
    def is_async(self) -> bool:
        return inspect.iscoroutinefunction(self.handler)

    def next_run(self, after: datetime) -> datetime:
        return self.schedule.next_after(after)


def validate_definition(task: TaskDefinition) -> TaskDefinition:
    """Reject unusable definitions (called by the registry before registering)."""
    validate_task_name(task.name)
    if not callable(task.handler):
        raise InvalidTaskError("The task handler must be callable.")
    if isinstance(task.handler, type):
        raise InvalidTaskError("The task handler must be a function, not a class.")
    if not isinstance(task.enabled, bool) or not isinstance(task.prevent_overlap, bool):
        raise InvalidTaskError("'enabled' and 'prevent_overlap' must be booleans.")
    if not isinstance(task.description, str):
        raise InvalidTaskError("The description must be a string.")
    for label, value, upper in (("timeout", task.timeout, MAX_TIMEOUT_SECONDS), ("lock_ttl", task.lock_ttl, MAX_TIMEOUT_SECONDS)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper):
            raise InvalidTaskError(f"'{label}' must be a whole number of seconds from 1 to {upper}.")
    if task.queue is not False and task.queue is not True:
        from fastapi_modular_framework.queue.job import validate_queue_name  # lazy: queued tasks need the queue package

        try:
            validate_queue_name(task.queue)
        except ValueError as exc:
            raise InvalidTaskError(str(exc)) from None
    if task.queued and task.prevent_overlap:
        raise InvalidTaskError(
            "prevent_overlap applies to inline tasks only: a queued task finishes in a queue worker, "
            "where the scheduler cannot hold a lock for it."
        )
    if not isinstance(task.args, tuple) or not isinstance(task.kwargs, dict):
        raise InvalidTaskError("'args' must be a tuple and 'kwargs' a dict.")
    if not all(isinstance(key, str) for key in task.kwargs):
        raise InvalidTaskError("'kwargs' keys must be strings.")
    try:
        inspect.signature(task.handler).bind_partial(*task.args, **task.kwargs)
    except TypeError:
        raise InvalidTaskError("The given args/kwargs do not fit the handler's signature.") from None
    return task
