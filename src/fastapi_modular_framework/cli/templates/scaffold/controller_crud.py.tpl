"""Controller layer for {{ human }} endpoints."""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from fastapi_modular_framework.framework.exceptions import DatabaseException
from {{ app_package }}.models.{{ snake }} import {{ name }}
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError
from {{ app_package }}.repositories.{{ snake }}_repository import {{ name }}Repository
from {{ app_package }}.schemas.{{ snake }} import {{ name }}Create, {{ name }}Update
from {{ app_package }}.services.{{ snake }}_service import {{ name }}NotFoundError, {{ name }}Service


def _get_{{ snake }}_service(db: Session) -> {{ name }}Service:
    """Build a {{ name }}Service backed by a {{ name }}Repository."""
    return {{ name }}Service({{ name }}Repository(db))


def list_{{ plural }}_controller(
    db: Session,
    skip: int = 0,
    limit: int = 100,
) -> list[{{ name }}]:
    """Handle listing {{ plural }}."""
    return _get_{{ snake }}_service(db).list_{{ plural }}(skip=skip, limit=limit)


def get_{{ snake }}_controller({{ snake }}_id: int, db: Session) -> {{ name }}:
    """Handle fetching a single {{ human }} by ID."""
    try:
        return _get_{{ snake }}_service(db).get_{{ snake }}({{ snake }}_id)
    except {{ name }}NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


def create_{{ snake }}_controller(data: {{ name }}Create, db: Session) -> {{ name }}:
    """Handle {{ human }} creation requests."""
    try:
        return _get_{{ snake }}_service(db).create_{{ snake }}(data)
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc


def update_{{ snake }}_controller(
    {{ snake }}_id: int,
    data: {{ name }}Update,
    db: Session,
) -> {{ name }}:
    """Handle updating an existing {{ human }}."""
    try:
        return _get_{{ snake }}_service(db).update_{{ snake }}({{ snake }}_id, data)
    except {{ name }}NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc


def delete_{{ snake }}_controller({{ snake }}_id: int, db: Session) -> dict[str, bool | str]:
    """Handle deleting an existing {{ human }}."""
    try:
        _get_{{ snake }}_service(db).delete_{{ snake }}({{ snake }}_id)
    except {{ name }}NotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DatabaseOperationError as exc:
        raise DatabaseException() from exc
    return {
        "success": True,
        "message": "{{ name }} deleted successfully",
    }
