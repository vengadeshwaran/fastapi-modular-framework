"""Firebase Cloud Messaging push driver (optional dependency ``firebase-admin``).

Needs ``PUSH_DRIVER=fcm`` and ``PUSH_FCM_CREDENTIALS_FILE`` (path to a service-account JSON
file; the file is read by the SDK, its contents never logged). Nothing is faked: without
the package or credentials the driver raises a clear configuration error. ``firebase_admin``
is imported lazily, only when this driver is created.

Platform-specific options are passed straight to the SDK's ``AndroidConfig``, ``APNSConfig``
and ``WebpushConfig`` (``PushMessage.android`` / ``.ios`` / ``.web``).

Not exercised against the real FCM service by the automated tests (they use a fake SDK);
verify with your own project before relying on it.
"""

import asyncio
from pathlib import Path
from types import ModuleType
from typing import Any
import uuid

from fastapi_modular_framework.notifications.contracts import PushDelivery, PushDriver
from fastapi_modular_framework.notifications.exceptions import (
    ChannelDeliveryError,
    InvalidNotificationError,
    NotificationConfigurationError,
    NotificationDependencyError,
)
from fastapi_modular_framework.notifications.messages import PushMessage

_BATCH = 500
_INVALID_ERRORS = ("UnregisteredError", "SenderIdMismatchError", "InvalidArgumentError")


def _import_firebase() -> tuple[ModuleType, ModuleType, ModuleType]:
    try:
        import firebase_admin  # noqa: PLC0415 - optional dependency, imported lazily
        from firebase_admin import credentials, messaging  # noqa: PLC0415
    except ImportError as exc:
        raise NotificationDependencyError(
            "The FCM push driver needs the 'firebase-admin' package. Install it with: pip install firebase-admin"
        ) from exc
    return firebase_admin, credentials, messaging


class FcmPushDriver(PushDriver):
    name = "fcm"

    def __init__(self, credentials_file: str) -> None:
        if not credentials_file.strip():
            raise NotificationConfigurationError("PUSH_DRIVER=fcm requires PUSH_FCM_CREDENTIALS_FILE (a service-account JSON file).")
        path = Path(credentials_file).expanduser()
        if not path.is_file():
            raise NotificationConfigurationError("PUSH_FCM_CREDENTIALS_FILE does not point to an existing file.")
        self._path = path
        self._app: Any = None

    def _client(self) -> tuple[Any, Any]:
        firebase_admin, credentials, messaging = _import_firebase()
        if self._app is None:
            try:
                self._app = firebase_admin.initialize_app(credentials.Certificate(str(self._path)), name=f"notifications-{uuid.uuid4().hex[:8]}")
            except Exception:  # noqa: BLE001 - the SDK message can include file contents
                raise NotificationConfigurationError("The FCM credentials file could not be loaded (is it a valid service-account JSON?).") from None
        return self._app, messaging

    def _build(self, messaging: Any, token: str, message: PushMessage) -> Any:
        try:
            return messaging.Message(
                token=token,
                notification=messaging.Notification(title=message.title, body=message.body),
                data=dict(message.data) or None,
                android=messaging.AndroidConfig(**message.android) if message.android else None,
                apns=messaging.APNSConfig(**message.ios) if message.ios else None,
                webpush=messaging.WebpushConfig(**message.web) if message.web else None,
            )
        except (TypeError, ValueError):
            raise InvalidNotificationError("The platform-specific push options are not valid for FCM.") from None

    async def send(self, tokens: list[str], message: PushMessage) -> PushDelivery:
        app, messaging = self._client()
        success, failure, invalid = 0, 0, []
        for start in range(0, len(tokens), _BATCH):
            chunk = tokens[start : start + _BATCH]
            built = [self._build(messaging, token, message) for token in chunk]
            try:
                response = await asyncio.to_thread(messaging.send_each, built, app=app)
            except Exception:  # noqa: BLE001 - never leak SDK/network details
                raise ChannelDeliveryError("The FCM request failed.") from None
            for token, item in zip(chunk, response.responses, strict=False):
                if item.success:
                    success += 1
                else:
                    failure += 1
                    if type(item.exception).__name__ in _INVALID_ERRORS:
                        invalid.append(token)
        return PushDelivery(success=success, failure=failure, invalid_tokens=tuple(invalid))

    def check(self) -> None:
        self._client()

    def close(self) -> None:
        app, self._app = self._app, None
        if app is not None:
            try:
                firebase_admin, _, _ = _import_firebase()
                firebase_admin.delete_app(app)
            except Exception:  # noqa: BLE001
                pass


def build(settings: Any) -> FcmPushDriver:
    return FcmPushDriver(settings.PUSH_FCM_CREDENTIALS_FILE)
