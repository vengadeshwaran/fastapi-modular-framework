"""Controller layer for user endpoints."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.exceptions import DatabaseException
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.user_repository import DatabaseOperationError, UserRepository
from fastapi_modular_framework.schemas.user import UserCreate, UserUpdate
from fastapi_modular_framework.services.authorization import AuthorizationError, authorize_user_update, is_admin
from fastapi_modular_framework.services.user_service import (
    UserAlreadyExistsError,
    UserNotFoundError,
    UserService,
)

ADMIN_ROLES = {"admin", "super_admin"}


def _get_user_service(db: Session, settings: Settings | None = None) -> UserService:
    """Build a UserService backed by a UserRepository."""
    return UserService(UserRepository(db), settings)


def _is_admin(user: User) -> bool:
    """Return True if the user holds an admin or super_admin role (rank rules live in services.authorization)."""
    return is_admin(user)


def create_user_controller(user_data: UserCreate, db: Session, settings: Settings | None = None) -> User:
    """Handle user creation requests."""
    service = _get_user_service(db, settings)
    try:
        return service.create_user(user_data)
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc


def list_users_controller(db: Session, skip: int = 0, limit: int = 100) -> list[User]:
    """Handle listing users."""
    service = _get_user_service(db)
    return service.list_users(skip=skip, limit=limit)


def get_user_controller(
    user_id: int,
    current_user: User,
    db: Session,
) -> User:
    """Handle fetching a single user by ID with ownership or admin check."""
    if current_user.id != user_id and not _is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this user.",
        )

    service = _get_user_service(db)
    try:
        return service.get_user(user_id)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


def update_user_controller(
    user_id: int,
    user_data: UserUpdate,
    current_user: User,
    db: Session,
    settings: Settings | None = None,
) -> User:
    """Handle updating an existing user; the role-rank policy is enforced here, on the server."""
    if current_user.id != user_id and not is_admin(current_user):
        # Not an administrator: refuse before looking the target up, so ids cannot be probed.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update this user.",
        )

    service = _get_user_service(db, settings)
    try:
        target = service.get_user(user_id)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    try:
        authorize_user_update(current_user, target, user_data.model_fields_set)
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    try:
        return service.update_user(user_id, user_data)
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc


def delete_user_controller(user_id: int, db: Session) -> dict[str, bool | str]:
    """Handle deleting an existing user."""
    service = _get_user_service(db)
    try:
        service.delete_user(user_id)
        return {
            "success": True,
            "message": "User deleted successfully",
        }
    except UserNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc
