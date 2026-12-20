"""Pydantic v2 schemas for authentication and token workflows."""

from datetime import datetime
import re

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from fastapi_modular_framework.core.password_policy import validate_password
from fastapi_modular_framework.schemas.user import _normalize_email_input, _validate_non_empty_name


class RegisterRequest(BaseModel):
    """Request schema for user registration."""

    name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    password: str = Field(..., max_length=255)
    confirm_password: str = Field(..., max_length=255)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Ensure name is not blank."""
        return _validate_non_empty_name(value)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email_address(cls, value: object) -> object:
        return _normalize_email_input(value)

    @field_validator("password")
    @classmethod
    def validate_password_policy(cls, value: str) -> str:
        """The shared password policy (minimum length, no composition rules)."""
        return validate_password(value)

    @model_validator(mode="after")
    def validate_passwords_match(self) -> "RegisterRequest":
        """Ensure password and confirm_password match."""
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match.")
        return self


class LoginRequest(BaseModel):
    """Request schema for user login."""

    email: EmailStr
    password: str = Field(..., min_length=1, max_length=255)  # no policy here: existing users keep their old passwords

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email_address(cls, value: object) -> object:
        return _normalize_email_input(value)


class RefreshTokenRequest(BaseModel):
    """Request schema for refreshing an access token."""

    refresh_token: str = Field(..., min_length=1)


class LogoutRequest(BaseModel):
    """Request schema for logging out and revoking a refresh token."""

    refresh_token: str = Field(..., min_length=1)


class TokenResponse(BaseModel):
    """Response schema containing issued JWT access and refresh tokens."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthUserResponse(BaseModel):
    """Authenticated user profile response including assigned role names."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    is_active: bool
    roles: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @field_validator("roles", mode="before")
    @classmethod
    def extract_role_names(cls, value: object) -> list[str]:
        """Convert Role ORM objects into a list of role name strings."""
        if value is None:
            return []
        if isinstance(value, list):
            return [
                item.name if hasattr(item, "name") else str(item)
                for item in value
            ]
        return []
