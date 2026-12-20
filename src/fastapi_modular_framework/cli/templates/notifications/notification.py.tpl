"""{{ class_name }}: a notification.

Register it (nothing is registered automatically) in ``{{ app_package }}/providers/notifications.py``::

    from {{ app_package }}.notification_types.{{ snake }} import {{ class_name }}

    class NotificationServiceProvider(ServiceProvider):
        NOTIFICATIONS = ({{ class_name }},)

Send it (``NOTIFICATIONS_ENABLED=true``; the ``database`` channel needs ``migrate``)::

    manager = container.resolve(NotificationManager)
    await manager.send(user, {{ class_name }}(...))
    await manager.send(user, {{ class_name }}(...), queue=True)   # needs QUEUE_ENABLED + a worker

Rules: constructor parameters are plain data (str, int, float, bool, None, list, dict) stored
as same-named public attributes; never pass secrets or objects - pass ids. Queued delivery is
at-least-once: the ``database`` channel is idempotent, mail/SMS/push may repeat on a retry.
"""

from typing import Any

from fastapi_modular_framework.notifications.base import Notification


class {{ class_name }}(Notification):
    """{{ human }} notification."""

    # notification_name = "{{ class_name }}"   # stable name stored in the database
    # queue_name = "default"                   # queue used with queue=True

    def __init__(self, subject: str = "{{ title }}") -> None:
        self.subject = subject  # TODO: replace with your own plain-data fields

    def via(self, notifiable: Any) -> list[str]:
        """Channels to use: any of "database", "mail", "sms", "push"."""
        return ["database"]

    def to_database(self, notifiable: Any) -> dict[str, Any]:
        return {"title": self.subject}

    # def to_mail(self, notifiable: Any) -> dict[str, Any]:
    #     return {"subject": self.subject, "body": "Hello!", "html": "<p>Hello!</p>"}
    #     # or {"subject": ..., "template": "welcome", "context": {"name": notifiable.name}}

    # def to_sms(self, notifiable: Any) -> str:
    #     return self.subject

    # def to_push(self, notifiable: Any) -> dict[str, Any]:
    #     return {"title": self.subject, "body": "Hello!", "data": {"kind": "{{ snake }}"}}
