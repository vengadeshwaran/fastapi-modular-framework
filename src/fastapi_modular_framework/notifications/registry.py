"""Trusted notification classes and registered channels (one set per application)."""


from fastapi_modular_framework.notifications.base import Notification
from fastapi_modular_framework.notifications.contracts import Channel
from fastapi_modular_framework.notifications.exceptions import (
    DuplicateChannelError,
    DuplicateNotificationError,
    InvalidNotificationError,
    UnknownChannelError,
    UnknownNotificationError,
)
import re

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,99}")
_CHANNEL = re.compile(r"[a-z][a-z0-9_]{0,31}")


def validate_channel_name(name: object) -> str:
    if not isinstance(name, str) or not _CHANNEL.fullmatch(name):
        raise InvalidNotificationError("A channel name is 1-32 lowercase letters, digits or '_', starting with a letter.")
    return name


class NotificationRegistry:
    """Only registered classes are ever rebuilt from queued data (never imported by name)."""

    def __init__(self) -> None:
        self._by_name: dict[str, type[Notification]] = {}

    def register(self, *classes: type[Notification]) -> None:
        for cls in classes:
            if not (isinstance(cls, type) and issubclass(cls, Notification)):
                raise InvalidNotificationError("Only subclasses of Notification can be registered.")
            name = cls.resolved_name()
            if not _NAME.fullmatch(name):
                raise InvalidNotificationError(f"{cls.__name__}: the notification name '{name}' is not valid.")
            current = self._by_name.get(name)
            if current is cls:
                continue  # registering the same class twice is harmless
            if current is not None:
                raise DuplicateNotificationError(
                    f"A different notification named '{name}' is already registered; set notification_name on one of them."
                )
            self._by_name[name] = cls

    def get(self, name: str) -> type[Notification]:
        cls = self._by_name.get(name) if isinstance(name, str) else None
        if cls is None:
            raise UnknownNotificationError("That notification is not registered in this application.")
        return cls

    def name_for(self, notification: Notification | type[Notification]) -> str:
        cls = notification if isinstance(notification, type) else type(notification)
        name = cls.resolved_name()
        if self._by_name.get(name) is not cls:
            raise UnknownNotificationError(f"{cls.__name__} is not registered; add it to NotificationServiceProvider.NOTIFICATIONS.")
        return name

    def is_registered(self, notification: Notification | type[Notification]) -> bool:
        cls = notification if isinstance(notification, type) else type(notification)
        return self._by_name.get(cls.resolved_name()) is cls

    def names(self) -> tuple[str, ...]:
        return tuple(self._by_name)

    def __len__(self) -> int:
        return len(self._by_name)


class ChannelRegistry:
    def __init__(self) -> None:
        self._channels: dict[str, Channel] = {}

    def register(self, channel: Channel) -> None:
        name = validate_channel_name(channel.name)
        if name in self._channels:
            raise DuplicateChannelError(f"A channel named '{name}' is already registered.")
        self._channels[name] = channel

    def get(self, name: str) -> Channel:
        channel = self._channels.get(name)
        if channel is None:
            raise UnknownChannelError(f"The '{name}' channel is not registered (is its driver configured and enabled?).")
        return channel

    def has(self, name: str) -> bool:
        return name in self._channels

    def names(self) -> tuple[str, ...]:
        return tuple(self._channels)

    def all(self) -> list[Channel]:
        return list(self._channels.values())

    def close(self) -> None:
        for channel in self._channels.values():
            try:
                channel.close()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass


