"""Service layer for authentication, JWT issuance, and atomic token rotation."""

from datetime import datetime, timezone
import logging

from sqlalchemy.exc import SQLAlchemyError

from fastapi_modular_framework.core.config import Settings, settings as default_settings
from fastapi_modular_framework.core.security import (
    REFRESH_TOKEN_TYPE,
    TokenError,
    create_access_token,
    create_refresh_token,
    credential_version,
    decode_token,
    dummy_password_hash,
    hash_password,
    hash_token,
    password_needs_rehash,
    verify_password,
)
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import DuplicateEmailError, UserRepository
from fastapi_modular_framework.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from fastapi_modular_framework.services.user_service import UserAlreadyExistsError

logger = logging.getLogger(__name__)


class InvalidCredentialsError(Exception):
    """Raised when login credentials are invalid."""


class InactiveUserError(Exception):
    """Raised when an inactive user attempts authentication."""


class InvalidAuthTokenError(Exception):
    """Raised when a token is invalid or expired."""


class RevokedTokenError(Exception):
    """Raised when a revoked refresh token is presented."""


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize a naive or aware datetime to UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


class AuthService:
    """Coordinates user registration, login, atomic token rotation, and logout."""

    def __init__(
        self,
        user_repository: UserRepository,
        role_repository: RoleRepository,
        refresh_token_repository: RefreshTokenRepository,
        settings: Settings | None = None,
    ) -> None:
        # The owning application's settings (JWT secret, lifetimes); process-wide ones if omitted.
        self.settings = settings or default_settings
        self.user_repository = user_repository
        self.role_repository = role_repository
        self.refresh_token_repository = refresh_token_repository

    def register(self, data: RegisterRequest) -> User:
        """Atomically create a new user and assign the default 'user' role."""
        if self.user_repository.get_by_email(data.email) is not None:
            raise UserAlreadyExistsError(
                f"A user with email '{data.email}' already exists."
            )

        password_hash = hash_password(data.password, settings=self.settings)
        db = self.user_repository.db
        try:
            user = self.user_repository.create(
                name=data.name,
                email=data.email,
                password_hash=password_hash,
                is_active=True,
                commit=False,
            )
            default_role = self.role_repository.get_or_create(
                name="user",
                description="Standard authenticated user",
                commit=False,
            )
            self.role_repository.assign_role_to_user(
                user_id=user.id,
                role_id=default_role.id,
                commit=False,
            )
            db.commit()
            db.refresh(user)
            return user
        except DuplicateEmailError as exc:
            db.rollback()
            raise UserAlreadyExistsError(
                f"A user with email '{data.email}' already exists."
            ) from exc
        except Exception:
            db.rollback()
            raise

    def _issue_token_pair(
        self,
        user: User,
        *,
        commit: bool = True,
    ) -> TokenResponse:
        """Issue an access token and persist a hashed refresh token."""
        access_token = create_access_token(
            subject=user.id,
            settings=self.settings,
            credential_version=credential_version(user.password_hash, user.email, settings=self.settings),
        )
        refresh_token, jti, expires_at = create_refresh_token(subject=user.id, settings=self.settings)

        self.refresh_token_repository.create(
            user_id=user.id,
            token_jti=jti,
            token_hash=hash_token(refresh_token),
            expires_at=expires_at,
            commit=commit,
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            expires_in=self.settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    def _upgrade_password_hash(self, user: User, password: str) -> None:
        """After a successful login, re-hash with the configured Argon2 parameters if the stored hash is weaker.

        Best effort: a failure here must never block a correct login. Sessions are not touched.
        """
        if not password_needs_rehash(user.password_hash, settings=self.settings):
            return
        db = self.user_repository.db
        try:
            user.password_hash = hash_password(password, settings=self.settings)
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.warning("Could not upgrade a password hash during login; it will be retried at the next login.")

    def login(self, data: LoginRequest) -> TokenResponse:
        """Authenticate a user and issue access and refresh tokens."""
        user = self.user_repository.get_by_email(data.email)
        # An unknown address is verified against a fixed dummy hash, so "no such user" and "wrong password" cost the
        # same and look the same (otherwise response time reveals which addresses are registered).
        stored = user.password_hash if user is not None else dummy_password_hash(settings=self.settings)
        valid = verify_password(data.password, stored, settings=self.settings)
        if user is None or not valid:
            raise InvalidCredentialsError("Invalid email or password.")

        if not user.is_active:
            raise InactiveUserError("User account is inactive.")

        self._upgrade_password_hash(user, data.password)
        return self._issue_token_pair(user, commit=True)

    def refresh(self, refresh_token: str) -> TokenResponse:
        """Atomically revoke the presented refresh token and issue a rotated pair."""
        try:
            payload = decode_token(
                refresh_token, expected_type=REFRESH_TOKEN_TYPE, settings=self.settings
            )
        except TokenError as exc:
            raise InvalidAuthTokenError(str(exc)) from exc

        db = self.refresh_token_repository.db
        token_record = self.refresh_token_repository.get_by_token_hash(
            hash_token(refresh_token),
            for_update=True,
        )
        if token_record is None or token_record.token_jti != payload.get("jti"):
            raise InvalidAuthTokenError("Refresh token is not recognized.")

        if token_record.revoked_at is not None:
            self.refresh_token_repository.revoke_all_for_user(token_record.user_id)
            raise RevokedTokenError("Refresh token has been revoked.")

        if _ensure_utc(token_record.expires_at) <= datetime.now(timezone.utc):
            raise InvalidAuthTokenError("Refresh token has expired.")

        user = self.user_repository.get_by_id(token_record.user_id)
        if user is None:
            raise InvalidAuthTokenError("User associated with token no longer exists.")
        if not user.is_active:
            raise InactiveUserError("User account is inactive.")

        try:
            revoked = self.refresh_token_repository.revoke_if_active(
                token_record.id,
                commit=False,
            )
            if not revoked:
                db.rollback()
                self.refresh_token_repository.revoke_all_for_user(token_record.user_id)
                raise RevokedTokenError("Refresh token has been revoked.")

            token_pair = self._issue_token_pair(user, commit=False)
            db.commit()
            return token_pair
        except RevokedTokenError:
            raise
        except Exception:
            db.rollback()
            raise

    def logout(self, refresh_token: str) -> None:
        """Revoke the provided refresh token so it cannot be reused."""
        try:
            payload = decode_token(
                refresh_token, expected_type=REFRESH_TOKEN_TYPE, settings=self.settings
            )
        except TokenError as exc:
            raise InvalidAuthTokenError(str(exc)) from exc

        token_record = self.refresh_token_repository.get_by_token_hash(
            hash_token(refresh_token),
            for_update=True,
        )
        if token_record is None or token_record.token_jti != payload.get("jti"):
            raise InvalidAuthTokenError("Refresh token is not recognized.")

        if not self.refresh_token_repository.revoke_if_active(
            token_record.id,
            commit=True,
        ):
            raise RevokedTokenError("Refresh token has already been revoked.")

    def logout_all(self, user: User) -> int:
        """Revoke every refresh token of ``user`` (the caller's own account); returns how many were active.

        Access tokens already issued stay valid until they expire (ACCESS_TOKEN_EXPIRE_MINUTES): invalidating them
        at once would need a per-user token version column, which is a schema change reserved for a later phase.
        """
        return self.refresh_token_repository.revoke_all_for_user(user.id, commit=True)
