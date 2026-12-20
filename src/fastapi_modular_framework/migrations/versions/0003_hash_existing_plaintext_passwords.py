"""hash existing plaintext passwords with Argon2id

Revision ID: 0003_hash_plaintext_passwords
Revises: 0002_rename_password_hash
Create Date: 2026-12-16 11:30:00.000000

"""

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa

from fastapi_modular_framework.core.security import hash_password, is_argon2id_hash

# revision identifiers, used by Alembic.
revision: str = "0003_hash_plaintext_passwords"
down_revision: str | Sequence[str] | None = "0002_rename_password_hash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def migrate_user_passwords(connection: sa.Connection) -> None:
    """Safely normalize password_hash column and hash any plaintext passwords."""
    inspector = sa.inspect(connection)
    if not inspector.has_table("users"):
        return

    columns = {col["name"] for col in inspector.get_columns("users")}
    if "password" in columns and "password_hash" not in columns:
        connection.execute(
            sa.text("ALTER TABLE users RENAME COLUMN password TO password_hash")
        )
        columns.remove("password")
        columns.add("password_hash")

    if "password_hash" not in columns:
        raise RuntimeError(
            "Cannot migrate users table: 'password_hash' column is missing."
        )

    indexes = {idx["name"] for idx in inspector.get_indexes("users")}
    if "ix_users_id" in indexes:
        connection.execute(sa.text("DROP INDEX ix_users_id"))

    rows = connection.execute(
        sa.text("SELECT id, password_hash FROM users ORDER BY id")
    ).fetchall()

    for user_id, stored_value in rows:
        if (
            stored_value is None
            or not isinstance(stored_value, str)
            or not stored_value.strip()
        ):
            raise ValueError(
                f"Cannot migrate user id={user_id}: password value is null or empty."
            )

        if is_argon2id_hash(stored_value):
            continue

        if stored_value.startswith("$argon2"):
            raise ValueError(
                f"Cannot migrate user id={user_id}: unsupported or malformed Argon2 hash."
            )

        hashed = hash_password(stored_value)
        connection.execute(
            sa.text(
                "UPDATE users SET password_hash = :password_hash WHERE id = :user_id"
            ),
            {"password_hash": hashed, "user_id": user_id},
        )


def upgrade() -> None:
    """Hash any remaining plaintext passwords in users.password_hash."""
    if context.is_offline_mode():
        raise RuntimeError(
            "Offline mode (--sql) is not supported for migration "
            "0003_hash_plaintext_passwords because it inspects existing rows "
            "and hashes plaintext passwords with Argon2id. Run "
            "`alembic upgrade head` against a live database connection."
        )
    connection = op.get_bind()
    migrate_user_passwords(connection)


def downgrade() -> None:
    """Irreversible migration: Argon2id hashes cannot be restored to plaintext."""
    raise NotImplementedError(
        "Irreversible migration: Argon2id password hashes cannot be reversed "
        "back to plaintext."
    )
