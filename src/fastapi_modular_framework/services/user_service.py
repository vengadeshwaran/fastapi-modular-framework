"""Service layer for User business logic."""

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.core.emails import normalize_email
from fastapi_modular_framework.core.security import hash_password
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
from fastapi_modular_framework.repositories.user_repository import DuplicateEmailError, UserRepository
from fastapi_modular_framework.schemas.user import UserCreate, UserUpdate


class UserAlreadyExistsError(Exception):
    """Raised when attempting to register or assign a duplicate email."""


class UserNotFoundError(Exception):
    """Raised when a requested user cannot be found."""


class UserService:
    """Coordinates business rules and password hashing for user management."""

    def __init__(self, user_repository: UserRepository, settings: Settings | None = None) -> None:
        self.user_repository = user_repository
        self.settings = settings  # the owning application's settings (Argon2 parameters); process-wide if omitted

    def create_user(self, user_data: UserCreate) -> User:
        """Hash password, validate email uniqueness, and create a user."""
        if self.user_repository.get_by_email(user_data.email) is not None:
            raise UserAlreadyExistsError(
                f"A user with email '{user_data.email}' already exists."
            )
        password_hash = hash_password(user_data.password, settings=self.settings)
        try:
            return self.user_repository.create(
                name=user_data.name,
                email=user_data.email,
                password_hash=password_hash,
                is_active=user_data.is_active,
            )
        except DuplicateEmailError as exc:
            raise UserAlreadyExistsError(
                f"A user with email '{user_data.email}' already exists."
            ) from exc

    def get_user(self, user_id: int) -> User:
        """Fetch a user by ID or raise UserNotFoundError."""
        user = self.user_repository.get_by_id(user_id)
        if user is None:
            raise UserNotFoundError(f"User with ID {user_id} was not found.")
        return user

    def list_users(self, skip: int = 0, limit: int = 100) -> list[User]:
        """Return a paginated list of users."""
        return self.user_repository.get_all(skip=skip, limit=limit)

    def update_user(self, user_id: int, user_data: UserUpdate) -> User:
        """Validate update data, hash password if provided, and update user."""
        user = self.get_user(user_id)
        if user_data.email is not None:
            existing = self.user_repository.get_by_email(user_data.email)
            if existing is not None and existing.id != user.id:
                raise UserAlreadyExistsError(
                    f"A user with email '{user_data.email}' already exists."
                )

        updates = user_data.model_dump(exclude_unset=True)
        raw_password = updates.pop("password", None)
        if raw_password is not None:
            updates["password_hash"] = hash_password(str(raw_password), settings=self.settings)

        # A changed password or e-mail, or a deactivation, ends every session of the account. The revocation is part of
        # the same transaction as the update: either both are stored or neither is.
        revoke = (
            "password_hash" in updates
            or ("email" in updates and normalize_email(str(updates["email"])) != normalize_email(user.email))
            or updates.get("is_active") is False
        )
        db = self.user_repository.db
        try:
            self.user_repository.update(user, updates, commit=not revoke)
            if revoke:
                RefreshTokenRepository(db).revoke_all_for_user(user.id, commit=False)
                db.commit()
                db.refresh(user)
            return user
        except DuplicateEmailError as exc:
            db.rollback()
            raise UserAlreadyExistsError(
                f"A user with email '{user_data.email}' already exists."
            ) from exc
        except Exception:
            db.rollback()
            raise

    def delete_user(self, user_id: int) -> None:
        """Delete an existing user by ID."""
        user = self.get_user(user_id)
        self.user_repository.delete(user)
