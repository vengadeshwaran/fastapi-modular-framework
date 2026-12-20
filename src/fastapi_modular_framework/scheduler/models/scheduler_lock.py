"""``scheduler_locks`` table (database lock backend)."""

from datetime import datetime

from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from fastapi_modular_framework.database.base import Base


class SchedulerLock(Base):
    """One row per held (or recently expired) lock key."""

    __tablename__ = "scheduler_locks"
    __table_args__ = (Index("ix_scheduler_locks_expires_at", "expires_at"),)

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
