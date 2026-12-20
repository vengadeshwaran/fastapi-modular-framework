"""Tests for create_application() and container/FastAPI integration."""

from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.framework.provider import ProviderRegistry
from fastapi_modular_framework.providers import PROVIDERS
from fastapi_modular_framework.services.user_service import UserService
from tests.helpers import make_settings


def test_create_application_wires_state_and_providers() -> None:
    app = create_application(make_settings(APP_NAME="Boot Test", APP_VERSION="9.9.9"))
    assert app.title == "Boot Test"
    assert app.version == "9.9.9"
    assert isinstance(app.state.container, Container)
    registry: ProviderRegistry = app.state.providers
    assert [type(p) for p in registry.providers] == list(PROVIDERS)


def test_each_call_returns_an_independent_app_and_container() -> None:
    a, b = create_application(make_settings()), create_application(make_settings())
    assert a is not b
    assert a.state.container is not b.state.container


def test_settings_resolvable_from_container() -> None:
    settings = make_settings()
    app = create_application(settings)
    assert app.state.container.resolve(Settings) is settings


def test_routes_registered_with_prefix_and_root() -> None:
    app = create_application(make_settings(API_PREFIX="/api/v2"))
    client = TestClient(app)
    paths = set(client.get("/openapi.json").json()["paths"])
    assert {"/", "/api/v2/health", "/api/v2/auth/login", "/api/v2/users"} <= paths
    assert client.get("/").json()["message"] == "Welcome to FastAPI Learning!"
    assert client.get("/api/v2/health").status_code == 200


def test_docs_can_be_disabled() -> None:
    client = TestClient(create_application(make_settings(ENABLE_DOCS=False)))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_swagger_and_openapi_available_by_default() -> None:
    client = TestClient(create_application(make_settings()))
    assert client.get("/docs").status_code == 200
    assert "/api/v1/auth/login" in client.get("/openapi.json").json()["paths"]


def test_services_resolve_through_container_and_inject() -> None:
    app = create_application(make_settings())
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.container.override(sessionmaker, instance=factory)

    router = APIRouter()
    seen: dict[str, object] = {}

    @router.get("/_probe")
    def probe(
        service: UserService = Depends(inject(UserService)),
        db: Session = Depends(inject(Session)),
    ) -> dict[str, bool]:
        seen["db"] = db
        seen["service_db"] = service.user_repository.db
        return {"same_session": service.user_repository.db is db}

    app.include_router(router)
    response = TestClient(app).get("/_probe")
    assert response.json() == {"same_session": True}
    # Request-scoped: a second request gets a different session.
    first = seen["db"]
    TestClient(app).get("/_probe")
    assert seen["db"] is not first


def test_container_override_replaces_service_in_route() -> None:
    app = create_application(make_settings())

    class FakeUserService:
        marker = "fake"

    app.state.container.override(UserService, instance=FakeUserService())
    router = APIRouter()

    @router.get("/_fake")
    def fake(service: UserService = Depends(inject(UserService))) -> dict[str, str]:
        return {"marker": service.marker}  # type: ignore[attr-defined]

    app.include_router(router)
    assert TestClient(app).get("/_fake").json() == {"marker": "fake"}
