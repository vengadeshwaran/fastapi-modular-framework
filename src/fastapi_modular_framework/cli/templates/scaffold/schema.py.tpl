"""Pydantic v2 schemas for {{ human }} requests and responses."""

from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


def _validate_non_empty_name(value: str) -> str:
    """Strip whitespace and reject empty or blank names."""
    stripped = value.strip()
    if not stripped:
        raise ValueError("Name cannot be empty.")
    return stripped


class {{ name }}Create(BaseModel):
    """Schema for creating a {{ human }}."""

    name: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Ensure name is not blank."""
        return _validate_non_empty_name(value)


class {{ name }}Update(BaseModel):
    """Schema for partial updates to an existing {{ human }}."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=255)

    @field_validator("name", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        """Reject explicit null for the required ``name`` field."""
        if value is None:
            raise ValueError("Field cannot be null.")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Ensure a provided name is not blank."""
        if value is not None:
            return _validate_non_empty_name(value)
        return value

    @model_validator(mode="after")
    def reject_empty_update(self) -> "{{ name }}Update":
        """Reject update payloads that do not specify any fields."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        return self


class {{ name }}Response(BaseModel):
    """Public {{ human }} representation (explicit allow-list of fields)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


class {{ name }}ListResponse(BaseModel):
    """Paginated list of {{ plural }}."""

    items: list[{{ name }}Response]
    total: int = Field(ge=0)
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=500)
