"""This project's notification provider: the framework's ``NotificationServiceProvider`` plus this project's
notification classes."""

from fastapi_modular_framework.providers.notifications import NotificationServiceProvider

from {{ package }}.modules.notifications import NOTIFICATIONS as PROJECT_NOTIFICATIONS


class ProjectNotificationServiceProvider(NotificationServiceProvider):
    NOTIFICATIONS = (*NotificationServiceProvider.NOTIFICATIONS, *PROJECT_NOTIFICATIONS)
