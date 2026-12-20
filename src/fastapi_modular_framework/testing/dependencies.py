"""Temporary, exception-safe dependency overrides.

    with override_dependency(app, get_current_user, fake_user):       # FastAPI dependency
        ...
    with override_binding(app, Mailer, FakeMailer()):                 # framework DI container
        ...

Both restore the *previous* state on exit (nested overrides unwind correctly), even when the block
raises, and neither touches anything outside the given application.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from typing import Any

from fastapi import FastAPI

_MISSING = object()


@contextmanager
def override_dependency(
    app: FastAPI, dependency: Callable[..., Any], replacement: Any, *, as_value: bool | None = None
) -> Iterator[None]:
    """Replace a FastAPI dependency. A non-callable ``replacement`` (e.g. a user object) is returned as is;
    pass ``as_value=True`` to force that for a callable object."""
    wrap = (not callable(replacement)) if as_value is None else as_value
    provider = (lambda: replacement) if wrap else replacement
    previous = app.dependency_overrides.get(dependency, _MISSING)
    app.dependency_overrides[dependency] = provider
    try:
        yield
    finally:
        if previous is _MISSING:
            app.dependency_overrides.pop(dependency, None)
        else:
            app.dependency_overrides[dependency] = previous


@contextmanager
def override_dependencies(app: FastAPI, overrides: Mapping[Callable[..., Any], Any]) -> Iterator[None]:
    with ExitStack() as stack:
        for dependency, replacement in overrides.items():
            stack.enter_context(override_dependency(app, dependency, replacement))
        yield


@contextmanager
def override_binding(
    app: FastAPI, token: Any, instance: Any = None, *, factory: Callable[..., Any] | None = None
) -> Iterator[None]:
    """Temporarily replace a container binding with ``instance`` (or ``factory``) - the container's own
    ``overriding`` restores the previous state."""
    container = app.state.container
    if factory is not None:
        with container.overriding(token, factory):
            yield
    else:
        with container.overriding(token, instance=instance):
            yield
