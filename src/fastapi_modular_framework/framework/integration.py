"""FastAPI integration for the DI container.

The container lives on ``app.state.container``. ``inject(Token)`` returns a
normal FastAPI dependency, so it composes with ``Depends`` and with
``app.dependency_overrides``::

    @router.get("/users")
    def list_users(service: UserService = Depends(inject(UserService))): ...

Each request gets one :class:`Scope`, closed after the response is produced.
"""

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import Depends, Request

from fastapi_modular_framework.framework.container import Container, Scope, Token


def get_container(request: Request) -> Container:
    """Return the application's container."""
    return request.app.state.container  # type: ignore[no-any-return]


def request_scope(request: Request) -> Iterator[Scope]:
    """Open a request-level scope and close it when the request finishes."""
    with get_container(request).create_scope() as scope:
        yield scope


def inject(token: Token) -> Callable[..., Any]:
    """Build a FastAPI dependency that resolves ``token`` from the container."""

    def dependency(
        request: Request,
        scope: Scope = Depends(request_scope),
    ) -> Any:
        return get_container(request).resolve(token, scope=scope)

    dependency.__name__ = f"inject_{getattr(token, '__name__', str(token))}"
    return dependency
