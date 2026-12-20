"""Job payload serialization (JSON only - never pickle).

Supported payload values (recursively): ``None``, ``bool``, ``int``, finite
``float``, ``str``, ``list`` and ``dict`` with **string keys**. Anything else
(``datetime``, ``Decimal``, ``set``, ``tuple``, ``bytes``, models, sessions,
open connections, arbitrary objects) is rejected with a clear error -
pass an id or an ISO string and rebuild the object in the handler.

Secrets: keys that look like credentials (``password``, ``secret``, ``token``,
``api_key``, ``authorization``...) are rejected. Payloads are stored in plain
text in the queue backend; pass a record id and load secrets in ``handle()``.

A stored job is ``{"v": 1, "name": <registered name>, "data": {...},
"priority": n, "timeout": n}``. The ``name`` is only ever looked up in the
trusted :class:`~fastapi_modular_framework.queue.registry.JobRegistry`; no class is ever imported or
instantiated from stored text.
"""

from dataclasses import dataclass, fields, is_dataclass
import inspect
import json
import math
import re
from typing import Any

from fastapi_modular_framework.queue.exceptions import JobPayloadError

ENVELOPE_VERSION = 1
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_DEPTH = 10
_SENSITIVE_KEY = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|authorization|credential|private[_-]?key)", re.I
)


def validate_value(value: Any, path: str = "payload", depth: int = 0) -> None:
    """Raise :class:`JobPayloadError` unless ``value`` is JSON-safe (see module doc)."""
    if depth > MAX_DEPTH:
        raise JobPayloadError(f"{path} is nested deeper than {MAX_DEPTH} levels.")
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise JobPayloadError(f"{path} must be a finite number.")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            validate_value(item, f"{path}[{index}]", depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise JobPayloadError(f"{path} has a non-string key; only string keys are supported.")
            if _SENSITIVE_KEY.search(key):
                raise JobPayloadError(
                    f"{path}.{key}: credential-like fields must not be stored in queue payloads; "
                    "pass an id and load the secret inside handle()."
                )
            validate_value(item, f"{path}.{key}", depth + 1)
        return
    raise JobPayloadError(
        f"{path} has unsupported type {type(value).__name__}; supported: None, bool, int, "
        "float, str, list and dict with string keys."
    )


def extract_payload(obj: Any) -> dict[str, Any]:
    """Public attributes of ``obj`` (dataclass fields or ``vars``), validated."""
    if is_dataclass(obj) and not isinstance(obj, type):
        data = {f.name: getattr(obj, f.name) for f in fields(obj) if not f.name.startswith("_")}
    else:
        data = {k: v for k, v in vars(obj).items() if not k.startswith("_")}
    validate_value(data, type(obj).__name__)
    return data


def check_rebuildable(cls: type, data: Any) -> None:
    """Raise JobPayloadError unless ``data`` fits ``cls``'s constructor."""
    if not isinstance(data, dict):
        raise JobPayloadError("Payload data must be an object.")
    try:
        inspect.signature(cls).bind(**data)
    except TypeError as exc:
        raise JobPayloadError(
            f"The payload does not match the {cls.__name__} constructor "
            "(constructor parameters must be stored as same-named public attributes)."
        ) from exc


def rebuild(cls: type, data: Any) -> Any:
    """Construct ``cls(**data)`` after checking ``data`` fits the constructor."""
    check_rebuildable(cls, data)
    try:
        return cls(**data)
    except Exception as exc:  # constructor validation failure
        raise JobPayloadError(f"{cls.__name__} could not be rebuilt from its payload.") from exc


@dataclass(frozen=True)
class Envelope:
    name: str
    data: dict[str, Any]
    priority: int
    timeout: int


def encode_envelope(name: str, data: dict[str, Any], priority: int, timeout: int) -> str:
    validate_value(data, "payload")
    text = json.dumps(
        {"v": ENVELOPE_VERSION, "name": name, "data": data, "priority": priority, "timeout": timeout},
        allow_nan=False,
        separators=(",", ":"),
    )
    if len(text.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise JobPayloadError(f"The payload is larger than {MAX_PAYLOAD_BYTES // 1024} KB.")
    return text


def decode_envelope(payload: str) -> Envelope:
    """Parse and validate stored text; never executes anything from it."""
    try:
        raw = json.loads(payload)
    except (TypeError, ValueError, RecursionError) as exc:
        raise JobPayloadError("The stored job payload is not valid JSON.") from exc
    if not isinstance(raw, dict) or raw.get("v") != ENVELOPE_VERSION:
        raise JobPayloadError("The stored job payload has an unsupported format.")
    name, data = raw.get("name"), raw.get("data")
    priority, timeout = raw.get("priority", 0), raw.get("timeout", 60)
    if (
        not isinstance(name, str)
        or not isinstance(data, dict)
        or isinstance(priority, bool) or not isinstance(priority, int)
        or isinstance(timeout, bool) or not isinstance(timeout, int)
    ):
        raise JobPayloadError("The stored job payload is malformed.")
    return Envelope(name, data, priority, timeout)
