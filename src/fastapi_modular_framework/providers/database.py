"""Database provider: per-application engine, session factory and sessions.

Each application instance gets its own engine built from *its* settings, so
two apps in one process can talk to different databases. Engines are created
lazily on first use (never at import or registration) and disposed on
application shutdown.
"""

from collections.abc import Generator

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from fastapi_modular_framework.database.session import create_db_engine, create_session_factory
from fastapi_modular_framework.framework.container import Resolver
from fastapi_modular_framework.framework.provider import ServiceProvider


class DatabaseServiceProvider(ServiceProvider):
    """Binds Engine (singleton), sessionmaker (singleton), Session (scoped)."""

    _engine: Engine | None = None

    def register(self) -> None:
        self.container.singleton(Engine, self._build_engine)
        self.container.singleton(
            sessionmaker, lambda r: create_session_factory(r.resolve(Engine))
        )
        self.container.scoped(Session, self._session)

    def shutdown(self) -> None:
        """Dispose the engine this provider created (closes pooled connections)."""
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None

    def _build_engine(self, _: Resolver) -> Engine:
        # Settings are the app's own, so no global state is involved.
        self._engine = create_db_engine(self.settings)  # type: ignore[arg-type]
        return self._engine

    @staticmethod
    def _session(resolver: Resolver) -> Generator[Session, None, None]:
        """One session per scope, closed when the scope closes."""
        session = resolver.resolve(sessionmaker)()
        try:
            yield session
        finally:
            session.close()
