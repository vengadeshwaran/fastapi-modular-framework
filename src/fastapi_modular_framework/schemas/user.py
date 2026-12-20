"""Pydantic v2 schemas for user requests and responses."""

from datetime import datetime

from fastapi_modular_framework.core.emails import normalize_email
from fastapi_modular_framework.core.password_policy import validate_password
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)


def _normalize_email_input(value: object) -> object:
    """Strip and lower-case an e-mail string before ``EmailStr`` validates it (other types pass through)."""
    return normalize_email(value) if isinstance(value, str) else value


def _validate_non_empty_name(value: str) -> str:
    """Strip whitespace and reject empty or blank names."""
    stripped = value.strip()
    if not stripped:
        raise ValueError("Name cannot be empty.")
    return stripped


class UserCreate(BaseModel):
    """Schema for creating a new user."""

    name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(..., max_length=255)
    is_active: bool = True

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email_address(cls, value: object) -> object:
        """Addresses are stored and compared in normalised form (strip + lower)."""
        return _normalize_email_input(value)

    @field_validator("password")
    @classmethod
    def validate_password_policy(cls, value: str) -> str:
        """The shared password policy (minimum length, no composition rules)."""
        return validate_password(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Ensure name is not blank."""
        return _validate_non_empty_name(value)


class UserUpdate(BaseModel):
    """Schema for partial updates to an existing user."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    email: EmailStr | None = None
    password: str | None = Field(default=None, max_length=255)
    is_active: bool | None = None

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email_address(cls, value: object) -> object:
        return _normalize_email_input(value)

    @field_validator("password")
    @classmethod
    def validate_password_policy(cls, value: str | None) -> str | None:
        """The shared password policy, applied only when a new password is supplied."""
        return None if value is None else validate_password(value)

    @field_validator("name", "email", "password", "is_active", mode="before")
    @classmethod
    def reject_explicit_null(cls, value: object) -> object:
        """Reject explicit null values for non-nullable user fields."""
        if value is None:
            raise ValueError("Field cannot be null.")
        return value

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Ensure provided name is not blank."""
        if value is not None:
            return _validate_non_empty_name(value)
        return value

    @model_validator(mode="after")
    def reject_empty_update(self) -> "UserUpdate":
        """Reject update payloads that do not specify any fields."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        return self


class UserResponse(BaseModel):
    """Public user representation excluding password and password_hash."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    is_active: bool
    created_at: datetime
    updated_at: datetime
