"""Value serialization: JSON only (never pickle).

JSON is safe to read back from a shared backend such as Redis - a poisoned
entry can never execute code. Supported values: ``None``, ``bool``, ``int``,
``float`` (finite), ``str``, and ``list`` / ``dict`` (string keys) of those.
Tuples come back as lists. Convert models/datetimes yourself first
(e.g. ``model.model_dump(mode="json")``).
"""

import json
from typing import Any

from fastapi_modular_framework.cache.exceptions import CacheSerializationError


def serialize(value: Any) -> bytes:
    """Encode ``value`` as UTF-8 JSON bytes."""
    try:
        return json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        # Only the type is reported - the value itself might be sensitive.
        raise CacheSerializationError(
            f"Value of type {type(value).__name__} cannot be stored in the cache "
            "(only JSON-compatible values are supported)."
        ) from exc


def deserialize(raw: bytes) -> Any:
    """Decode bytes produced by :func:`serialize`."""
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise CacheSerializationError(
            "A stored cache entry is corrupt and could not be decoded; delete the key."
        ) from exc
