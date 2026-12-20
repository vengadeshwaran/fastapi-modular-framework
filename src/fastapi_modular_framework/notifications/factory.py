"""Builds the notification manager and its enabled channels from settings.

Nothing connects here: SMTP/FCM/DB connections are opened on first delivery. Only channels
whose driver is configured are created, and only those drivers' modules (and optional
dependencies) are imported.
"""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.notifications.contracts import Channel
from fastapi_modular_framework.notifications.dispatcher import NotificationDispatcher
from fastapi_modular_framework.notifications.drivers import BUILTIN_MAIL, BUILTIN_PUSH, BUILTIN_SMS, DriverFactory, create_driver
from fastapi_modular_framework.notifications.exceptions import NotificationConfigurationError
from fastapi_modular_framework.notifications.manager import NotifiableResolver, NotificationManager
from fastapi_modular_framework.notifications.registry import ChannelRegistry, NotificationRegistry

ChannelFactory = Callable[[Settings, Container], Channel]


def resolve_user(notifiable_id: str, resolve: Callable[[type], Any]) -> Any:
    """Default recipient loader for the framework's ``User`` model (queued delivery)."""
    from fastapi_modular_framework.repositories.user_repository import UserRepository

    try:
        user_id = int(notifiable_id)
    except ValueError:
        return None
    return UserRepository(resolve(Session)).get_by_id(user_id)


def build_channels(
    settings: Settings,
    container: Container,
    *,
    mail_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006 - read-only
    sms_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006
    push_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006
    custom: Mapping[str, ChannelFactory] = {},  # noqa: B006
) -> ChannelRegistry:
    registry = ChannelRegistry()
    from fastapi_modular_framework.notifications.channels.database import DatabaseChannel

    registry.register(DatabaseChannel(container.resolve(sessionmaker), max_payload_size=settings.NOTIFICATION_MAX_PAYLOAD_SIZE))
    if settings.MAIL_DRIVER:
        from fastapi_modular_framework.notifications.channels.mail import MailChannel
        from fastapi_modular_framework.notifications.templates import TemplateRenderer

        registry.register(
            MailChannel(
                create_driver("mail", settings.MAIL_DRIVER, settings, BUILTIN_MAIL, mail_drivers),
                renderer=TemplateRenderer(Path(settings.NOTIFICATION_TEMPLATE_DIR), max_context_bytes=settings.NOTIFICATION_MAX_PAYLOAD_SIZE),
                max_attachment_size=settings.MAIL_MAX_ATTACHMENT_SIZE,
            )
        )
    if settings.SMS_DRIVER:
        from fastapi_modular_framework.notifications.channels.sms import SmsChannel

        registry.register(SmsChannel(create_driver("sms", settings.SMS_DRIVER, settings, BUILTIN_SMS, sms_drivers), max_length=settings.SMS_MAX_LENGTH))
    if settings.PUSH_DRIVER:
        from fastapi_modular_framework.notifications.channels.push import PushChannel

        registry.register(PushChannel(create_driver("push", settings.PUSH_DRIVER, settings, BUILTIN_PUSH, push_drivers)))
    for factory in custom.values():
        registry.register(factory(settings, container))
    return registry


def create_manager(
    settings: Settings,
    container: Container,
    *,
    mail_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006
    sms_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006
    push_drivers: Mapping[str, DriverFactory] = {},  # noqa: B006
    custom_channels: Mapping[str, ChannelFactory] = {},  # noqa: B006
    notifiables: Mapping[str, NotifiableResolver] = {},  # noqa: B006
) -> NotificationManager:
    channels = build_channels(
        settings, container, mail_drivers=mail_drivers, sms_drivers=sms_drivers, push_drivers=push_drivers, custom=custom_channels
    )
    if not channels.has(settings.NOTIFICATION_DEFAULT_CHANNEL):
        channels.close()
        raise NotificationConfigurationError(
            f"NOTIFICATION_DEFAULT_CHANNEL='{settings.NOTIFICATION_DEFAULT_CHANNEL}' is not an enabled channel "
            f"(enabled: {', '.join(channels.names())})."
        )
    gateway = None
    if settings.QUEUE_ENABLED:
        from fastapi_modular_framework.notifications.jobs import QueueNotificationGateway
        from fastapi_modular_framework.queue.manager import QueueManager

        gateway = QueueNotificationGateway(container.resolve(QueueManager))
    manager = NotificationManager(
        NotificationRegistry(),
        channels,
        NotificationDispatcher(channels, timeout=settings.NOTIFICATION_DELIVERY_TIMEOUT, default_channel=settings.NOTIFICATION_DEFAULT_CHANNEL),
        container=container,
        gateway=gateway,
        queue_by_default=settings.NOTIFICATION_QUEUE_ENABLED,
        max_payload_size=settings.NOTIFICATION_MAX_PAYLOAD_SIZE,
    )
    manager.register_notifiable("user", resolve_user)
    for kind, resolver in notifiables.items():
        manager.register_notifiable(kind, resolver)
    return manager
