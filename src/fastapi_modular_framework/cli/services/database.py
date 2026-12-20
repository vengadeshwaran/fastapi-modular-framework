"""Database connectivity helpers for the CLI (uses the app's own configuration)."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError

from fastapi_modular_framework.core.config import Settings, get_settings
from fastapi_modular_framework.database.session import create_db_engine
from fastapi_modular_framework.cli.utils.errors import DatabaseConnectionError

_BACKEND_LABELS = {
    "postgresql": "PostgreSQL",
    "sqlite": "SQLite",
    "mysql": "MySQL",
    "mariadb": "MariaDB",
}


# Top-level module names of common DBAPI drivers. Used to tell "driver not
# installed" apart from an unrelated ImportError (e.g. a broken migration).
KNOWN_DRIVER_MODULES = frozenset(
    {
        "psycopg",
        "psycopg2",
        "psycopg_binary",
        "pg8000",
        "asyncpg",
        "pymysql",
        "MySQLdb",
        "mysql",
        "aiomysql",
        "aiosqlite",
        "pysqlite2",
        "oracledb",
        "cx_Oracle",
        "pyodbc",
    }
)


def is_missing_driver_error(exc: BaseException) -> bool:
    """True if ``exc`` is an ImportError for a known database driver module."""
    if not isinstance(exc, ImportError):
        return False
    return (getattr(exc, "name", None) or "").split(".")[0] in KNOWN_DRIVER_MODULES


def safe_connection_error(exc: BaseException) -> str:
    """Describe a failure without echoing driver messages (they can contain
    hosts, user names or fragments of connection strings)."""
    if isinstance(exc, ImportError):
        return (
            "The database driver for your DATABASE_URL is not installed "
            f"({type(exc).__name__}). Install the project requirements "
            "(pip install -r requirements.txt) or the driver your URL names."
        )
    return (
        f"Could not connect to the database ({type(exc).__name__}). "
        f"Check the host, port, database name and credentials in your environment."
    )


def import_error_to_cli_error(exc: ImportError) -> DatabaseConnectionError:
    """Translate an ImportError raised while preparing a connection.

    Only a genuinely missing database driver is reported as such; any other
    import failure gets a neutral message. Neither message contains the
    exception text, URLs or credentials. Callers chain the original with
    ``raise ... from exc``.
    """
    if is_missing_driver_error(exc):
        return DatabaseConnectionError(safe_connection_error(exc))
    return DatabaseConnectionError(
        f"Could not prepare the database connection: an unexpected import "
        f"failure occurred ({type(exc).__name__})."
    )


def backend_label(settings: Settings) -> str:
    """Human-readable database backend name (never includes credentials)."""
    backend = make_url(settings.sqlalchemy_database_url).get_backend_name()
    return _BACKEND_LABELS.get(backend, backend)


@contextmanager
def temporary_engine(settings: Settings | None = None) -> Iterator[Engine]:
    """Yield an engine built from the app settings and always dispose it."""
    engine = create_db_engine(settings or get_settings())
    try:
        yield engine
    finally:
        engine.dispose()


def check_connection(settings: Settings | None = None) -> str:
    """Run ``SELECT 1``; return the backend label or raise a safe error."""
    settings = settings or get_settings()
    try:
        with temporary_engine(settings) as engine, engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except ImportError as exc:
        # The driver is imported while the engine is created. The original
        # stays attached as __cause__ but its text is never shown.
        raise import_error_to_cli_error(exc) from exc
    except (SQLAlchemyError, OSError) as exc:
        raise DatabaseConnectionError(safe_connection_error(exc)) from exc
    return backend_label(settings)
