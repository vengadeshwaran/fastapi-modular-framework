"""Cache provider: one cache manager per application instance.

The manager is a lazily built singleton (so nothing connects at startup, not
even for Redis) created from *this* application's settings. Its driver - and
therefore the in-memory store - is private to the application, so several
apps in one process never share cache state. On shutdown the driver is closed
(Redis connections are released, memory entries dropped).
"""

import logging
from typing import cast

from fastapi_modular_framework.cache.factory import create_cache_manager
from fastapi_modular_framework.cache.manager import CacheManager
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.container import Resolver
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class CacheServiceProvider(ServiceProvider):
    """Binds :class:`CacheManager` (singleton)."""

    _manager: CacheManager | None = None

    def register(self) -> None:
        self.container.singleton(CacheManager, self._build_manager)

    def shutdown(self) -> None:
        """Close the manager this provider created, if it was ever resolved."""
        manager, self._manager = self._manager, None
        if manager is not None:
            manager.close()

    def _build_manager(self, _: Resolver) -> CacheManager:
        self._manager = create_cache_manager(cast(Settings, self.settings))
        logger.debug("Cache manager created (driver=%s)", self._manager.driver_name)
        return self._manager
