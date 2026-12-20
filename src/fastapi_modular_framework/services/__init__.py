"""Services package."""

from fastapi_modular_framework.services.auth_service import (
    AuthService,
    InactiveUserError,
    InvalidAuthTokenError,
    InvalidCredentialsError,
    RevokedTokenError,
)
from fastapi_modular_framework.services.role_service import RoleNotFoundError, RoleService
from fastapi_modular_framework.services.user_service import (
    UserAlreadyExistsError,
    UserNotFoundError,
    UserService,
)

__all__ = [
    "AuthService",
    "InactiveUserError",
    "InvalidAuthTokenError",
    "InvalidCredentialsError",
    "RevokedTokenError",
    "RoleNotFoundError",
    "RoleService",
    "UserAlreadyExistsError",
    "UserNotFoundError",
    "UserService",
]
