"""Provider overrides and test providers (compose with :func:`create_test_application`)."""

from collections.abc import Mapping
from typing import Any

from fastapi_modular_framework.framework.provider import ServiceProvider
from fastapi_modular_framework.providers import PROVIDERS


def replace_providers(
    replacements: Mapping[type[ServiceProvider], type[ServiceProvider] | None],
    *,
    base: tuple[type[ServiceProvider], ...] = PROVIDERS,
    extra: tuple[type[ServiceProvider], ...] = (),
) -> tuple[type[ServiceProvider], ...]:
    """The provider list with some classes swapped (or removed with ``None``) and optional ``extra`` appended.

    Unknown keys raise, so a typo cannot silently leave the real provider in place.
    """
    unknown = [cls.__name__ for cls in replacements if cls not in base]
    if unknown:
        raise KeyError(f"Not in the provider list: {', '.join(unknown)}")
    result = [replacements[cls] if cls in replacements else cls for cls in base]
    return tuple(cls for cls in result if cls is not None) + extra


def bindings_provider(bindings: Mapping[Any, Any], *, name: str = "TestBindingsProvider") -> type[ServiceProvider]:
    """A provider class that binds ready-made instances (fakes, stubs) with ``replace=True``.

    Put it last in the provider list to override what the real providers bound.
    """
    frozen = dict(bindings)

    def register(self: ServiceProvider) -> None:
        for token, value in frozen.items():
            self.container.instance(token, value, replace=True)

    return type(name, (ServiceProvider,), {"register": register, "__doc__": "Binds test doubles."})
