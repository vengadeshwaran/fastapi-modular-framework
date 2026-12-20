"""Controller layer for {{ human }} endpoints."""

from typing import Any

from sqlalchemy.orm import Session

# TODO: replace ``Any`` with Pydantic schemas from {{ app_package }}/schemas and delegate to
# the {{ name }}Service, as the framework's user controller does.


def list_{{ plural }}_controller(
    db: Session,
    skip: int = 0,
    limit: int = 100,
) -> list[Any]:
    """Handle listing {{ plural }}."""
    raise NotImplementedError("list_{{ plural }}_controller is not implemented.")


def get_{{ snake }}_controller({{ snake }}_id: int, db: Session) -> Any:
    """Handle fetching a single {{ human }} by ID."""
    raise NotImplementedError("get_{{ snake }}_controller is not implemented.")


def create_{{ snake }}_controller(data: Any, db: Session) -> Any:
    """Handle {{ human }} creation requests."""
    raise NotImplementedError("create_{{ snake }}_controller is not implemented.")


def update_{{ snake }}_controller({{ snake }}_id: int, data: Any, db: Session) -> Any:
    """Handle updating an existing {{ human }}."""
    raise NotImplementedError("update_{{ snake }}_controller is not implemented.")


def delete_{{ snake }}_controller({{ snake }}_id: int, db: Session) -> dict[str, bool | str]:
    """Handle deleting an existing {{ human }}."""
    raise NotImplementedError("delete_{{ snake }}_controller is not implemented.")
