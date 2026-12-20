"""Repositories package.

Kept lightweight on purpose: importing ``fastapi_modular_framework.repositories.exceptions`` (or any
single repository module) must not load the other repositories. The
package-level names below are resolved lazily on first access, so
``from fastapi_modular_framework.repositories import UserRepository`` keeps working.
"""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError

if TYPE_CHECKING:
    from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
    from fastapi_modular_framework.repositories.role_repository import RoleRepository
    from fastapi_modular_framework.repositories.user_repository import DuplicateEmailError, UserRepository

_LAZY_EXPORTS = {
    "DuplicateEmailError": "fastapi_modular_framework.repositories.user_repository",
    "RefreshTokenRepository": "fastapi_modular_framework.repositories.refresh_token_repository",
    "RoleRepository": "fastapi_modular_framework.repositories.role_repository",
    "UserRepository": "fastapi_modular_framework.repositories.user_repository",
}

__all__ = [
    "DatabaseOperationError",
    "DuplicateEmailError",
    "RefreshTokenRepository",
    "RoleRepository",
    "UserRepository",
]


def __getattr__(name: str) -> Any:
    """Lazily import repository classes on first attribute access (PEP 562)."""
    module_path = _LAZY_EXPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_path), name)
    globals()[name] = value  # cache so __getattr__ runs once per name
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
