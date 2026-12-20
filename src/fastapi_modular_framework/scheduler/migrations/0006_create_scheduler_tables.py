"""create scheduler_locks and scheduler_runs tables (database lock backend and history)

Revision ID: 0006_create_scheduler_tables
Revises: 0005_create_queue_tables
Create Date: 2026-12-17 10:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0006_create_scheduler_tables"
down_revision: str | Sequence[str] | None = "0005_create_queue_tables"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the tables used by the scheduler's database locks and history."""
    op.create_table(
        "scheduler_locks",
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("owner", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_index("ix_scheduler_locks_expires_at", "scheduler_locks", ["expires_at"])

    op.create_table(
        "scheduler_runs",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("task_name", sa.String(length=100), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("failure_category", sa.String(length=32), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scheduler_runs_task_name_started", "scheduler_runs", ["task_name", "started_at"])
    op.create_index("ix_scheduler_runs_started_at", "scheduler_runs", ["started_at"])


def downgrade() -> None:
    """Drop the scheduler tables (history and any held locks are lost)."""
    op.drop_index("ix_scheduler_runs_started_at", table_name="scheduler_runs")
    op.drop_index("ix_scheduler_runs_task_name_started", table_name="scheduler_runs")
    op.drop_table("scheduler_runs")
    op.drop_index("ix_scheduler_locks_expires_at", table_name="scheduler_locks")
    op.drop_table("scheduler_locks")
