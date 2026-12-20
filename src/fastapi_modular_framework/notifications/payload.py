"""JSON payload rules shared by the database channel and queued delivery.

Reuses the queue's validated JSON rules (one implementation): ``None``, ``bool``,
``int``, finite ``float``, ``str``, ``list`` and string-keyed ``dict`` (depth <= 10);
credential-looking keys (``password``, ``token``, ``secret``, ``api_key`` ...) are
rejected so secrets never reach the database, the queue or the logs. A byte-size
limit (``NOTIFICATION_MAX_PAYLOAD_SIZE``) is added on top.
"""

import json
from typing import Any

from fastapi_modular_framework.notifications.exceptions import NotificationPayloadError
from fastapi_modular_framework.queue.exceptions import JobPayloadError
from fastapi_modular_framework.queue.serializers import check_rebuildable, extract_payload, validate_value


def validate_payload(data: Any, *, max_bytes: int, label: str = "payload") -> str:
    """Return the compact JSON text of ``data`` or raise :class:`NotificationPayloadError`."""
    if not isinstance(data, dict):
        raise NotificationPayloadError(f"The {label} must be a JSON object (a dict with string keys).")
    try:
        validate_value(data, label)
        text = json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except JobPayloadError as exc:
        raise NotificationPayloadError(exc.message) from None
    except (TypeError, ValueError):
        raise NotificationPayloadError(f"The {label} is not valid JSON.") from None
    if len(text.encode("utf-8")) > max_bytes:
        raise NotificationPayloadError(f"The {label} is larger than the limit of {max_bytes} bytes.")
    return text


def public_data(notification: Any) -> dict[str, Any]:
    """Public attributes of a notification (validated JSON-safe)."""
    try:
        return extract_payload(notification)
    except JobPayloadError as exc:
        raise NotificationPayloadError(exc.message) from None


def ensure_rebuildable(cls: type, data: dict[str, Any]) -> None:
    try:
        check_rebuildable(cls, data)
    except JobPayloadError as exc:
        raise NotificationPayloadError(
            f"{cls.__name__}: constructor parameters must be stored as same-named public attributes "
            "so the notification can be queued."
        ) from exc
