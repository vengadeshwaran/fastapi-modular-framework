"""Service layer for {{ human }} business logic."""

from typing import Any


class {{ name }}NotFoundError(Exception):
    """Raised when a requested {{ human }} cannot be found."""


class {{ class_name }}:
    """Coordinates business rules for {{ plural }}."""

    # TODO: inject a {{ name }}Repository once it exists
    # (run ``python manage.py make:repository {{ name }}``).

    def list_{{ plural }}(self, skip: int = 0, limit: int = 100) -> list[Any]:
        """Return a paginated list of {{ plural }}."""
        raise NotImplementedError("list_{{ plural }} is not implemented.")

    def get_{{ snake }}(self, {{ snake }}_id: int) -> Any:
        """Return one {{ human }} or raise {{ name }}NotFoundError."""
        raise NotImplementedError("get_{{ snake }} is not implemented.")

    def create_{{ snake }}(self, data: Any) -> Any:
        """Validate business rules and create a {{ human }}."""
        raise NotImplementedError("create_{{ snake }} is not implemented.")

    def update_{{ snake }}(self, {{ snake }}_id: int, data: Any) -> Any:
        """Update an existing {{ human }}."""
        raise NotImplementedError("update_{{ snake }} is not implemented.")

    def delete_{{ snake }}(self, {{ snake }}_id: int) -> None:
        """Delete an existing {{ human }}."""
        raise NotImplementedError("delete_{{ snake }} is not implemented.")
