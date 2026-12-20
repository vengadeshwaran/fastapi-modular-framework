"""Per-application database infrastructure and the FastAPI session dependency.

Nothing here reads global settings or creates a connection at import time:
``create_db_engine`` / ``create_session_factory`` build objects from the
:class:`Settings` they are given, and ``DatabaseServiceProvider`` registers
them in each application's own container.
"""

from collections.abc import Generator
import logging

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.integration import inject

logger = logging.getLogger(__name__)


def create_db_engine(settings: Settings) -> Engine:
    """Create an engine for ``settings`` (no connection is opened yet)."""
    url = settings.sqlalchemy_database_url
    options: dict[str, object] = {"pool_pre_ping": True, "echo": False}
    if make_url(url).get_backend_name() == "postgresql":
        options.update(pool_size=5, max_overflow=10)
    return create_engine(url, **options)


def create_session_factory(engine: Engine) -> "sessionmaker[Session]":
    """Create the session factory bound to ``engine``."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def get_db(db: Session = Depends(inject(Session))) -> Generator[Session, None, None]:
    """Yield the request-scoped session of the *current application*.

    The session comes from the app's own container (so it uses that app's
    session factory) and is closed by the request scope. Overriding this
    dependency via ``app.dependency_overrides`` keeps working as before.
    """
    try:
        yield db
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Database session error occurred; transaction rolled back.")
        raise
