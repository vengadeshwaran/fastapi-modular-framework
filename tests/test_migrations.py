"""Automated tests for password migration safety and idempotency."""

import importlib.util
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from fastapi_modular_framework.core.security import hash_password, is_argon2id_hash, verify_password

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "fastapi_modular_framework"
    / "migrations"
    / "versions"
    / "0003_hash_existing_plaintext_passwords.py"
)
_SPEC = importlib.util.spec_from_file_location(
    "migration_0003_hash_plaintext_passwords",
    _MIGRATION_PATH,
)
assert _SPEC is not None and _SPEC.loader is not None
migration_0003 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(migration_0003)


def _create_legacy_users_table(engine: Engine) -> None:
    """Create a legacy State A users table with a plaintext password column."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    password VARCHAR(255) NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX ix_users_id ON users (id)"))


def _create_modern_users_table(engine: Engine) -> None:
    """Create a State B users table already using password_hash."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )


def test_old_plaintext_password_migration_and_record_preservation(
    tmp_path: Path,
) -> None:
    """State A: renames password -> password_hash, hashes plaintext, keeps data."""
    db_file = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_legacy_users_table(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (id, name, email, password, is_active, created_at, updated_at)
                VALUES
                    (10, 'Alice', 'alice@example.com', 'plainSecret1', 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00'),
                    (20, 'Bob', 'bob@example.com', 'plainSecret2', 0, '2026-01-02 12:30:00', '2026-01-02 12:30:00')
                """
            )
        )

    with engine.begin() as conn:
        migration_0003.migrate_user_passwords(conn)

    inspector = inspect(engine)
    columns = {col["name"] for col in inspector.get_columns("users")}
    indexes = {idx["name"] for idx in inspector.get_indexes("users")}
    assert "password" not in columns
    assert "password_hash" in columns
    assert "ix_users_id" not in indexes

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, name, email, password_hash, is_active, created_at, updated_at "
                "FROM users ORDER BY id"
            )
        ).fetchall()

    assert len(rows) == 2

    assert rows[0][0] == 10
    assert rows[0][1] == "Alice"
    assert rows[0][2] == "alice@example.com"
    assert is_argon2id_hash(rows[0][3]) is True
    assert rows[0][3] != "plainSecret1"
    assert verify_password("plainSecret1", rows[0][3]) is True
    assert rows[0][4] == 1
    assert str(rows[0][5]) == "2026-01-01 00:00:00"

    assert rows[1][0] == 20
    assert rows[1][1] == "Bob"
    assert rows[1][2] == "bob@example.com"
    assert is_argon2id_hash(rows[1][3]) is True
    assert verify_password("plainSecret2", rows[1][3]) is True
    assert rows[1][4] == 0


def test_existing_argon2id_hash_not_rehashed(tmp_path: Path) -> None:
    """State B: existing Argon2id hashes are preserved byte-for-byte."""
    db_file = tmp_path / "modern.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_modern_users_table(engine)

    existing_hash = hash_password("AlreadyHashed!99")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (id, name, email, password_hash, is_active, created_at, updated_at)
                VALUES (1, 'Charlie', 'charlie@example.com', :ph, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')
                """
            ),
            {"ph": existing_hash},
        )

    with engine.begin() as conn:
        migration_0003.migrate_user_passwords(conn)

    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT password_hash FROM users WHERE id = 1")
        ).scalar_one()

    assert stored == existing_hash
    assert verify_password("AlreadyHashed!99", stored) is True


def test_rerunning_migration_does_not_corrupt_data(tmp_path: Path) -> None:
    """Running migrate_user_passwords multiple times is safe and idempotent."""
    db_file = tmp_path / "idempotent.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_modern_users_table(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (id, name, email, password_hash, is_active, created_at, updated_at)
                VALUES (1, 'Dana', 'dana@example.com', 'InitialPlaintext', 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')
                """
            )
        )

    with engine.begin() as conn:
        migration_0003.migrate_user_passwords(conn)

    with engine.connect() as conn:
        first_hash = conn.execute(
            text("SELECT password_hash FROM users WHERE id = 1")
        ).scalar_one()

    with engine.begin() as conn:
        migration_0003.migrate_user_passwords(conn)

    with engine.connect() as conn:
        second_hash = conn.execute(
            text("SELECT password_hash FROM users WHERE id = 1")
        ).scalar_one()

    assert first_hash == second_hash
    assert verify_password("InitialPlaintext", second_hash) is True


@pytest.mark.parametrize(
    "bad_value",
    [
        "",
        "   ",
        "$argon2id$invalid",
        "$argon2i$v=19$m=65536,t=3,p=4$c29tZXNhbHQ$hash",
    ],
)
def test_invalid_or_unsupported_passwords_fail_safely(
    tmp_path: Path,
    bad_value: str,
) -> None:
    """Invalid or malformed password values fail without exposing values or partial writes."""
    db_file = tmp_path / "invalid.db"
    engine = create_engine(f"sqlite:///{db_file}")
    _create_modern_users_table(engine)

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (id, name, email, password_hash, is_active, created_at, updated_at)
                VALUES
                    (1, 'Valid', 'valid@example.com', 'ValidPlain123', 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00'),
                    (2, 'Broken', 'broken@example.com', :bad_val, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')
                """
            ),
            {"bad_val": bad_value},
        )

    with pytest.raises(ValueError) as exc_info:
        with engine.begin() as conn:
            migration_0003.migrate_user_passwords(conn)

    assert "id=2" in str(exc_info.value)
    if bad_value.strip():
        assert bad_value not in str(exc_info.value)

    # Transaction rolled back: row 1 was not partially mutated
    with engine.connect() as conn:
        row1_val = conn.execute(
            text("SELECT password_hash FROM users WHERE id = 1")
        ).scalar_one()
    assert row1_val == "ValidPlain123"


def test_null_password_fails_safely(tmp_path: Path) -> None:
    """NULL password values fail safely with a clear error."""
    db_file = tmp_path / "null_pw.db"
    engine = create_engine(f"sqlite:///{db_file}")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(100) NOT NULL,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NULL
                )
                """
            )
        )
        conn.execute(
            text(
                "INSERT INTO users (id, name, email, password_hash) "
                "VALUES (7, 'NullUser', 'null@example.com', NULL)"
            )
        )

    with pytest.raises(ValueError, match="id=7"):
        with engine.begin() as conn:
            migration_0003.migrate_user_passwords(conn)


def test_downgrade_is_explicitly_irreversible() -> None:
    """Downgrade must raise NotImplementedError instead of corrupting hashes."""
    with pytest.raises(NotImplementedError, match="Irreversible migration"):
        migration_0003.downgrade()


def test_alembic_upgrade_head_on_isolated_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full Alembic upgrade chain (0001 -> 0002 -> 0003) succeeds on isolated DB."""
    db_file = tmp_path / "alembic_e2e.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")

    # Clear cached settings so alembic/env.py picks up the isolated test URL
    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    app_config.settings = app_config.get_settings()

    try:
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")

        engine = create_engine(f"sqlite:///{db_file}")
        inspector = inspect(engine)
        columns = {col["name"] for col in inspector.get_columns("users")}
        assert "password_hash" in columns
        assert "password" not in columns
    finally:
        app_config.get_settings.cache_clear()
        app_config.settings = app_config.get_settings()


def test_alembic_offline_mode_rejected_for_0003(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline mode (--sql) must fail clearly for data migration 0003."""
    db_file = tmp_path / "offline_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")

    from fastapi_modular_framework.core import config as app_config

    app_config.get_settings.cache_clear()
    app_config.settings = app_config.get_settings()

    try:
        alembic_cfg = Config("alembic.ini")
        with pytest.raises(RuntimeError, match="Offline mode"):
            command.upgrade(alembic_cfg, "head", sql=True)
    finally:
        app_config.get_settings.cache_clear()
        app_config.settings = app_config.get_settings()
