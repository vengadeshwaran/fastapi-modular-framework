"""Core database exports and connection utilities."""

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database.session import create_db_engine, create_session_factory, get_db


def check_database_connection(engine: Engine) -> bool:
    """Return True if ``engine``'s database responds to a simple query."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False


__all__ = [
    "Base",
    "check_database_connection",
    "create_db_engine",
    "create_session_factory",
    "get_db",
]
