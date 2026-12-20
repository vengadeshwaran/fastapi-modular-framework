"""Service layer for {{ human }} business logic."""

from {{ app_package }}.models.{{ snake }} import {{ name }}
from {{ app_package }}.repositories.{{ snake }}_repository import {{ name }}Repository
from {{ app_package }}.schemas.{{ snake }} import {{ name }}Create, {{ name }}Update


class {{ name }}NotFoundError(Exception):
    """Raised when a requested {{ human }} cannot be found."""


class {{ name }}Service:
    """Coordinates business rules for {{ plural }}."""

    def __init__(self, {{ snake }}_repository: {{ name }}Repository) -> None:
        self.{{ snake }}_repository = {{ snake }}_repository

    def list_{{ plural }}(self, skip: int = 0, limit: int = 100) -> list[{{ name }}]:
        """Return a paginated list of {{ plural }}."""
        return self.{{ snake }}_repository.get_all(skip=skip, limit=limit)

    def get_{{ snake }}(self, {{ snake }}_id: int) -> {{ name }}:
        """Return one {{ human }} or raise {{ name }}NotFoundError."""
        item = self.{{ snake }}_repository.get_by_id({{ snake }}_id)
        if item is None:
            raise {{ name }}NotFoundError("{{ name }} not found.")
        return item

    def create_{{ snake }}(self, data: {{ name }}Create) -> {{ name }}:
        """Create a {{ human }}."""
        return self.{{ snake }}_repository.create(**data.model_dump())

    def update_{{ snake }}(self, {{ snake }}_id: int, data: {{ name }}Update) -> {{ name }}:
        """Apply the fields present in ``data`` to an existing {{ human }}."""
        item = self.get_{{ snake }}({{ snake }}_id)
        updates = data.model_dump(exclude_unset=True)
        return self.{{ snake }}_repository.update(item, updates)

    def delete_{{ snake }}(self, {{ snake }}_id: int) -> None:
        """Delete an existing {{ human }}."""
        item = self.get_{{ snake }}({{ snake }}_id)
        self.{{ snake }}_repository.delete(item)
