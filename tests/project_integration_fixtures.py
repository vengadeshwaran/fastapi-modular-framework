"""Factories used by tests/test_project_integration.py (dotted-path targets of the project integration)."""

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry, resolve_activation
from fastapi_modular_framework.framework.provider import ServiceProvider
from tests.helpers import make_settings


class MarkerProvider(ServiceProvider):
    """A project provider: records that it ran, on the application only."""

    def register(self) -> None:
        self.app.state.marker = "project-provider"


def with_marker(settings: Settings) -> tuple[type[ServiceProvider], ...]:
    plan = resolve_activation(settings, ModuleRegistry(MANIFEST))
    return (*plan.provider_classes(), MarkerProvider)


def returns_garbage(settings: Settings) -> tuple[object, ...]:
    return (object(),)


def raises_with_secret(settings: Settings) -> tuple[type[ServiceProvider], ...]:
    raise RuntimeError("TOP-SECRET-VALUE")


def project_settings() -> Settings:
    return make_settings(APP_NAME="From Factory", FRAMEWORK_MODULES=["core", "cache"])


def wrong_settings() -> object:
    return object()


NOT_CALLABLE = 5
