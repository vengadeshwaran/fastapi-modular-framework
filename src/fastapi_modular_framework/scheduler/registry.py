"""The set of tasks a scheduler knows. Only registered names can ever run."""

from collections.abc import Iterator

from fastapi_modular_framework.scheduler.exceptions import DuplicateTaskError, UnknownTaskError
from fastapi_modular_framework.scheduler.task import TaskDefinition, validate_definition, validate_task_name


class TaskRegistry:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskDefinition] = {}

    def register(self, task: TaskDefinition) -> TaskDefinition:
        validate_definition(task)
        if task.name in self._tasks:
            raise DuplicateTaskError(f"A task named '{task.name}' is already registered.")
        self._tasks[task.name] = task
        return task

    def get(self, name: str) -> TaskDefinition:
        """Look up by name; unknown (or malformed) names raise :class:`UnknownTaskError`."""
        try:
            task = self._tasks.get(validate_task_name(name))
        except ValueError:
            task = None
        if task is None:
            raise UnknownTaskError("No task with that name is registered.")
        return task

    def all(self) -> list[TaskDefinition]:
        """Tasks in registration order."""
        return list(self._tasks.values())

    def names(self) -> tuple[str, ...]:
        return tuple(self._tasks)

    def __contains__(self, name: object) -> bool:
        return name in self._tasks

    def __iter__(self) -> Iterator[TaskDefinition]:
        return iter(self._tasks.values())

    def __len__(self) -> int:
        return len(self._tasks)
