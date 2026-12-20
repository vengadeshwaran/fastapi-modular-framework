"""User API routes protected by JWT authentication and RBAC."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.controllers.user_controller import (
    create_user_controller,
    delete_user_controller,
    get_user_controller,
    list_users_controller,
    update_user_controller,
)
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.dependencies.auth import get_current_user, require_roles
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.schemas.user import UserCreate, UserResponse, UserUpdate

router = APIRouter(prefix="/users", tags=["Users"])


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create User",
    description="Create a new user account (requires admin or super_admin role).",
)
def create_user(
    request: Request,
    user_data: UserCreate,
    _: User = Depends(require_roles(["admin", "super_admin"])),
    db: Session = Depends(get_db),
) -> User:
    """Create a new user."""
    return create_user_controller(user_data, db, request.app.state.settings)


@router.get(
    "",
    response_model=list[UserResponse],
    status_code=status.HTTP_200_OK,
    summary="List Users",
    description="Retrieve a paginated list of users (requires admin or super_admin role).",
)
def list_users(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    _: User = Depends(require_roles(["admin", "super_admin"])),
    db: Session = Depends(get_db),
) -> list[User]:
    """List all users."""
    return list_users_controller(db, skip=skip, limit=limit)


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get User",
    description="Retrieve a user profile (own profile or admin/super_admin).",
)
def get_user(
    user_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    """Get a user by ID."""
    return get_user_controller(user_id, current_user, db)


@router.put(
    "/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update User",
    description=("Update a user. Own profile: name, email, password. Admin: the name of a standard user. "
                 "Super admin: any field of an admin or standard user. Changing a password, email or "
                 "activation status ends the account's sessions."),
)
def update_user(
    request: Request,
    user_id: int,
    user_data: UserUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    """Update an existing user."""
    return update_user_controller(user_id, user_data, current_user, db, request.app.state.settings)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete User",
    description="Delete an existing user by ID (requires super_admin role).",
)
def delete_user(
    user_id: int,
    _: User = Depends(require_roles(["super_admin"])),
    db: Session = Depends(get_db),
) -> dict[str, bool | str]:
    """Delete an existing user."""
    return delete_user_controller(user_id, db)
