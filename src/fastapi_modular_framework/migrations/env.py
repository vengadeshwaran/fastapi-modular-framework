"""Alembic environment of the framework migrations; the work is shared with project scopes (STEP 9 Phase 3.2)."""

from alembic import context

from fastapi_modular_framework.migrations.runtime import run_from_context

run_from_context(context)
