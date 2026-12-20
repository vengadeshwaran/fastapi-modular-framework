"""Resolve a callable's typed parameters from the DI container.

Shared by the event dispatcher (listener constructors) and the queue worker
(job ``handle`` methods), so there is exactly one implementation of
"inject by type annotation". It delegates all lookups to the existing
:class:`~fastapi_modular_framework.framework.container.Container`; it is not a second container.
"""

import inspect
import typing
from typing import Any

from fastapi_modular_framework.framework.container import Container, Scope


class UnresolvableParameterError(Exception):
    """A parameter has no binding and no default (``type_name`` may be empty)."""

    def __init__(self, parameter: str, type_name: str) -> None:
        self.parameter = parameter
        self.type_name = type_name
        super().__init__(f"No binding for parameter '{parameter}' ({type_name or 'untyped'}).")


class UnresolvableAnnotationsError(Exception):
    """The callable's annotations could not be evaluated."""


def resolve_arguments(
    target: Any,
    container: Container,
    scope: Scope | None,
    *,
    skip: int = 0,
    provided: frozenset[str] | set[str] = frozenset(),
) -> dict[str, Any]:
    """Return keyword arguments for ``target``.

    ``skip`` leading parameters (e.g. ``self`` of an unbound ``__init__``) are
    ignored, as are parameters named in ``provided`` (the caller passes those
    explicitly). A typed parameter with a container binding is resolved; one
    without a binding falls back to its default; otherwise
    :class:`UnresolvableParameterError` is raised.
    """
    try:
        hints = typing.get_type_hints(target)
    except Exception as exc:
        raise UnresolvableAnnotationsError from exc
    kwargs: dict[str, Any] = {}
    for name, param in list(inspect.signature(target).parameters.items())[skip:]:
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD) or name in provided:
            continue
        hint = hints.get(name)
        if hint is not None and container.has(hint):
            kwargs[name] = container.resolve(hint, scope=scope)
        elif param.default is not param.empty:
            continue
        else:
            raise UnresolvableParameterError(name, getattr(hint, "__name__", "") if hint else "")
    return kwargs
