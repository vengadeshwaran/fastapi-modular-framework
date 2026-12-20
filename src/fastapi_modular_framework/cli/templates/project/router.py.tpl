"""Route registration for {{ title }}.

The framework already serves ``GET <API_PREFIX>/health``; the routers listed here are this project's own.
To add routes: create ``{{ package }}/api/routes/<name>.py`` exposing ``router`` and add it to ``ROUTERS``.
"""

from fastapi import APIRouter, FastAPI

from {{ package }}.api.routes.health import router as health_router

ROUTERS: tuple[APIRouter, ...] = (health_router,)


def register_routes(app: FastAPI, api_prefix: str) -> None:
    """Attach every project router under ``api_prefix``."""
    for router in ROUTERS:
        app.include_router(router, prefix=api_prefix)
