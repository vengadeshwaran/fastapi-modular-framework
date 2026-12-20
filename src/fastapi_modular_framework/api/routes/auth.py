"""Authentication API routes."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.controllers.auth_controller import (
    login_controller,
    logout_all_controller,
    logout_controller,
    me_controller,
    refresh_controller,
    register_controller,
)
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.dependencies.auth import get_current_user
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.schemas.auth import (
    AuthUserResponse,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


async def login_account_rate_limit(request: Request, response: Response, data: LoginRequest) -> None:
    """Second login bucket, keyed by the normalised e-mail (the IP-based bucket is applied by the middleware).

    A no-op unless RATE_LIMIT_ENABLED; the rate-limiting package is imported only when it is.
    """
    if not request.app.state.settings.RATE_LIMIT_ENABLED:
        return
    from fastapi_modular_framework.rate_limiting.dependencies import rate_limit_account

    await rate_limit_account(request, response, data.email, "login")


@router.post(
    "/register",
    response_model=AuthUserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register User",
    description="Register a new user account with Argon2id password hashing.",
)
def register(
    request: Request,
    data: RegisterRequest,
    db: Session = Depends(get_db),
) -> User:
    """Register a new user."""
    return register_controller(data, db, request.app.state.settings)


@router.post(
    "/login",
    dependencies=[Depends(login_account_rate_limit)],
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Login",
    description="Authenticate with email and password to receive JWT tokens.",
)
def login(
    request: Request,
    data: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate a user and return access and refresh tokens."""
    return login_controller(data, db, request.app.state.settings)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Refresh Token",
    description="Rotate a valid refresh token for a new access and refresh token pair.",
)
def refresh_token(
    request: Request,
    data: RefreshTokenRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Refresh JWT tokens using refresh token rotation."""
    return refresh_controller(data, db, request.app.state.settings)


@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    summary="Logout",
    description="Revoke the current refresh token session.",
)
def logout(
    request: Request,
    data: LogoutRequest,
    db: Session = Depends(get_db),
) -> dict[str, bool | str]:
    """Revoke the provided refresh token."""
    return logout_controller(data, db, request.app.state.settings)


@router.post(
    "/logout-all",
    status_code=status.HTTP_200_OK,
    summary="Logout Everywhere",
    description=(
        "Revoke every refresh token of the authenticated user. Access tokens already issued remain valid "
        "until they expire (ACCESS_TOKEN_EXPIRE_MINUTES)."
    ),
)
def logout_all(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool | str | int]:
    """Revoke all sessions of the current user."""
    return logout_all_controller(current_user, db, request.app.state.settings)


@router.get(
    "/me",
    response_model=AuthUserResponse,
    status_code=status.HTTP_200_OK,
    summary="Current User",
    description="Return the profile and roles of the currently authenticated user.",
)
def get_me(
    current_user: User = Depends(get_current_user),
) -> User:
    """Get the currently authenticated user."""
    return me_controller(current_user)
