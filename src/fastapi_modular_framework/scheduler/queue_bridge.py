"""Queued scheduled tasks: the bridge to the existing queue system.

``queue=True`` (or ``queue="emails"``) on a task makes the scheduler *dispatch* a
:class:`ScheduledTaskJob` through the application's :class:`QueueManager` instead of
running the handler inline. There is no second queue: this is one registered
:class:`~fastapi_modular_framework.queue.job.Job`.

* The payload is only ``{task_name, scheduled_for}`` - task arguments are never
  serialized; the queue worker looks the name up in **its own** scheduler registry
  (an unknown name fails the job; nothing is imported from stored text) and runs
  the handler with the same executor (fresh DI scope, timeout) as inline tasks.
* Scheduler history records the *dispatch* (``status=queued``). Whether the job later
  succeeds is queue history (``queue:failed``, worker logs) - a ``queued`` row never
  means the task completed.
* Exactly one dispatch per occurrence comes from the occurrence claim. If the
  dispatch itself fails the claim is released so a later poll inside the misfire grace
  can retry; each failed attempt is recorded as ``failed/dispatch``.
* Queue workers must run the same providers with ``SCHEDULER_ENABLED=true`` so the
  registry (and executor) exist; otherwise the job fails with a clear message.
"""

from datetime import datetime

from fastapi_modular_framework.queue.job import Job, JobOptions, validate_options
from fastapi_modular_framework.queue.manager import QueueManager
from fastapi_modular_framework.scheduler.exceptions import SchedulerException, TaskDispatchError, UnknownTaskError
from fastapi_modular_framework.scheduler.executor import TaskExecutor
from fastapi_modular_framework.scheduler.scheduler import Scheduler
from fastapi_modular_framework.scheduler.task import TaskDefinition


class ScheduledTaskJob(Job):
    """Runs one scheduled task inside a queue worker (registered by the scheduler provider)."""

    job_name = "scheduler.task"

    def __init__(self, task_name: str, scheduled_for: str, task_timeout: int | None = None) -> None:
        self.task_name = task_name
        self.scheduled_for = scheduled_for
        self.task_timeout = task_timeout  # lets the queue worker allow as long as the task's own timeout

    def options(self) -> JobOptions:
        return validate_options(JobOptions(timeout=self.task_timeout), "ScheduledTaskJob")

    async def handle(self, scheduler: Scheduler, executor: TaskExecutor) -> None:
        try:
            task = scheduler.get(self.task_name)
        except UnknownTaskError:
            raise UnknownTaskError("The queued scheduled task is not registered in this application.") from None
        await executor.run(task)


class QueueTaskDispatcher:
    """Implements :class:`~fastapi_modular_framework.scheduler.runner.TaskDispatcher` on top of ``QueueManager``."""

    def __init__(self, manager: QueueManager, executor: TaskExecutor) -> None:
        self._manager = manager
        self._executor = executor

    async def dispatch(self, task: TaskDefinition, scheduled_for: datetime) -> None:
        job = ScheduledTaskJob(task.name, scheduled_for.isoformat(), self._executor.timeout_for(task))
        try:
            await self._manager.dispatch(job, queue=task.queue_name)
        except SchedulerException:
            raise
        except Exception as exc:  # queue down, validation, ...
            raise TaskDispatchError(f"The task could not be dispatched to the queue ({type(exc).__name__}).") from exc


def register_job(manager: QueueManager) -> None:
    """Make ``ScheduledTaskJob`` a trusted job (idempotent)."""
    from fastapi_modular_framework.queue.exceptions import DuplicateJobError

    try:
        manager.register(ScheduledTaskJob)
    except DuplicateJobError:
        pass


__all__ = ["QueueTaskDispatcher", "ScheduledTaskJob", "register_job"]
