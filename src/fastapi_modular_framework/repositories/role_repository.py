"""Repository layer for Role and UserRole database operations."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.models.role import Role, UserRole
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError


class RoleRepository:
    """Encapsulates SQLAlchemy queries for roles and user-role assignments."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_name(self, name: str) -> Role | None:
        """Retrieve a role by unique name."""
        stmt = select(Role).where(Role.name == name)
        return self.db.execute(stmt).scalar_one_or_none()

    def get_all(self) -> list[Role]:
        """Retrieve all roles ordered by ID."""
        stmt = select(Role).order_by(Role.id)
        return list(self.db.execute(stmt).scalars().all())

    def get_or_create(
        self,
        name: str,
        description: str | None = None,
        *,
        commit: bool = True,
    ) -> Role:
        """Return existing role by name or create it if missing."""
        existing = self.get_by_name(name)
        if existing is not None:
            return existing

        role = Role(name=name, description=description)
        try:
            self.db.add(role)
            if commit:
                self.db.commit()
                self.db.refresh(role)
            else:
                self.db.flush()
            return role
        except IntegrityError:
            self.db.rollback()
            existing = self.get_by_name(name)
            if existing is not None:
                return existing
            raise DatabaseOperationError("Failed to create role.")
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to create role.") from exc

    def assign_role_to_user(
        self,
        user_id: int,
        role_id: int,
        *,
        commit: bool = True,
    ) -> None:
        """Assign a role to a user if not already assigned."""
        existing_stmt = select(UserRole).where(
            UserRole.user_id == user_id,
            UserRole.role_id == role_id,
        )
        if self.db.execute(existing_stmt).scalar_one_or_none() is not None:
            return

        user_role = UserRole(user_id=user_id, role_id=role_id)
        try:
            self.db.add(user_role)
            if commit:
                self.db.commit()
            else:
                self.db.flush()
        except IntegrityError:
            self.db.rollback()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to assign role to user.") from exc
