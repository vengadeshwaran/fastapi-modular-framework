"""The modules chosen for {{ title }} are active, and the project's providers replace the framework's."""

from fastapi.testclient import TestClient

from config.settings import get_project_settings
from {{ package }}.main import app

EXPECTED_MODULES = {{ modules_tuple }}
PROJECT_PROVIDERS = {{ provider_names_tuple }}


def test_enabled_modules_are_active() -> None:
    assert tuple(app.state.active_modules.active) == EXPECTED_MODULES
    assert tuple(get_project_settings().FRAMEWORK_MODULES) == EXPECTED_MODULES


def test_project_providers_are_used() -> None:
    with TestClient(app):
        names = {type(provider).__name__ for provider in app.state.providers.providers}
    assert set(PROJECT_PROVIDERS) <= names
