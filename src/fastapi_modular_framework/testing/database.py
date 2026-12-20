"""Database helpers for tests (SQLAlchemy 2.0, SQLite).

    with database_session() as session:          # fresh in-memory database, schema created, rolled back/closed after
        ...

    db = TestDatabase()                          # explicit control
    with db.session() as s: ...                  # committed work persists inside this TestDatabase
    with db.rollback_session() as s: ...         # everything done in the block is undone afterwards
    db.clear()                                   # delete all rows, keep the schema
    db.dispose()                                 # drop the schema and close the engine

SQLite versus PostgreSQL (what these tests cannot tell you)
-----------------------------------------------------------
* SQLite is dynamically typed (no enforced ``VARCHAR`` length, no native boolean/``timestamptz``;
  datetimes come back naive), so type/length bugs can pass here and fail on PostgreSQL.
* Locking and isolation differ (one writer at a time, no ``SELECT ... FOR UPDATE``, no row-level
  concurrency semantics), so concurrency-sensitive code needs a PostgreSQL run.
* Partial-index / ``ON CONFLICT`` / JSONB / array / server-side-function features are PostgreSQL-only.
* ``ALTER TABLE`` support is limited: migrations are checked here only by :func:`check_migrations`.
Run the suite against PostgreSQL in CI as well for anything database-specific.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import tempfile

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.testing.exceptions import UnsafeTestEnvironmentError
from fastapi_modular_framework.testing.settings import IN_MEMORY_URL


def _is_memory(url: str) -> bool:
    database = make_url(url).database
    return database in (None, "", ":memory:") or "mode=memory" in url


def create_test_engine(database_url: str = IN_MEMORY_URL) -> Engine:
    """An engine for a *SQLite* test database. In-memory databases share one connection (``StaticPool``)
    so every session sees the same data, and foreign keys are enforced like on PostgreSQL."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise UnsafeTestEnvironmentError("create_test_engine() only creates SQLite engines.")
    options: dict[str, object] = {"connect_args": {"check_same_thread": False}}
    if _is_memory(database_url):
        options["poolclass"] = StaticPool
    engine = create_engine(database_url, **options)

    @event.listens_for(engine, "connect")
    def _configure_connection(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        # pysqlite's default transaction handling breaks SAVEPOINT/rollback semantics (SQLAlchemy docs,
        # "Serializable isolation / Savepoints / Transactional DDL"): take control of BEGIN ourselves.
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _emit_begin(connection):  # type: ignore[no-untyped-def]
        connection.exec_driver_sql("BEGIN")

    return engine


def load_all_models() -> None:
    """Import every model module so ``Base.metadata`` knows all tables (users, queue, scheduler, notifications)."""
    import fastapi_modular_framework.models  # noqa: F401
    import fastapi_modular_framework.notifications.models  # noqa: F401
    import fastapi_modular_framework.queue.models  # noqa: F401
    import fastapi_modular_framework.scheduler.models  # noqa: F401


class TestDatabase:
    """One isolated database: engine + session factory + schema lifecycle."""

    __test__ = False  # not a pytest test class

    def __init__(self, url: str = IN_MEMORY_URL, *, create_schema: bool = True, seed_roles: bool = False) -> None:
        self.url = url
        self.engine = create_test_engine(url)
        self.session_factory: sessionmaker[Session] = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self._disposed = False
        load_all_models()
        if create_schema:
            self.create_schema()
        if seed_roles:
            self.seed_roles()

    # -- schema -----------------------------------------------------------------------------
    def create_schema(self) -> None:
        Base.metadata.create_all(self.engine)

    def drop_schema(self) -> None:
        Base.metadata.drop_all(self.engine)

    def seed_roles(self) -> None:
        """Create the framework's default RBAC roles (idempotent)."""
        from fastapi_modular_framework.repositories.role_repository import RoleRepository
        from fastapi_modular_framework.services.role_service import RoleService

        with self.session() as session:
            RoleService(RoleRepository(session)).ensure_default_roles()

    def clear(self) -> None:
        """Delete every row from every table (children first), keeping the schema."""
        with self.engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())

    # -- sessions -----------------------------------------------------------------------------
    @contextmanager
    def session(self) -> Iterator[Session]:
        """A session that is always closed. Commit what you want to keep."""
        session = self.session_factory()
        try:
            yield session
        finally:
            session.close()

    @contextmanager
    def rollback_session(self) -> Iterator[Session]:
        """A session whose work is undone when the block ends - even if the code under test commits.

        The session joins an outer transaction using SAVEPOINTs, so ``commit()`` inside the block
        only releases a savepoint.
        """
        connection = self.engine.connect()
        outer = connection.begin()
        session = Session(
            bind=connection, autoflush=False, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            session.close()
            if outer.is_active:
                outer.rollback()
            connection.close()

    def dispose(self) -> None:
        """Drop the schema (for in-memory/file databases this is the full cleanup) and close the engine. Idempotent."""
        if self._disposed:
            return
        self._disposed = True
        try:
            self.drop_schema()
        finally:
            self.engine.dispose()

    def __enter__(self) -> "TestDatabase":
        return self

    def __exit__(self, *_: object) -> None:
        self.dispose()

    def __repr__(self) -> str:
        return f"TestDatabase(backend={make_url(self.url).get_backend_name()!r}, memory={_is_memory(self.url)})"


@contextmanager
def database_session(*, seed_roles: bool = False, rollback: bool = True) -> Iterator[Session]:
    """A session on a brand-new in-memory database (schema created, disposed afterwards)."""
    with TestDatabase(seed_roles=seed_roles) as db:
        manager = db.rollback_session() if rollback else db.session()
        with manager as session:
            yield session


def check_migrations(settings: Settings | None = None, *, directory: Path | None = None) -> str:
    """Run ``alembic upgrade head`` on a scratch SQLite file and return the resulting revision.

    The project's migrations and the real database are never touched: a temporary database file is
    used and removed. ``alembic/env.py`` reads the application settings, so the environment variable
    ``DATABASE_URL`` is pointed at the scratch file for the duration of the call.
    """
    import os

    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from fastapi_modular_framework.core import config as app_config

    workdir = directory or Path(tempfile.mkdtemp(prefix="migration-check-"))
    scratch = workdir / "migrations.db"
    previous_env = os.environ.get("DATABASE_URL")
    previous_settings = app_config.settings
    os.environ["DATABASE_URL"] = f"sqlite:///{scratch}"
    app_config.get_settings.cache_clear()
    app_config.settings = app_config.get_settings()
    try:
        config = Config("alembic.ini")
        command.upgrade(config, "head")
        engine = create_engine(f"sqlite:///{scratch}")
        try:
            with engine.connect() as connection:
                current = MigrationContext.configure(connection).get_current_revision()
        finally:
            engine.dispose()
        head = ScriptDirectory.from_config(config).get_current_head()
        if current != head:
            raise AssertionError(f"Migrations ended at {current!r}, expected head {head!r}.")
        return str(current)
    finally:
        if previous_env is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_env
        app_config.get_settings.cache_clear()
        app_config.settings = previous_settings
        scratch.unlink(missing_ok=True)
        if directory is None:
            workdir.rmdir()
