"""Reusable FastAPI dependencies package."""

from fastapi_modular_framework.dependencies.auth import (
    get_current_user,
    get_optional_current_user,
    require_authenticated_user,
    require_roles,
)

__all__ = [
    "get_current_user",
    "get_optional_current_user",
    "require_authenticated_user",
    "require_roles",
]
