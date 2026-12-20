"""Authentication helpers that run the *real* JWT and RBAC code with test secrets.

    client = authenticated_client(app, user_id=1, role="admin")
    client.get_json("/api/v1/users")

* Users are created through the application's own repositories in the application's own test
  database, roles are the framework's RBAC roles (``super_admin``, ``admin``, ``manager``, ``user``).
* Tokens are signed with the test application's settings (the obvious test secret), in the exact
  claim format production uses, so ``get_current_user`` / ``require_roles`` validate them normally.
* Nothing is bypassed: an unauthenticated request is rejected exactly as in production.
"""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
import jwt
from sqlalchemy.orm import Session, sessionmaker

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.core.security import ACCESS_TOKEN_TYPE, REFRESH_TOKEN_TYPE, hash_password, hash_token
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.services.role_service import DEFAULT_ROLES
from fastapi_modular_framework.testing.exceptions import TestingError
from fastapi_modular_framework.testing.http import HTTPTestClient

ROLES = tuple(name for name, _ in DEFAULT_ROLES)
DEFAULT_PASSWORD = "TestPassw0rd!"


@lru_cache(maxsize=1)
def _default_password_hash() -> str:
    return hash_password(DEFAULT_PASSWORD)  # Argon2 is slow on purpose: hash the shared test password once


class TestTokens:
    """Signs test tokens with one settings object (the test application's)."""

    __test__ = False

    def __init__(self, settings: Settings) -> None:
        if settings.ENVIRONMENT != "testing":
            raise TestingError("TestTokens only works with ENVIRONMENT='testing' settings.")
        self._secret = settings.JWT_SECRET_KEY.get_secret_value()
        self._algorithm = settings.JWT_ALGORITHM
        self._access_ttl = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
        self._refresh_ttl = timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

    def _encode(self, claims: dict[str, Any], secret: str | None = None) -> str:
        return jwt.encode(claims, secret or self._secret, algorithm=self._algorithm)

    def _claims(self, subject: int | str, kind: str, lifetime: timedelta, **extra: Any) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        return {"sub": str(subject), "type": kind, "iat": now, "exp": now + lifetime, **extra}

    def access(self, user_id: int | str, *, expires_in: timedelta | None = None) -> str:
        return self._encode(self._claims(user_id, ACCESS_TOKEN_TYPE, expires_in or self._access_ttl))

    def expired(self, user_id: int | str, *, kind: str = ACCESS_TOKEN_TYPE) -> str:
        """A correctly signed token that expired a minute ago."""
        extra = {"jti": str(uuid4())} if kind == REFRESH_TOKEN_TYPE else {}
        return self._encode(self._claims(user_id, kind, timedelta(seconds=-60), **extra))

    def refresh(self, user_id: int | str, *, jti: str | None = None, expires_in: timedelta | None = None) -> tuple[str, str, datetime]:
        """``(token, jti, expires_at)`` like :func:`fastapi_modular_framework.core.security.create_refresh_token`."""
        claims = self._claims(user_id, REFRESH_TOKEN_TYPE, expires_in or self._refresh_ttl, jti=jti or str(uuid4()))
        return self._encode(claims), claims["jti"], claims["exp"]

    def wrong_signature(self, user_id: int | str) -> str:
        """Well-formed but signed with a different secret."""
        return self._encode(self._claims(user_id, ACCESS_TOKEN_TYPE, self._access_ttl), secret="another-" + self._secret)

    def malformed(self) -> str:
        return "not.a.jwt"

    def missing_claims(self) -> str:
        return self._encode({"sub": "1"})

    def wrong_type(self, user_id: int | str) -> str:
        """A refresh token presented where an access token is required."""
        return self.refresh(user_id)[0]


def create_user(
    session: Session,
    *,
    role: str | None = "user",
    roles: tuple[str, ...] | list[str] | None = None,
    user_id: int | None = None,
    email: str | None = None,
    name: str = "Test User",
    active: bool = True,
    password: str | None = None,
) -> User:
    """Create a user holding ``role`` (or several ``roles``; custom role names are created on demand)."""
    wanted = list(roles) if roles is not None else ([role] if role else [])
    role_repo = RoleRepository(session)
    user = User(
        name=name,
        email=email or f"user{user_id or uuid4().hex[:8]}@example.com",
        password_hash=hash_password(password) if password else _default_password_hash(),
        is_active=active,
    )
    if user_id is not None:
        user.id = user_id
    session.add(user)
    session.commit()
    descriptions = dict(DEFAULT_ROLES)
    for name_ in wanted:
        record = role_repo.get_or_create(name=name_, description=descriptions.get(name_, "Test role"))
        role_repo.assign_role_to_user(user.id, record.id)
    session.refresh(user)
    return user


def store_refresh_token(session: Session, user_id: int, tokens: TestTokens, **kwargs: Any) -> str:
    """Persist a refresh token record (hashed, like production) and return the token."""
    token, jti, expires_at = tokens.refresh(user_id, **kwargs)
    RefreshTokenRepository(session).create(user_id=user_id, token_jti=jti, token_hash=hash_token(token), expires_at=expires_at)
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class AuthHelper:
    """Authentication helpers bound to one test application."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.settings: Settings = app.state.settings
        self.tokens = TestTokens(self.settings)

    def _session(self) -> Session:
        return self.app.state.container.resolve(sessionmaker)()

    def user(self, role: str | None = "user", **kwargs: Any) -> User:
        with self._session() as session:
            return create_user(session, role=role, **kwargs)

    def headers(self, user: User | int, **kwargs: Any) -> dict[str, str]:
        return bearer(self.tokens.access(user.id if isinstance(user, User) else user, **kwargs))

    def client(self, role: str | None = "user", *, user_id: int | None = None, **kwargs: Any) -> HTTPTestClient:
        """A client authenticated as a (new or existing) user holding ``role``."""
        with self._session() as session:
            user = session.get(User, user_id) if user_id is not None else None
            if user is None:
                user = create_user(session, role=role, user_id=user_id, **kwargs)
        client = HTTPTestClient(self.app)
        client.headers.update(self.headers(user))
        client.user = user  # type: ignore[attr-defined]
        return client

    def anonymous_client(self) -> HTTPTestClient:
        return HTTPTestClient(self.app)


def authenticated_client(app: FastAPI, *, user_id: int | None = None, role: str | None = "user", **kwargs: Any) -> HTTPTestClient:
    """``authenticated_client(app, user_id=1, role="admin")`` - see :class:`AuthHelper`."""
    return AuthHelper(app).client(role, user_id=user_id, **kwargs)
