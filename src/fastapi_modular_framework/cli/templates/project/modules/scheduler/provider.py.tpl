"""This project's scheduler provider: the framework's ``SchedulerServiceProvider`` plus this project's tasks."""

from typing import TYPE_CHECKING

from fastapi_modular_framework.providers.scheduler import SchedulerServiceProvider

from {{ package }}.modules.scheduler.tasks import register

if TYPE_CHECKING:
    from fastapi_modular_framework.scheduler.scheduler import Scheduler


class ProjectSchedulerServiceProvider(SchedulerServiceProvider):
    def schedule(self, scheduler: "Scheduler") -> None:
        super().schedule(scheduler)
        register(scheduler)
