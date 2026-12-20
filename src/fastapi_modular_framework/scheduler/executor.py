"""Run one task handler: fresh DI scope, sync or async, with a timeout.

The executor knows nothing about schedules, locks or history. Handlers may be
``def`` or ``async def``; fixed ``args``/``kwargs`` from the definition are passed
first and the remaining typed parameters are injected from the application's
container in a **new scope per execution** (so a session is never shared).

A *sync* handler runs in a daemon thread: on timeout the awaiting side stops
waiting and raises :class:`TaskTimeoutError` (``thread_abandoned=True``) but Python
cannot kill the thread, so callers must treat that process as unclean (the worker
stops; ``schedule:run`` is about to exit anyway). *Async* handlers are cancelled.
"""

import asyncio
import inspect
from typing import Any

from fastapi_modular_framework.framework.autowire import UnresolvableAnnotationsError, UnresolvableParameterError, resolve_arguments
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.threads import run_in_daemon_thread
from fastapi_modular_framework.scheduler.exceptions import InvalidTaskError, TaskTimeoutError
from fastapi_modular_framework.scheduler.task import TaskDefinition


class ExecutionTimeoutError(TaskTimeoutError):
    """Raised on timeout; ``thread_abandoned`` is True when a sync handler is still running."""

    def __init__(self, seconds: int, *, thread_abandoned: bool) -> None:
        super().__init__(f"The task exceeded its timeout of {seconds} seconds.")
        self.thread_abandoned = thread_abandoned


class TaskExecutor:
    def __init__(self, container: Container, *, default_timeout: int = 3600) -> None:
        self.container = container
        self.default_timeout = default_timeout

    def timeout_for(self, task: TaskDefinition) -> int:
        return task.timeout or self.default_timeout

    def _arguments(self, task: TaskDefinition, scope: Any) -> dict[str, Any]:
        try:
            bound = inspect.signature(task.handler).bind_partial(*task.args, **task.kwargs)
            injected = resolve_arguments(task.handler, self.container, scope, provided=set(bound.arguments))
        except UnresolvableParameterError as exc:
            raise InvalidTaskError(
                f"Cannot run task '{task.name}': no binding for handler parameter '{exc.parameter}'."
            ) from None
        except UnresolvableAnnotationsError:
            raise InvalidTaskError(f"Cannot run task '{task.name}': its type annotations cannot be resolved.") from None
        return {**injected, **task.kwargs}

    async def run(self, task: TaskDefinition) -> None:
        timeout = self.timeout_for(task)
        with self.container.create_scope() as scope:
            kwargs = self._arguments(task, scope)
            try:
                if inspect.iscoroutinefunction(task.handler):
                    await asyncio.wait_for(task.handler(*task.args, **kwargs), timeout)
                else:
                    await asyncio.wait_for(run_in_daemon_thread(lambda: task.handler(*task.args, **kwargs)), timeout)
            except asyncio.TimeoutError:
                raise ExecutionTimeoutError(timeout, thread_abandoned=not inspect.iscoroutinefunction(task.handler)) from None
