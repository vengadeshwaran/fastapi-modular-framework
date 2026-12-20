"""Redaction of error messages before they are stored or logged (shared by queue and scheduler)."""

import re

MAX_MESSAGE_LENGTH = 300
_REDACTIONS = (
    (re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/\s:@]+(:[^@\s]*)?@"), r"\1***@"),  # URL credentials
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization)\b\s*[=:]\s*\S+"), r"\1=***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]+"), "Bearer ***"),
)


def sanitize_message(text: str) -> str:
    """First line of ``text`` with credentials redacted, truncated."""
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    for pattern, replacement in _REDACTIONS:
        line = pattern.sub(replacement, line)
    return line if len(line) <= MAX_MESSAGE_LENGTH else line[: MAX_MESSAGE_LENGTH - 3] + "..."
