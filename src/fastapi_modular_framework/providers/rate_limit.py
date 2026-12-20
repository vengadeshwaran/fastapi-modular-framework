"""Rate limiting provider: one RateLimitManager per application, only when enabled.

With ``RATE_LIMIT_ENABLED=false`` (default) it does nothing: no rate limiting module, ``redis`` or
middleware is imported or installed. When enabled:

* ``register()`` binds :class:`RateLimitManager` as a lazy per-application singleton (the limiter,
  its buckets and its Redis client belong to this application only);
* ``boot()`` builds it (validating policies/rules, and for ``redis`` that the package exists - still no
  connection) and ``fastapi_modular_framework.core.middleware`` adds ``RateLimitMiddleware`` to the stack;
* ``shutdown()`` closes the limiter and its Redis client.

Define your own policies and rules by editing ``POLICIES`` / ``RULES`` (or override ``rules()``)::

    POLICIES = (RateLimitPolicy(name="search", limit=30, period=60, by="user"),)
    RULES = (RateLimitRule("search", "/api/v1/search", methods=("GET",)),)

Tests can replace the manager: ``container.instance(RateLimitManager, fake, replace=True)``.
"""

import logging
from typing import Any, ClassVar, cast

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class RateLimitServiceProvider(ServiceProvider):
    #: Extra reusable policies (``api`` is built from RATE_LIMIT_DEFAULT_* and may be redefined here).
    POLICIES: ClassVar[tuple[Any, ...]] = ()
    #: Extra rules applying policies to paths. Defaults live in :meth:`rules`.
    RULES: ClassVar[tuple[Any, ...]] = ()
    #: Custom backends by RATE_LIMIT_DRIVER name: ``{"mystore": lambda settings: MyLimiter(...)}``.
    DRIVERS: ClassVar[dict[str, Any]] = {}

    _manager: Any = None

    @property
    def _settings(self) -> Settings:
        return cast(Settings, self.settings)

    def policies(self) -> tuple[Any, ...]:
        """Built-in strict policies for authentication and uploads, plus ``POLICIES``."""
        from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy

        return (
            RateLimitPolicy(name="login", limit=5, period=60, by="ip"),
            RateLimitPolicy(name="upload", limit=10, period=300, by="user"),
            *self.POLICIES,
        )

    def rules(self) -> tuple[Any, ...]:
        from fastapi_modular_framework.rate_limiting.policies import RateLimitRule

        auth = f"{self._settings.API_PREFIX.rstrip('/')}/auth"
        return (
            RateLimitRule("login", f"{auth}/login", methods=("POST",)),
            RateLimitRule("login", f"{auth}/register", methods=("POST",)),
            *self.RULES,
        )

    def register(self) -> None:
        if not self._settings.RATE_LIMIT_ENABLED:
            return
        from fastapi_modular_framework.rate_limiting.manager import RateLimitManager  # lazy: only when enabled

        self.container.singleton(RateLimitManager, lambda r: self._build())

    def boot(self) -> None:
        if not self._settings.RATE_LIMIT_ENABLED:
            return
        from fastapi_modular_framework.rate_limiting.manager import RateLimitManager

        manager = self.container.resolve(RateLimitManager)  # validates configuration now, not on the first request
        logger.info(
            "Rate limiting enabled (driver: %s, %s on backend failure)",
            self._settings.RATE_LIMIT_DRIVER, "fail-open" if manager.fail_open else "fail-closed",
        )

    def shutdown(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            manager.close()

    def _build(self) -> Any:
        from fastapi_modular_framework.rate_limiting.factory import create_manager

        self._manager = create_manager(
            self._settings, policies=self.policies(), rules=self.rules(), drivers=self.DRIVERS
        )
        return self._manager
