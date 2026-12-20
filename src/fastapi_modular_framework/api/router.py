"""Centralized, module-aware router registration.

Core routes (root, health) are always registered. Every other router is declared
by its module in the manifest (``ModuleSpec.routes``) and is imported only when
that module is loaded; a disabled module's router module is never imported.
"""

from typing import Any

from fastapi import FastAPI

from fastapi_modular_framework.api.routes.health import router as health_router
from fastapi_modular_framework.api.routes.root import router as root_router


def register_routers(app: FastAPI, api_prefix: str, modules: Any = None) -> None:
    """Attach the root route, the health route and the routers of the loaded modules.

    ``modules`` is an ``ActivationPlan``; ``None`` (direct callers, legacy) loads every runtime module.
    """
    if modules is None:
        from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry, resolve_activation

        modules = resolve_activation(_Legacy(), ModuleRegistry(MANIFEST))
    app.include_router(root_router)
    app.include_router(health_router, prefix=api_prefix)
    for router in modules.routers():
        app.include_router(router, prefix=api_prefix)


class _Legacy:
    """Duck-typed 'settings' meaning legacy mode (``FRAMEWORK_MODULES`` unset, defaults)."""

    FRAMEWORK_MODULES = None
