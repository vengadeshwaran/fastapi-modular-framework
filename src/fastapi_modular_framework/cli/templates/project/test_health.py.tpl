"""Smoke tests for {{ title }}: startup, health and OpenAPI."""

from fastapi.testclient import TestClient

from config.settings import get_project_settings
from {{ package }}.main import app

PREFIX = get_project_settings().API_PREFIX


def test_framework_health_endpoint() -> None:
    with TestClient(app) as client:  # runs the startup and shutdown lifecycle
        response = client.get(f"{PREFIX}/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_application_health_details() -> None:
    with TestClient(app) as client:
        response = client.get(f"{PREFIX}/health/app")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["app"] == get_project_settings().APP_NAME


def test_openapi_documents_the_routes() -> None:
    with TestClient(app) as client:
        response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert f"{PREFIX}/health" in paths and f"{PREFIX}/health/app" in paths


def test_swagger_ui_is_served() -> None:
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 200
