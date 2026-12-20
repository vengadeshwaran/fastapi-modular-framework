"""create notifications table (database notification channel)

Revision ID: 0007_create_notifications_table
Revises: 0006_create_scheduler_tables
Create Date: 2026-12-18 10:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0007_create_notifications_table"
down_revision: str | Sequence[str] | None = "0006_create_scheduler_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table used by the database notification channel."""
    op.create_table(
        "notifications",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("notifiable_type", sa.String(length=64), nullable=False),
        sa.Column("notifiable_id", sa.String(length=64), nullable=False),
        sa.Column("type", sa.String(length=100), nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_notifications_recipient", "notifications", ["notifiable_type", "notifiable_id", "read_at", "created_at"]
    )
    op.create_index("ix_notifications_type", "notifications", ["type"])


def downgrade() -> None:
    """Drop the notifications table (all stored notifications are lost)."""
    op.drop_index("ix_notifications_type", table_name="notifications")
    op.drop_index("ix_notifications_recipient", table_name="notifications")
    op.drop_table("notifications")
