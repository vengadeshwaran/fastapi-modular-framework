"""The test application factory: a thin, *safe* wrapper around ``create_application``.

    app = create_test_application(database_url="sqlite:///./test.db", testing=True)
    with testing_application(RATE_LIMIT_ENABLED=True) as app: ...

It reuses the framework's own bootstrap (providers, middleware, routers, exception handlers) and adds
only what tests need: safe settings, an isolated SQLite database owned by the application, provider
and binding overrides, dependency overrides, and a single ``close_test_application`` that releases
everything (providers, container, database) exactly once.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI
from sqlalchemy.engine import Engine

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.providers.database import DatabaseServiceProvider
from fastapi_modular_framework.testing.database import TestDatabase
from fastapi_modular_framework.testing.exceptions import UnsafeTestEnvironmentError
from fastapi_modular_framework.testing.providers import bindings_provider
from fastapi_modular_framework.testing.settings import assert_safe_settings, make_test_settings


@dataclass
class TestingState:
    """What a test application owns (``app.state.testing``)."""

    __test__ = False

    database: TestDatabase | None = None
    cleanups: list[Callable[[], None]] = field(default_factory=list)
    closed: bool = False


def create_test_application(
    *,
    database_url: str | None = None,
    testing: bool = True,
    settings: Settings | None = None,
    settings_overrides: Mapping[str, Any] | None = None,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
    provider_overrides: Mapping[type[ServiceProvider], type[ServiceProvider] | None] | None = None,
    bindings: Mapping[Any, Any] | None = None,
    dependency_overrides: Mapping[Callable[..., Any], Callable[..., Any]] | None = None,
    create_schema: bool = True,
    seed_roles: bool = True,
    allow_external_database: bool = False,
    **extra_settings: Any,
) -> FastAPI:
    """Build an isolated application for one test.

    ``extra_settings`` / ``settings_overrides`` are :class:`Settings` fields (``RATE_LIMIT_ENABLED=True``).
    ``provider_overrides`` swaps (or removes with ``None``) provider classes; ``bindings`` binds fakes in the
    container; ``dependency_overrides`` fills ``app.dependency_overrides``. Nothing here is global: two
    applications never share a database, container, cache, limiter or fake.
    """
    if not testing:
        raise UnsafeTestEnvironmentError("create_test_application() only builds testing applications (testing=True).")
    if settings is not None and (database_url or settings_overrides or extra_settings):
        raise ValueError("Pass either 'settings' or database_url/settings overrides, not both.")
    if settings is None:
        settings = make_test_settings(database_url, **{**(settings_overrides or {}), **extra_settings})
    assert_safe_settings(settings, allow_external_database=allow_external_database)

    state = TestingState()
    providers = list(provider_classes or PROVIDERS)
    if provider_overrides:
        unknown = [c.__name__ for c in provider_overrides if c not in providers]
        if unknown:
            raise KeyError(f"Not in the provider list: {', '.join(unknown)}")
        providers = [provider_overrides.get(c, c) for c in providers if provider_overrides.get(c, c) is not None]  # type: ignore[misc]

    url = settings.sqlalchemy_database_url
    if url.startswith("sqlite"):
        database = TestDatabase(url, create_schema=create_schema, seed_roles=seed_roles)
        state.database = database
        providers = [_database_provider(database) if c is DatabaseServiceProvider else c for c in providers]
    if bindings:
        providers.append(bindings_provider(bindings))

    try:
        app = create_application(settings, provider_classes=tuple(providers))
    except BaseException:
        if state.database is not None:
            state.database.dispose()
        raise
    app.state.testing = state
    if dependency_overrides:
        app.dependency_overrides.update(dependency_overrides)
    return app


def _database_provider(database: TestDatabase) -> type[ServiceProvider]:
    """The framework's database provider, but serving the application's own TestDatabase engine."""

    class TestDatabaseProvider(DatabaseServiceProvider):
        def _build_engine(self, _: Any) -> Engine:
            return database.engine

        def shutdown(self) -> None:  # the TestDatabase is disposed by close_test_application
            return None

    return TestDatabaseProvider


def close_test_application(app: FastAPI) -> None:
    """Release everything the application owns. Idempotent; the first failure is raised after the rest ran."""
    state: TestingState | None = getattr(app.state, "testing", None)
    if state is None or state.closed:
        return
    state.closed = True
    errors: list[BaseException] = []
    steps: list[Callable[[], None]] = [
        app.state.providers.shutdown_all,
        app.state.container.close,
        *reversed(state.cleanups),
        app.dependency_overrides.clear,
    ]
    if state.database is not None:
        steps.append(state.database.dispose)
    for step in steps:
        try:
            step()
        except BaseException as exc:  # noqa: BLE001 - every step must run; re-raised below
            errors.append(exc)
    if errors:
        raise errors[0]


@contextmanager
def testing_application(**kwargs: Any) -> Iterator[FastAPI]:
    """``create_test_application`` as a context manager that always closes the application."""
    app = create_test_application(**kwargs)
    try:
        yield app
    finally:
        close_test_application(app)


# pytest collects any imported callable named ``test*``; this helper is not a test.
testing_application.__test__ = False  # type: ignore[attr-defined]
