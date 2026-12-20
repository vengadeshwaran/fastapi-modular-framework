"""This project's event provider: the framework's ``EventServiceProvider`` plus this project's listeners."""

from fastapi_modular_framework.providers.events import EventServiceProvider

from {{ package }}.modules.events.listeners import LISTENERS as PROJECT_LISTENERS


class ProjectEventServiceProvider(EventServiceProvider):
    LISTENERS = (*EventServiceProvider.LISTENERS, *PROJECT_LISTENERS)
