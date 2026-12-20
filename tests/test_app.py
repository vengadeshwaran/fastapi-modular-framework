"""Automated tests for FastAPI application and configuration."""

from fastapi.testclient import TestClient

from fastapi_modular_framework.core.config import settings
from fastapi_modular_framework.main import app

client = TestClient(app)


def test_root_returns_successful_response() -> None:
    """GET / should return HTTP 200 with a welcome payload."""
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "message": f"Welcome to {settings.APP_NAME}!",
        "version": settings.APP_VERSION,
    }


def test_health_check_returns_healthy_status() -> None:
    """GET /api/v1/health should return HTTP 200 with healthy status."""
    response = client.get(f"{settings.API_PREFIX}/health")

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "message": "Application is running",
        "status": "healthy",
    }


def test_app_title_and_version_configured_correctly() -> None:
    """FastAPI app metadata should match centralized settings."""
    assert app.title == settings.APP_NAME
    assert app.version == settings.APP_VERSION
    assert app.debug == settings.DEBUG
