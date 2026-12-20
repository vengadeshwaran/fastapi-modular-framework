"""Structured delivery results: nothing is swallowed, everything is inspectable.

A :class:`ChannelResult` never carries addresses, message bodies, tokens or
credentials - only the channel, a status and a fixed/sanitized failure summary.
"""

from dataclasses import dataclass, field
from typing import Any

SENT = "sent"
QUEUED = "queued"
FAILED = "failed"
SKIPPED = "skipped"


@dataclass(frozen=True)
class ChannelResult:
    channel: str
    status: str
    error_class: str | None = None
    error: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)  # counts, provider ids - never content
    duration_ms: int | None = None

    @property
    def ok(self) -> bool:
        return self.status in (SENT, QUEUED)

    @property
    def failed(self) -> bool:
        return self.status == FAILED


@dataclass(frozen=True)
class NotificationResult:
    """Outcome of sending one notification to one recipient."""

    notification_id: str
    notification: str
    notifiable: str  # "<type>:<id>" - never the address
    channels: tuple[ChannelResult, ...] = ()

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.channels)

    @property
    def failed_channels(self) -> tuple[ChannelResult, ...]:
        return tuple(c for c in self.channels if c.failed)

    def channel(self, name: str) -> ChannelResult | None:
        return next((c for c in self.channels if c.channel == name), None)
