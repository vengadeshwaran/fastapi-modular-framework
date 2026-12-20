"""This project's notifications. The notification manager, channels (database, mail, SMS, push), drivers and
templates engine are the framework's; define notification classes here and list them in ``NOTIFICATIONS``.

    from {{ package }}.modules.notifications import Notifications

    @router.post("/welcome")
    async def welcome(notifications: Notifications, user: CurrentUser):
        await notifications.send(user, WelcomeNotification(plan="free"))
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.notifications.manager import NotificationManager

#: Trusted notification classes (the only ones a queue worker may rebuild). Add yours here, e.g.::
#:
#:     from fastapi_modular_framework.notifications.base import Notification
#:
#:     class WelcomeNotification(Notification):
#:         def __init__(self, plan: str) -> None:
#:             self.plan = plan                       # public attributes = the queue payload
#:
#:         def via(self, notifiable):
#:             return ["database", "mail"]
#:
#:         def to_database(self, notifiable):
#:             return {"message": f"Welcome to the {self.plan} plan."}
#:
#:         def to_mail(self, notifiable):
#:             return {"template": "welcome", "context": {"name": notifiable.name}}
#:
#:     NOTIFICATIONS = (WelcomeNotification,)
NOTIFICATIONS: tuple[type, ...] = ()

#: The application's notification manager (resolved from the framework container).
Notifications = Annotated[NotificationManager, Depends(inject(NotificationManager))]
