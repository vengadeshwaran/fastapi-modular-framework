"""Service provider contract and registry.

Lifecycle (driven by :meth:`ProviderRegistry.register_all`,
:meth:`ProviderRegistry.boot_all`, and on shutdown
:meth:`ProviderRegistry.shutdown_all`)::

    1. every provider.register()  - bind services into the container only;
                                    never resolve anything here
    2. every provider.boot()      - all bindings exist; safe to resolve,
                                    add routes, or wire cross-service setup
    3. every provider.shutdown()  - reverse order, on application shutdown;
                                    release resources the provider created
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable
import logging

from fastapi import FastAPI
from pydantic_settings import BaseSettings

from fastapi_modular_framework.framework.container import Container

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Raised for provider registry misuse."""


class ServiceProvider(ABC):
    """Base class for a modular unit of service registration."""

    def __init__(
        self,
        app: FastAPI,
        container: Container,
        settings: BaseSettings,
    ) -> None:
        self.app = app
        self.container = container
        self.settings = settings

    @abstractmethod
    def register(self) -> None:
        """Bind services into the container. Must not resolve services."""

    def boot(self) -> None:  # noqa: B027 - optional hook
        """Run after every provider has registered. Optional."""

    def shutdown(self) -> None:  # noqa: B027 - optional hook
        """Release resources on application shutdown. Optional."""


class ProviderRegistry:
    """Ordered, duplicate-free collection of providers."""

    def __init__(self) -> None:
        self._providers: list[ServiceProvider] = []
        self._registered = False
        self._booted = False
        self._shut_down = False

    @property
    def providers(self) -> tuple[ServiceProvider, ...]:
        """Return providers in registration order."""
        return tuple(self._providers)

    def add(self, provider: ServiceProvider) -> None:
        """Add a provider; a second provider of the same class is rejected."""
        if self._registered:
            raise ProviderError(
                f"Cannot add {type(provider).__name__}: providers were already registered."
            )
        if any(type(p) is type(provider) for p in self._providers):
            raise ProviderError(
                f"Provider {type(provider).__name__} is already registered."
            )
        self._providers.append(provider)

    def add_all(self, providers: Iterable[ServiceProvider]) -> None:
        """Add several providers in order."""
        for provider in providers:
            self.add(provider)

    def register_all(self) -> None:
        """Phase 1: call ``register()`` on every provider, once."""
        if self._registered:
            raise ProviderError("Providers have already been registered.")
        self._registered = True
        for provider in self._providers:
            logger.debug("Registering provider %s", type(provider).__name__)
            provider.register()

    def boot_all(self) -> None:
        """Phase 2: call ``boot()`` on every provider, once, after register."""
        if not self._registered:
            raise ProviderError("register_all() must run before boot_all().")
        if self._booted:
            raise ProviderError("Providers have already been booted.")
        self._booted = True
        for provider in self._providers:
            logger.debug("Booting provider %s", type(provider).__name__)
            provider.boot()

    def shutdown_all(self) -> None:
        """Phase 3: call ``shutdown()`` in reverse order; one failure never
        prevents the remaining providers from releasing their resources."""
        if not self._booted or self._shut_down:
            return
        self._shut_down = True
        for provider in reversed(self._providers):
            try:
                provider.shutdown()
            except Exception:  # noqa: BLE001
                logger.exception("Error shutting down %s", type(provider).__name__)
