"""Pydantic schemas package."""

from fastapi_modular_framework.schemas.auth import (
    AuthUserResponse,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
)
from fastapi_modular_framework.schemas.role import AssignRoleRequest, RoleResponse
from fastapi_modular_framework.schemas.user import UserCreate, UserResponse, UserUpdate

__all__ = [
    "AssignRoleRequest",
    "AuthUserResponse",
    "LoginRequest",
    "LogoutRequest",
    "RefreshTokenRequest",
    "RegisterRequest",
    "RoleResponse",
    "TokenResponse",
    "UserCreate",
    "UserResponse",
    "UserUpdate",
]
