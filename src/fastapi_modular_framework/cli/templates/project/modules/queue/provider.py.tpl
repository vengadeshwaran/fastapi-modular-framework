"""This project's queue provider: the framework's ``QueueServiceProvider`` plus this project's jobs."""

from fastapi_modular_framework.providers.queue import QueueServiceProvider

from {{ package }}.modules.queue.jobs import JOBS as PROJECT_JOBS


class ProjectQueueServiceProvider(QueueServiceProvider):
    JOBS = (*QueueServiceProvider.JOBS, *PROJECT_JOBS)
