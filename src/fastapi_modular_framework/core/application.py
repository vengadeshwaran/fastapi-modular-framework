"""Application bootstrap: the single place the FastAPI app is assembled.

Order of operations in :func:`create_application`:

1. resolve settings (environment-aware, validated)
2. configure logging
3. create the FastAPI instance + DI container (``app.state``)
4. register providers (``register()`` then ``boot()``)
5. register exception handlers
6. register middleware
7. register routers

On shutdown (FastAPI lifespan) providers are shut down in reverse order and
the container releases singleton resources, so e.g. each app disposes its own
database engine.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
from typing import Any

from fastapi import FastAPI

from fastapi_modular_framework.api.router import register_routers
from fastapi_modular_framework.core.config import Settings, get_settings
from fastapi_modular_framework.core.middleware import register_middleware
from fastapi_modular_framework.framework.container import Container
from fastapi_modular_framework.framework.exception_handlers import register_exception_handlers
from fastapi_modular_framework.framework.logging import configure_logging
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry, resolve_activation
from fastapi_modular_framework.framework.provider import ProviderRegistry, ServiceProvider

logger = logging.getLogger(__name__)


def _warn_about_insecure_defaults(settings: Settings, plan: Any) -> None:
    """Startup warnings (one per application) for configuration that is legal but unsafe. Never logs a secret."""
    if not plan.is_active("auth"):
        return
    if not settings.RATE_LIMIT_ENABLED:
        logger.warning(
            "Authentication is active but RATE_LIMIT_ENABLED is false: login and registration are not rate limited, "
            "so passwords can be guessed at full speed. Enable it (RATE_LIMIT_ENABLED=true; use RATE_LIMIT_DRIVER=redis "
            "with more than one worker) - `fastapi-modular check --deploy` fails in production without it."
        )
    if settings.jwt_secret_is_placeholder:  # only reachable in development/testing: other environments refuse it
        if settings.ENVIRONMENT == "development":
            logger.warning(
                "JWT_SECRET_KEY is the published placeholder. Tokens signed with it can be forged by anyone; set a "
                "private secret before exposing this application (python -c \"import secrets; "
                "print(secrets.token_urlsafe(48))\")."
            )


def create_application(
    settings: Settings | None = None,
    *,
    provider_classes: tuple[type[ServiceProvider], ...] | None = None,
) -> FastAPI:
    """Build a fully wired FastAPI application.

    ``settings`` and ``provider_classes`` exist so tests (and alternative
    entry points) can bootstrap an isolated app without touching globals.
    """
    settings = settings or get_settings()
    if provider_classes is None and settings.FRAMEWORK_PROVIDER_FACTORY:
        # the project's provider factory (the same one for the web app and every CLI process)
        from fastapi_modular_framework.framework.modules.project import load_provider_classes

        provider_classes = load_provider_classes(settings.FRAMEWORK_PROVIDER_FACTORY, settings)
    # Resolve the module set first and fail fast on invalid configuration. Pure: imports and
    # connects to nothing. In explicit mode the application runs on an *effective* copy of the
    # settings whose *_ENABLED flags mirror the module set (the caller's object is not touched).
    modules = ModuleRegistry(MANIFEST)
    plan = resolve_activation(settings, modules)
    settings = plan.settings
    configure_logging(settings.LOG_LEVEL, settings.resolved_log_format)
    _warn_about_insecure_defaults(settings, plan)

    container = Container()
    registry = ProviderRegistry()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        registry.shutdown_all()
        container.close()

    app = FastAPI(
        lifespan=lifespan,
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        debug=settings.DEBUG,
        description="Modular FastAPI backend inspired by Laravel architecture.",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
    )
    app.state.settings = settings
    app.state.container = container
    app.state.providers = registry
    app.state.modules = modules
    app.state.active_modules = plan

    registry.add_all(
        cls(app, container, settings) for cls in (provider_classes or plan.provider_classes())
    )
    registry.register_all()
    registry.boot_all()

    register_exception_handlers(app, database_errors=plan.is_loaded("database"))
    register_middleware(app, settings)
    register_routers(app, settings.API_PREFIX, plan)
    return app
