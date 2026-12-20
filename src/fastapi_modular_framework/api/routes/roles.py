"""RBAC Role management API routes."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.dependencies.auth import require_roles
from fastapi_modular_framework.models.role import Role
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import UserRepository
from fastapi_modular_framework.schemas.role import AssignRoleRequest, RoleResponse
from fastapi_modular_framework.services.role_service import RoleNotFoundError, RoleService
from fastapi_modular_framework.services.user_service import UserNotFoundError

router = APIRouter(prefix="/roles", tags=["RBAC Roles"])


@router.get(
    "",
    response_model=list[RoleResponse],
    status_code=status.HTTP_200_OK,
    summary="List Roles",
    description="List all RBAC roles (requires admin or super_admin role).",
)
def list_roles(
    _: User = Depends(require_roles(["admin", "super_admin"])),
    db: Session = Depends(get_db),
) -> list[Role]:
    """Return all roles for authorized administrators."""
    service = RoleService(RoleRepository(db))
    return service.list_roles()


@router.post(
    "/users/{user_id}",
    status_code=status.HTTP_200_OK,
    summary="Assign Role to User",
    description="Assign an RBAC role to a user (requires super_admin role).",
)
def assign_role_to_user(
    user_id: int,
    payload: AssignRoleRequest,
    _: User = Depends(require_roles(["super_admin"])),
    db: Session = Depends(get_db),
) -> dict[str, bool | str]:
    """Assign a role to a target user."""
    service = RoleService(RoleRepository(db), UserRepository(db))
    try:
        service.assign_role_to_user(user_id=user_id, role_name=payload.role_name)
    except (UserNotFoundError, RoleNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return {
        "success": True,
        "message": f"Role '{payload.role_name}' assigned to user {user_id}.",
    }
