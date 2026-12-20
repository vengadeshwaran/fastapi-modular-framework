"""``notifications`` table: one row per stored (database-channel) notification."""

from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from fastapi_modular_framework.database.base import Base


class NotificationRecord(Base):
    """A notification for one recipient. Only ids are stored for the recipient - never
    an email, phone number or any other personal data - and never secrets (payloads are
    validated before insert)."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient", "notifiable_type", "notifiable_id", "read_at", "created_at"),
        Index("ix_notifications_type", "type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # also the idempotency key
    notifiable_type: Mapped[str] = mapped_column(String(64), nullable=False)
    notifiable_id: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[str] = mapped_column(String(100), nullable=False)
    data: Mapped[str] = mapped_column(Text, nullable=False)  # JSON text
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
