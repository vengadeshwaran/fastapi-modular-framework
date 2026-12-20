"""Reusable FastAPI authentication and RBAC authorization dependencies."""

from collections.abc import Callable, Sequence
import hmac

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.core.security import ACCESS_TOKEN_TYPE, TokenError, credential_version, decode_token
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.user_repository import UserRepository

bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    """Build a standard 401 Unauthorized exception with Bearer challenge."""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _authenticate_credentials(
    credentials: HTTPAuthorizationCredentials,
    db: Session,
    settings: Settings | None = None,
) -> User:
    """Validate Bearer JWT access token and return the active User."""
    try:
        payload = decode_token(
            credentials.credentials,
            expected_type=ACCESS_TOKEN_TYPE,
            settings=settings,
        )
    except TokenError as exc:
        raise _unauthorized(str(exc)) from exc

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise _unauthorized("Invalid token subject.") from exc

    user = UserRepository(db).get_by_id(user_id)
    if user is None:
        raise _unauthorized("Authentication credentials are invalid.")
    if not user.is_active:
        raise _unauthorized("User account is inactive.")

    claimed = payload.get("cv")
    if claimed is not None:
        # The token was issued for other credentials (password or e-mail changed since): it is no longer valid.
        expected = credential_version(user.password_hash, user.email, settings=settings)
        if not isinstance(claimed, str) or not hmac.compare_digest(claimed, expected):
            raise _unauthorized("Authentication credentials are invalid.")
    # Tokens without a "cv" claim were issued before this check existed; they stay valid until they expire.

    return user


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Require a valid Bearer access token and return the authenticated user."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Authentication credentials were not provided.")
    return _authenticate_credentials(credentials, db, request.app.state.settings)


def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User | None:
    """Return the authenticated user if a Bearer token is provided, else None."""
    if credentials is None:
        return None
    if credentials.scheme.lower() != "bearer":
        raise _unauthorized("Invalid authentication scheme.")
    return _authenticate_credentials(credentials, db, request.app.state.settings)


def require_authenticated_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """Explicit dependency alias requiring an active authenticated user."""
    return current_user


def require_roles(allowed_roles: Sequence[str]) -> Callable[..., User]:
    """Return a dependency enforcing that the user holds at least one allowed role."""
    required = set(allowed_roles)

    def _role_checker(current_user: User = Depends(get_current_user)) -> User:
        user_roles = {role.name for role in current_user.roles}
        if not user_roles.intersection(required):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return current_user

    return _role_checker
