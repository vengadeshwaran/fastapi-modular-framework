"""{{ title }} API routes protected by JWT authentication and RBAC.

Not registered automatically: add it to ``{{ app_package }}/api/router.py``.
"""

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from {{ app_package }}.controllers.{{ snake }}_controller import (
    create_{{ snake }}_controller,
    delete_{{ snake }}_controller,
    get_{{ snake }}_controller,
    list_{{ plural }}_controller,
    update_{{ snake }}_controller,
)
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.dependencies.auth import get_current_user, require_roles
from {{ app_package }}.models.{{ snake }} import {{ name }}
from fastapi_modular_framework.models.user import User
from {{ app_package }}.schemas.{{ snake }} import {{ name }}Create, {{ name }}Response, {{ name }}Update

router = APIRouter(prefix="/{{ route_prefix }}", tags=["{{ plural_title }}"])


@router.post(
    "",
    response_model={{ name }}Response,
    status_code=status.HTTP_201_CREATED,
    summary="Create {{ title }}",
    description="Create a {{ human }} (requires admin or super_admin role).",
)
def create_{{ snake }}(
    data: {{ name }}Create,
    _: User = Depends(require_roles(["admin", "super_admin"])),
    db: Session = Depends(get_db),
) -> {{ name }}:
    """Create a {{ human }}."""
    return create_{{ snake }}_controller(data, db)


@router.get(
    "",
    response_model=list[{{ name }}Response],
    status_code=status.HTTP_200_OK,
    summary="List {{ plural_title }}",
    description="Retrieve a paginated list of {{ plural }} (authenticated users).",
)
def list_{{ plural }}(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[{{ name }}]:
    """List {{ plural }}."""
    return list_{{ plural }}_controller(db, skip=skip, limit=limit)


@router.get(
    "/{{{ snake }}_id}",
    response_model={{ name }}Response,
    status_code=status.HTTP_200_OK,
    summary="Get {{ title }}",
    description="Retrieve a {{ human }} by ID (authenticated users).",
)
def get_{{ snake }}(
    {{ snake }}_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> {{ name }}:
    """Get a {{ human }} by ID."""
    return get_{{ snake }}_controller({{ snake }}_id, db)


@router.put(
    "/{{{ snake }}_id}",
    response_model={{ name }}Response,
    status_code=status.HTTP_200_OK,
    summary="Update {{ title }}",
    description="Update a {{ human }} (requires admin or super_admin role).",
)
def update_{{ snake }}(
    {{ snake }}_id: int,
    data: {{ name }}Update,
    _: User = Depends(require_roles(["admin", "super_admin"])),
    db: Session = Depends(get_db),
) -> {{ name }}:
    """Update an existing {{ human }}."""
    return update_{{ snake }}_controller({{ snake }}_id, data, db)


@router.delete(
    "/{{{ snake }}_id}",
    status_code=status.HTTP_200_OK,
    summary="Delete {{ title }}",
    description="Delete a {{ human }} (requires super_admin role).",
)
def delete_{{ snake }}(
    {{ snake }}_id: int,
    _: User = Depends(require_roles(["super_admin"])),
    db: Session = Depends(get_db),
) -> dict[str, bool | str]:
    """Delete an existing {{ human }}."""
    return delete_{{ snake }}_controller({{ snake }}_id, db)
