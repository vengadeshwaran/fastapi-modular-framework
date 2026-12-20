"""Notification provider: one manager per application, only when enabled.

With ``NOTIFICATIONS_ENABLED=false`` (default) this provider does nothing: no notification
module, template engine, SMTP/FCM dependency or channel is imported or created, and nothing
connects. When enabled:

* ``register()`` binds :class:`NotificationManager` as a lazy per-application singleton, with
  only the channels whose drivers are configured (``database`` always; ``mail`` for ``MAIL_DRIVER``;
  ``sms`` for ``SMS_DRIVER``; ``push`` for ``PUSH_DRIVER``; plus your ``CHANNELS``);
* ``boot()`` registers the trusted ``NOTIFICATIONS`` and - if the queue is enabled - the delivery job;
* ``shutdown()`` closes the channels.

Extend it by subclassing / editing the class attributes::

    NOTIFICATIONS = (WelcomeNotification, InvoicePaid)           # classes a queue worker may rebuild
    SMS_DRIVERS = {"twilio": build_twilio_driver}                # (settings) -> SmsDriver
    NOTIFIABLES = {"customer": load_customer}                    # (id, resolve) -> object | None
"""

import logging
from typing import Any, ClassVar, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class NotificationServiceProvider(ServiceProvider):
    #: Trusted notification classes (the only ones a queue worker will ever rebuild).
    NOTIFICATIONS: ClassVar[tuple[type, ...]] = ()
    #: Extra recipient types a worker can reload by id: ``{"customer": resolver}`` (``user`` is built in).
    NOTIFIABLES: ClassVar[dict[str, Any]] = {}
    #: Custom provider drivers by name: ``(settings) -> driver``.
    MAIL_DRIVERS: ClassVar[dict[str, Any]] = {}
    SMS_DRIVERS: ClassVar[dict[str, Any]] = {}
    PUSH_DRIVERS: ClassVar[dict[str, Any]] = {}
    #: Custom channels by name: ``(settings, container) -> Channel``.
    CHANNELS: ClassVar[dict[str, Any]] = {}

    _manager: Any = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def register(self) -> None:
        if not self._settings.NOTIFICATIONS_ENABLED:
            return
        from fastapi_modular_framework.notifications.manager import NotificationManager  # lazy: only when enabled

        self.container.singleton(NotificationManager, lambda r: self._build())

    def boot(self) -> None:
        settings = self._settings
        if not settings.NOTIFICATIONS_ENABLED:
            return
        from fastapi_modular_framework.notifications.manager import NotificationManager

        manager = self.container.resolve(NotificationManager)
        manager.register(*self.NOTIFICATIONS)
        if settings.QUEUE_ENABLED:
            from fastapi_modular_framework.notifications.jobs import register_job
            from fastapi_modular_framework.queue.manager import QueueManager

            register_job(self.container.resolve(QueueManager))
        logger.info("Notifications enabled (channels: %s)", ", ".join(manager.channels.names()))

    def shutdown(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            manager.close()

    def _build(self) -> Any:
        from fastapi_modular_framework.notifications.factory import create_manager

        self._manager = create_manager(
            self._settings, self.container, mail_drivers=self.MAIL_DRIVERS, sms_drivers=self.SMS_DRIVERS,
            push_drivers=self.PUSH_DRIVERS, custom_channels=self.CHANNELS, notifiables=self.NOTIFIABLES,
        )
        return self._manager
