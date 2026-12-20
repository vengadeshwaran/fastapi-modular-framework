"""Repository layer for {{ name }} database operations."""

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from {{ app_package }}.models.{{ snake }} import {{ name }}
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError


class {{ class_name }}:
    """Encapsulates all SQLAlchemy queries and transactions for {{ name }}."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def create(self, **values: object) -> {{ name }}:
        """Persist a new {{ human }}."""
        {{ snake }} = {{ name }}(**values)
        try:
            self.db.add({{ snake }})
            self.db.commit()
            self.db.refresh({{ snake }})
            return {{ snake }}
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to create {{ human }} record.") from exc

    def get_by_id(self, {{ snake }}_id: int) -> {{ name }} | None:
        """Retrieve a {{ human }} by primary key ID."""
        stmt = select({{ name }}).where({{ name }}.id == {{ snake }}_id)
        return self.db.execute(stmt).scalar_one_or_none()

    def get_all(self, skip: int = 0, limit: int = 100) -> list[{{ name }}]:
        """Retrieve a paginated list of {{ plural }}."""
        stmt = select({{ name }}).order_by({{ name }}.id).offset(skip).limit(limit)
        return list(self.db.execute(stmt).scalars().all())

    def update(self, {{ snake }}: {{ name }}, updates: dict[str, object]) -> {{ name }}:
        """Update specified fields on an existing {{ human }}."""
        for field, value in updates.items():
            setattr({{ snake }}, field, value)
        try:
            self.db.commit()
            self.db.refresh({{ snake }})
            return {{ snake }}
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to update {{ human }} record.") from exc

    def delete(self, {{ snake }}: {{ name }}) -> None:
        """Delete an existing {{ human }}."""
        try:
            self.db.delete({{ snake }})
            self.db.commit()
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to delete {{ human }} record.") from exc
