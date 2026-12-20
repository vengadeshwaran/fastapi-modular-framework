"""Opt-in pytest fixtures. Nothing is registered automatically - import what you need.

    # conftest.py
    from fastapi_modular_framework.testing.fixtures import test_app, test_client, admin_client, db_session   # explicit, per name
    # or everything:
    pytest_plugins = ["fastapi_modular_framework.testing.fixtures"]

Each fixture is function-scoped, builds its own objects and cleans them up, so tests never share mutable state.
Customise the application by overriding the ``app_options`` fixture in your own conftest/test module:

    @pytest.fixture
    def app_options():
        return {"RATE_LIMIT_ENABLED": True}

Fakes are plain objects: a fixture creates one, and ``app_bindings`` decides (explicitly) which of them are
bound into the application - overriding a fixture never changes production wiring by surprise.
"""

from collections.abc import Iterator
from typing import Any

from fastapi import FastAPI
import pytest
from sqlalchemy.orm import Session

from fastapi_modular_framework.testing.application import close_test_application, create_test_application
from fastapi_modular_framework.testing.authentication import AuthHelper
from fastapi_modular_framework.testing.database import TestDatabase
from fastapi_modular_framework.testing.fakes import (
    FakeCache,
    FakeEventDispatcher,
    FakeNotificationManager,
    FakeQueue,
    FakeRateLimiter,
    FakeScheduler,
    FakeStorage,
)
from fastapi_modular_framework.testing.http import HTTPTestClient


@pytest.fixture
def app_options() -> dict[str, Any]:
    """Settings overrides for ``test_app``. Override this fixture to change them."""
    return {}


@pytest.fixture
def app_bindings() -> dict[Any, Any]:
    """Container bindings (``{Token: instance}``) for ``test_app``. Empty unless you override it."""
    return {}


@pytest.fixture
def test_app(app_options: dict[str, Any], app_bindings: dict[Any, Any]) -> Iterator[FastAPI]:
    app = create_test_application(bindings=app_bindings or None, **app_options)
    try:
        yield app
    finally:
        close_test_application(app)


@pytest.fixture
def test_client(test_app: FastAPI) -> Iterator[HTTPTestClient]:
    """Unauthenticated client (lifespan started and stopped)."""
    with HTTPTestClient(test_app) as client:
        yield client


@pytest.fixture
def auth(test_app: FastAPI) -> AuthHelper:
    return AuthHelper(test_app)


@pytest.fixture
def authenticated_client(auth: AuthHelper) -> HTTPTestClient:
    """A signed-in regular user."""
    return auth.client("user")


@pytest.fixture
def user_client(auth: AuthHelper) -> HTTPTestClient:
    return auth.client("user")


@pytest.fixture
def manager_client(auth: AuthHelper) -> HTTPTestClient:
    return auth.client("manager")


@pytest.fixture
def admin_client(auth: AuthHelper) -> HTTPTestClient:
    return auth.client("admin")


@pytest.fixture
def super_admin_client(auth: AuthHelper) -> HTTPTestClient:
    return auth.client("super_admin")


@pytest.fixture
def test_database() -> Iterator[TestDatabase]:
    with TestDatabase(seed_roles=True) as database:
        yield database


@pytest.fixture
def db_session(test_database: TestDatabase) -> Iterator[Session]:
    """A session whose changes are rolled back after the test (even if the code under test commits)."""
    with test_database.rollback_session() as session:
        yield session


@pytest.fixture
def fake_cache() -> FakeCache:
    return FakeCache()


@pytest.fixture
def fake_queue() -> Iterator[FakeQueue]:
    queue = FakeQueue()
    yield queue
    queue.clear()


@pytest.fixture
def fake_events() -> FakeEventDispatcher:
    return FakeEventDispatcher()


@pytest.fixture
def fake_notifications() -> FakeNotificationManager:
    return FakeNotificationManager()


@pytest.fixture
def fake_storage() -> Iterator[FakeStorage]:
    storage = FakeStorage()
    yield storage
    storage.clear()


@pytest.fixture
def fake_scheduler() -> FakeScheduler:
    return FakeScheduler()


@pytest.fixture
def fake_rate_limiter() -> FakeRateLimiter:
    return FakeRateLimiter()
