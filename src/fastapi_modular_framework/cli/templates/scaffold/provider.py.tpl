"""{{ class_name }}: a service provider.

Not registered automatically. To enable it add it to ``PROVIDERS`` in
``{{ app_package }}/providers/__init__.py``::

    from {{ app_package }}.providers.{{ snake }} import {{ class_name }}

Lifecycle: every provider's ``register()`` runs first, then every ``boot()``;
``shutdown()`` runs in reverse order when the application stops.
"""

from fastapi_modular_framework.framework.provider import ServiceProvider


class {{ class_name }}(ServiceProvider):
    """Registers {{ human }} services in the application container."""

    def register(self) -> None:
        """Bind services into the container. Never resolve services here.

        Example::

            self.container.singleton(MyClient, lambda r: MyClient(r.resolve(Settings)))
            self.container.scoped(MyService, lambda r: MyService(r.resolve(Session)))
        """

    def boot(self) -> None:
        """Run after every provider has registered; safe to resolve services."""

    def shutdown(self) -> None:
        """Release resources created by this provider (runs in reverse order)."""
