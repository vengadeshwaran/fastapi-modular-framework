"""The :class:`Notification` base class.

A notification describes *what* to tell someone and *which channels* to use; it does
not deliver anything itself::

    class WelcomeNotification(Notification):
        def __init__(self, plan: str) -> None:
            self.plan = plan                      # public attributes = the queue payload

        def via(self, notifiable):
            return ["database", "mail"]

        def to_mail(self, notifiable):
            return {"subject": "Welcome!", "body": f"You are on the {self.plan} plan."}

        def to_database(self, notifiable):
            return {"message": "Welcome to our application."}

* ``to_<channel>(notifiable)`` builds the message for a channel (``to_mail``,
  ``to_database``, ``to_sms``, ``to_push`` or ``to_<custom>``). Only channels returned by
  ``via`` are called.
* **Queued sending** stores the notification's *public instance attributes* (JSON-safe
  values only, no credential-looking keys) and rebuilds it from the trusted registry in a
  worker, so constructor parameters must be kept as same-named attributes. Pass ids, not
  objects; load heavy or secret data inside ``to_*``.
"""

from typing import Any, ClassVar

from fastapi_modular_framework.notifications.exceptions import InvalidNotificationError


class Notification:
    #: Registered name (default: the class name). Set it to disambiguate two classes.
    notification_name: ClassVar[str | None] = None
    #: Queue used when sent with ``queue=True`` (``None`` = the queue default).
    queue_name: ClassVar[str | None] = None

    def via(self, notifiable: Any) -> list[str] | None:
        """Channels to use for ``notifiable``; ``None`` uses ``NOTIFICATION_DEFAULT_CHANNEL``."""
        return None

    @classmethod
    def resolved_name(cls) -> str:
        return cls.notification_name or cls.__name__

    def message_for(self, channel: str, notifiable: Any) -> Any:
        """Call ``to_<channel>``; a missing method is a clear error, not a silent skip."""
        builder = getattr(self, f"to_{channel}", None)
        if not callable(builder):
            raise InvalidNotificationError(
                f"{type(self).__name__} lists the '{channel}' channel in via() but defines no to_{channel}()."
            )
        return builder(notifiable)
