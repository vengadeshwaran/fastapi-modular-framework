"""SQLAlchemy {{ name }} ORM model."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from fastapi_modular_framework.database.base import Base


def _utc_now() -> datetime:
    """Return the current UTC timezone-aware datetime."""
    return datetime.now(timezone.utc)


class {{ name }}(Base):
    """Database model representing a {{ human }}."""

    __tablename__ = "{{ table_name }}"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utc_now,
        onupdate=_utc_now,
        server_default=func.now(),
        nullable=False,
    )
