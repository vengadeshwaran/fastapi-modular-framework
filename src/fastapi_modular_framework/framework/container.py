"""Lightweight dependency injection container.

Lifetimes
---------
* ``singleton``: created once per container and cached.
* ``transient``: created on every resolution.
* ``scoped``: created once per :class:`Scope` (e.g. one HTTP request).

Factories receive a :class:`Resolver` and use it to resolve their own
dependencies, which keeps wiring explicit and lets the container detect
circular dependencies::

    container.singleton(Clock, lambda r: SystemClock())
    container.scoped(UserService, lambda r: UserService(r.resolve(UserRepository)))
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
import inspect
import logging
import threading
from typing import Any, Protocol, TypeVar, cast

logger = logging.getLogger(__name__)

T = TypeVar("T")
Token = type | str


class Lifetime(str, Enum):
    """Supported service lifetimes."""

    SINGLETON = "singleton"
    TRANSIENT = "transient"
    SCOPED = "scoped"


class ContainerError(Exception):
    """Base class for container errors."""


class NotRegisteredError(ContainerError):
    """Raised when resolving a token that has no binding."""


class CircularDependencyError(ContainerError):
    """Raised when a dependency chain loops back on itself."""


class ScopeRequiredError(ContainerError):
    """Raised when a scoped service is resolved outside a scope."""


class ScopeClosedError(ScopeRequiredError):
    """Raised when resolving against a scope that was already closed."""


class Resolver(Protocol):
    """The view of the container handed to factories."""

    def resolve(self, token: Token) -> Any:
        """Resolve a dependency within the current resolution chain."""


Factory = Callable[[Resolver], Any]


def token_name(token: Token) -> str:
    """Return a readable name for a token in error messages."""
    return token if isinstance(token, str) else token.__qualname__


@dataclass(eq=False)
class _Binding:
    token: Token
    factory: Factory
    lifetime: Lifetime
    instance: Any = None
    has_instance: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)


class Scope:
    """Holds scoped instances and releases them when closed.

    One lock per scope (not global) makes get-or-create atomic: concurrent
    resolutions of the same binding in the same scope build it exactly once,
    while unrelated scopes (other requests) never contend.
    """

    def __init__(self) -> None:
        self._instances: dict[_Binding, Any] = {}
        self._generators: list[Generator[Any, None, None]] = []
        self._closed = False
        self._lock = threading.RLock()

    @property
    def closed(self) -> bool:
        """Return True once :meth:`close` has run."""
        return self._closed

    def _get_or_create(
        self,
        binding: _Binding,
        create: Callable[[], tuple[Any, Generator[Any, None, None] | None]],
    ) -> Any:
        with self._lock:
            if self._closed:
                raise ScopeClosedError(
                    f"Cannot resolve '{token_name(binding.token)}': the scope is closed."
                )
            if binding in self._instances:
                return self._instances[binding]
            value, generator = create()
            self._instances[binding] = value
            if generator is not None:
                self._generators.append(generator)
            return value

    def close(self) -> None:
        """Run generator cleanups (reverse creation order); idempotent."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            generators, self._generators = self._generators[::-1], []
            self._instances.clear()
        for generator in generators:
            _finish_generator(generator)

    def __enter__(self) -> Scope:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _finish_generator(generator: Generator[Any, None, None]) -> None:
    """Resume a generator past its ``yield`` so its cleanup code runs."""
    try:
        next(generator, None)
    except Exception:  # noqa: BLE001 - cleanup must not mask other errors
        logger.exception("Error while closing a dependency.")


class _Resolution:
    """A single top-level resolution; tracks the chain for cycle detection."""

    def __init__(self, container: Container, scope: Scope | None) -> None:
        self._container = container
        self._scope = scope
        self._chain: list[Token] = []

    def resolve(self, token: Token) -> Any:
        if token in self._chain:
            path = " -> ".join(token_name(t) for t in [*self._chain, token])
            raise CircularDependencyError(f"Circular dependency detected: {path}")
        binding = self._container._binding_for(token, self._chain)  # noqa: SLF001
        self._chain.append(token)
        try:
            return self._build(binding)
        finally:
            self._chain.pop()

    def _build(self, binding: _Binding) -> Any:
        if binding.lifetime is Lifetime.SINGLETON:
            with binding.lock:
                if not binding.has_instance:
                    # Singletons never see a scope: they may not capture
                    # scoped services.
                    inner = _Resolution(self._container, None)
                    inner._chain = list(self._chain)  # noqa: SLF001
                    value, generator = _call(binding, inner)
                    binding.instance = value
                    binding.has_instance = True
                    if generator is not None:
                        self._container._singleton_generators.append(generator)  # noqa: SLF001
                return binding.instance

        if binding.lifetime is Lifetime.SCOPED:
            if self._scope is None:
                raise ScopeRequiredError(
                    f"'{token_name(binding.token)}' is scoped and needs an active "
                    f"scope (use container.create_scope()); scoped services cannot "
                    f"be resolved from singletons or outside a scope. "
                    f"Chain: {self._chain_text()}"
                )
            return self._scope._get_or_create(  # noqa: SLF001
                binding, lambda: _call(binding, self)
            )

        value, generator = _call(binding, self)
        if generator is not None:
            generator.close()
            raise ContainerError(
                f"'{token_name(binding.token)}' is transient but its factory is a "
                f"generator; use scoped or singleton for resources needing cleanup."
            )
        return value

    def _chain_text(self) -> str:
        return " -> ".join(token_name(t) for t in self._chain)


def _call(
    binding: _Binding, resolver: Resolver
) -> tuple[Any, Generator[Any, None, None] | None]:
    """Call a factory. Generator factories return (first yielded value, generator)."""
    result = binding.factory(resolver)
    if inspect.isgenerator(result):
        generator = cast("Generator[Any, None, None]", result)
        return next(generator), generator
    return result, None


class Container:
    """Registers and resolves services."""

    def __init__(self) -> None:
        self._bindings: dict[Token, _Binding] = {}
        self._overrides: dict[Token, _Binding] = {}
        self._singleton_generators: list[Generator[Any, None, None]] = []
        self._lock = threading.RLock()

    # -- registration -----------------------------------------------------
    def bind(
        self,
        token: Token,
        factory: Factory,
        lifetime: Lifetime = Lifetime.TRANSIENT,
        *,
        replace: bool = False,
    ) -> None:
        """Register ``factory`` for ``token``.

        Re-binding an existing token raises unless ``replace=True``, which
        catches accidental double registration between providers.
        """
        with self._lock:
            if token in self._bindings and not replace:
                raise ContainerError(
                    f"'{token_name(token)}' is already registered; "
                    f"pass replace=True to override it deliberately."
                )
            self._bindings[token] = _Binding(token, factory, lifetime)

    def singleton(self, token: Token, factory: Factory, **kwargs: bool) -> None:
        """Register a service created once per container."""
        self.bind(token, factory, Lifetime.SINGLETON, **kwargs)

    def transient(self, token: Token, factory: Factory, **kwargs: bool) -> None:
        """Register a service created on every resolution."""
        self.bind(token, factory, Lifetime.TRANSIENT, **kwargs)

    def scoped(self, token: Token, factory: Factory, **kwargs: bool) -> None:
        """Register a service created once per :class:`Scope`."""
        self.bind(token, factory, Lifetime.SCOPED, **kwargs)

    def instance(self, token: Token, value: Any, **kwargs: bool) -> None:
        """Register an already-built object as a singleton."""
        self.bind(token, lambda _: value, Lifetime.SINGLETON, **kwargs)

    def has(self, token: Token) -> bool:
        """Return True if ``token`` has a binding (or override)."""
        return token in self._overrides or token in self._bindings

    # -- resolution -------------------------------------------------------
    def resolve(self, token: type[T] | str, scope: Scope | None = None) -> T:
        """Resolve ``token``; ``scope`` is required for scoped services."""
        return cast("T", _Resolution(self, scope).resolve(token))

    def _binding_for(self, token: Token, chain: list[Token]) -> _Binding:
        binding = self._overrides.get(token) or self._bindings.get(token)
        if binding is None:
            via = f" (required by {token_name(chain[-1])})" if chain else ""
            raise NotRegisteredError(
                f"No binding registered for '{token_name(token)}'{via}. "
                f"Register it in a service provider."
            )
        return binding

    def create_scope(self) -> Scope:
        """Create a scope; use it as a context manager to release resources."""
        return Scope()

    def close(self) -> None:
        """Run cleanup of generator-style singletons (reverse creation order)."""
        with self._lock:
            generators, self._singleton_generators = self._singleton_generators[::-1], []
        for generator in generators:
            _finish_generator(generator)

    # -- testing support --------------------------------------------------
    def override(
        self,
        token: Token,
        factory: Factory | None = None,
        *,
        instance: Any = None,
        lifetime: Lifetime = Lifetime.SINGLETON,
    ) -> None:
        """Replace ``token`` with a factory or fixed ``instance`` (for tests)."""
        if (factory is None) == (instance is None):
            raise ContainerError("Provide exactly one of 'factory' or 'instance'.")
        provider: Factory = factory if factory is not None else (lambda _: instance)
        with self._lock:
            self._overrides[token] = _Binding(token, provider, lifetime)

    @contextmanager
    def overriding(
        self,
        token: Token,
        factory: Factory | None = None,
        *,
        instance: Any = None,
        lifetime: Lifetime = Lifetime.SINGLETON,
    ) -> Iterator[None]:
        """Temporarily override ``token``; the previous state is restored."""
        previous = self._overrides.get(token)
        self.override(token, factory, instance=instance, lifetime=lifetime)
        try:
            yield
        finally:
            with self._lock:
                if previous is None:
                    self._overrides.pop(token, None)
                else:
                    self._overrides[token] = previous

    def clear_overrides(self) -> None:
        """Remove every override."""
        with self._lock:
            self._overrides.clear()
