"""rename password to password_hash and drop redundant pk index

Revision ID: 0002_rename_password_hash
Revises: 0001_create_users
Create Date: 2026-12-16 10:40:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0002_rename_password_hash"
down_revision: str | Sequence[str] | None = "0001_create_users"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Rename users.password to users.password_hash and drop redundant id index."""
    op.alter_column(
        "users",
        "password",
        new_column_name="password_hash",
        existing_type=sa.String(length=255),
        existing_nullable=False,
    )
    op.drop_index(op.f("ix_users_id"), table_name="users")


def downgrade() -> None:
    """Restore users.password column name and ix_users_id index."""
    op.create_index(op.f("ix_users_id"), "users", ["id"], unique=False)
    op.alter_column(
        "users",
        "password_hash",
        new_column_name="password",
        existing_type=sa.String(length=255),
        existing_nullable=False,
    )
