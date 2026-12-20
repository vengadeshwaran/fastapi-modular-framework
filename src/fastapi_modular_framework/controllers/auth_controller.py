"""Controller layer for authentication endpoints."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.framework.exceptions import DatabaseException
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import DatabaseOperationError, UserRepository
from fastapi_modular_framework.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
)
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.services.auth_service import (
    AuthService,
    InactiveUserError,
    InvalidAuthTokenError,
    InvalidCredentialsError,
    RevokedTokenError,
)
from fastapi_modular_framework.services.user_service import UserAlreadyExistsError


def _get_auth_service(db: Session, settings: Settings | None = None) -> AuthService:
    """Build an AuthService with its required repositories."""
    return AuthService(
        user_repository=UserRepository(db),
        role_repository=RoleRepository(db),
        refresh_token_repository=RefreshTokenRepository(db),
        settings=settings,
    )


def register_controller(data: RegisterRequest, db: Session, settings: Settings | None = None) -> User:
    """Handle user registration requests."""
    service = _get_auth_service(db, settings)
    try:
        return service.register(data)
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc


def login_controller(data: LoginRequest, db: Session, settings: Settings | None = None) -> TokenResponse:
    """Handle user login requests."""
    service = _get_auth_service(db, settings)
    try:
        return service.login(data)
    except (InvalidCredentialsError, InactiveUserError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def refresh_controller(data: RefreshTokenRequest, db: Session, settings: Settings | None = None) -> TokenResponse:
    """Handle refresh token rotation requests."""
    service = _get_auth_service(db, settings)
    try:
        return service.refresh(data.refresh_token)
    except (InvalidAuthTokenError, RevokedTokenError, InactiveUserError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def logout_controller(data: LogoutRequest, db: Session, settings: Settings | None = None) -> dict[str, bool | str]:
    """Handle logout requests by revoking the refresh token."""
    service = _get_auth_service(db, settings)
    try:
        service.logout(data.refresh_token)
        return {
            "success": True,
            "message": "Successfully logged out",
        }
    except (InvalidAuthTokenError, RevokedTokenError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def logout_all_controller(current_user: User, db: Session, settings: Settings | None = None) -> dict[str, bool | str | int]:
    """Revoke every session of the authenticated user (never anyone else's)."""
    try:
        revoked = _get_auth_service(db, settings).logout_all(current_user)
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc
    return {"success": True, "message": "All sessions were logged out", "revoked": revoked}


def me_controller(current_user: User) -> User:
    """Return the currently authenticated user."""
    return current_user
