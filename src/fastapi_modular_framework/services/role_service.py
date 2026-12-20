"""Service layer for RBAC role management."""

from fastapi_modular_framework.models.role import Role
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import UserRepository
from fastapi_modular_framework.services.user_service import UserNotFoundError

DEFAULT_ROLES: tuple[tuple[str, str], ...] = (
    ("super_admin", "Full system administrator"),
    ("admin", "Application administrator"),
    ("manager", "Team or resource manager"),
    ("user", "Standard authenticated user"),
)


class RoleNotFoundError(Exception):
    """Raised when a requested role does not exist."""


class RoleService:
    """Business logic for RBAC roles and user-role assignments."""

    def __init__(
        self,
        role_repository: RoleRepository,
        user_repository: UserRepository | None = None,
    ) -> None:
        self.role_repository = role_repository
        self.user_repository = user_repository

    def ensure_default_roles(self) -> None:
        """Ensure the default RBAC roles exist in the database."""
        for name, description in DEFAULT_ROLES:
            self.role_repository.get_or_create(name=name, description=description)

    def list_roles(self) -> list[Role]:
        """Return all available RBAC roles."""
        return self.role_repository.get_all()

    def assign_role_to_user(self, user_id: int, role_name: str) -> None:
        """Assign an existing role to an existing user."""
        if self.user_repository is None:
            raise RuntimeError("UserRepository is required for role assignment.")

        user = self.user_repository.get_by_id(user_id)
        if user is None:
            raise UserNotFoundError(f"User with ID {user_id} was not found.")

        role = self.role_repository.get_by_name(role_name)
        if role is None:
            raise RoleNotFoundError(f"Role '{role_name}' was not found.")

        self.role_repository.assign_role_to_user(user_id=user.id, role_id=role.id)
