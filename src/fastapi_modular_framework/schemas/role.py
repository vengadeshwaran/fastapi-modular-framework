"""Pydantic v2 schemas for RBAC roles."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RoleResponse(BaseModel):
    """Public representation of an RBAC role."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    created_at: datetime


class AssignRoleRequest(BaseModel):
    """Request payload for assigning a role to a user."""

    role_name: str = Field(..., min_length=1, max_length=50)
