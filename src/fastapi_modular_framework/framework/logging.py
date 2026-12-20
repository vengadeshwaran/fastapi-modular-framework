"""Centralized logging built on the standard library.

* ``console`` format: readable, for development.
* ``json`` format: one JSON object per line, for production aggregators.

Every record carries the current request ID (see ``middleware``). Both
formatters redact messages *and* tracebacks without mutating the shared record.
"""

import copy
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import sys
from typing import Any

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)

_HANDLER_MARKER = "_app_framework_handler"
_REDACTED = "[REDACTED]"
_SENSITIVE_KEYS = (
    r"password|passwd|pwd|secret|token|api[_-]?key|authorization|credential|"
    r"private[_-]?key|session[_-]?id|cookie"
)
_SENSITIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization header value: optional scheme word + credential.
    (
        re.compile(
            r"(?i)(authorization['\"]?\s*[:=]\s*)"
            r"(?:(?:bearer|basic|token|digest|negotiate|apikey)\s+)?[^\s,;'\"]+"
        ),
        r"\1" + _REDACTED,
    ),
    # key=value / "key": "value" / 'key': 'value' for sensitive key names
    # (also matches suffixed names such as jwt_secret_key, access_token).
    (
        re.compile(
            rf"(?i)((?:{_SENSITIVE_KEYS})[a-z0-9_-]*['\"]?\s*[:=]\s*)"
            r"(?:\"[^\"]*\"|'[^']*'|[^\s,&;)}\]]+)"
        ),
        r"\1" + _REDACTED,
    ),
    # Stray "Bearer <token>" / "Basic <token>" outside a header.
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 " + _REDACTED),
    # Credentials embedded in URLs/DSNs: scheme://user:password@host
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s@/]+(@)"), r"\1" + _REDACTED + r"\2"),
    # Bare JWTs (three base64url segments starting with the JSON header "eyJ").
    (re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"), _REDACTED),
)


def redact(text: str) -> str:
    """Mask credentials, tokens and DB passwords inside arbitrary text."""
    for pattern, replacement in _SENSITIVE_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class _SafeFormatter(logging.Formatter):
    """Base formatter that never emits unredacted text and never mutates records.

    Formatting works on a shallow copy of the record, so other handlers (and
    test fixtures) still see the original. Messages, exception tracebacks and
    stack info are all passed through :func:`redact`.
    """

    def format(self, record: logging.LogRecord) -> str:
        safe = copy.copy(record)
        safe.msg = redact(record.getMessage())
        safe.args = None
        if not getattr(safe, "request_id", None):
            safe.request_id = request_id_ctx.get() or "-"
        safe.exc_text = None
        if record.exc_info and record.exc_info[0] is not None:
            safe.exc_text = redact(self.formatException(record.exc_info))
        elif record.exc_text:
            safe.exc_text = redact(record.exc_text)
        safe.exc_info = None
        if record.stack_info:
            safe.stack_info = redact(record.stack_info)
        return self.render(safe)

    def render(self, record: logging.LogRecord) -> str:
        """Turn a sanitized record into the output line(s)."""
        return super().format(record)


class ConsoleFormatter(_SafeFormatter):
    """Human-readable single-line format (traceback appended, redacted)."""

    def __init__(self) -> None:
        super().__init__(
            "%(asctime)s %(levelname)-8s [%(request_id)s] %(name)s: %(message)s"
        )


class JsonFormatter(_SafeFormatter):
    """Structured one-object-per-line format."""

    _EXTRA_KEYS = ("method", "path", "status_code", "duration_ms")

    def render(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.msg,
            "request_id": record.request_id,  # type: ignore[attr-defined]
        }
        for key in self._EXTRA_KEYS:
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_text:
            payload["exception"] = record.exc_text
        if record.stack_info:
            payload["stack"] = record.stack_info
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", log_format: str = "console") -> None:
    """Configure the root logger. Safe to call repeatedly (idempotent)."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            root.removeHandler(handler)

    handler = logging.StreamHandler(sys.stderr)
    setattr(handler, _HANDLER_MARKER, True)
    handler.setFormatter(JsonFormatter() if log_format == "json" else ConsoleFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Route uvicorn's own logs through our handler. Its access log is
    # replaced by the request logging middleware (which omits query strings).
    for name in ("uvicorn", "uvicorn.error"):
        uv = logging.getLogger(name)
        uv.handlers.clear()
        uv.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
