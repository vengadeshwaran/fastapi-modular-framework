"""Repository layer for User database operations."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.core.emails import normalize_email
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError

# DatabaseOperationError is re-exported so existing
# ``from fastapi_modular_framework.repositories.user_repository import DatabaseOperationError``
# imports keep working.
__all__ = ["DatabaseOperationError", "DuplicateEmailError", "UserRepository"]


class DuplicateEmailError(Exception):
    """Raised when a unique email constraint is violated in the database."""


class UserRepository:
    """Encapsulates all SQLAlchemy queries and transactions for User."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self,
        *,
        name: str,
        email: str,
        password_hash: str,
        is_active: bool = True,
        commit: bool = True,
    ) -> User:
        """Persist a new user record, optionally deferring commit to caller."""
        user = User(
            name=name,
            email=normalize_email(email),
            password_hash=password_hash,
            is_active=is_active,
        )
        try:
            self.db.add(user)
            if commit:
                self.db.commit()
                self.db.refresh(user)
            else:
                self.db.flush()
            return user
        except IntegrityError as exc:
            self.db.rollback()
            raise DuplicateEmailError("Email address is already registered.") from exc
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to create user record.") from exc

    def get_by_id(self, user_id: int) -> User | None:
        """Retrieve a user by primary key ID."""
        stmt = select(User).where(User.id == user_id)
        return self.db.execute(stmt).scalar_one_or_none()

    def get_by_email(self, email: str) -> User | None:
        """Retrieve a user by e-mail address, ignoring case and surrounding whitespace.

        Rows stored before addresses were normalised may contain upper-case letters, so the comparison is
        ``lower(email) = :normalized``. If historical rows differ only by case (the collision Phase 3's
        ``lower(email)`` unique index will forbid), the exact-match row wins, then the oldest: the result is
        deterministic and never an error.
        """
        wanted = normalize_email(email)
        stmt = (
            select(User)
            .where(func.lower(User.email) == wanted)
            .order_by((User.email == wanted).desc(), User.id)
            .limit(1)
        )
        return self.db.execute(stmt).scalars().first()

    def get_all(self, skip: int = 0, limit: int = 100) -> list[User]:
        """Retrieve a paginated list of users."""
        stmt = select(User).offset(skip).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def update(self, user: User, updates: dict[str, object], *, commit: bool = True) -> User:
        """Update specified fields on an existing user record (``commit=False`` flushes only; the caller commits)."""
        for field, value in updates.items():
            setattr(user, field, normalize_email(value) if field == "email" and isinstance(value, str) else value)
        try:
            if commit:
                self.db.commit()
                self.db.refresh(user)
            else:
                self.db.flush()
            return user
        except IntegrityError as exc:
            self.db.rollback()
            raise DuplicateEmailError("Email address is already registered.") from exc
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to update user record.") from exc

    def delete(self, user: User) -> None:
        """Delete an existing user record from the database."""
        try:
            self.db.delete(user)
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to delete user record.") from exc
