from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field


class NotificationRead(BaseModel):
    """A stored notification as returned to clients (payload is the validated JSON)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    data: dict[str, Any]
    read_at: datetime | None = None
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_read(self) -> bool:
        return self.read_at is not None


class NotificationPage(BaseModel):
    items: list[NotificationRead]
    total: int = Field(ge=0)
    unread: int = Field(ge=0)
    page: int = Field(ge=1)
    per_page: int = Field(ge=1)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.per_page))
