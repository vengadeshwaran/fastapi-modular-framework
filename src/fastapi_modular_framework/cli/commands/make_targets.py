"""The catalogue of things ``make`` can generate (used by the interactive menu)."""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi_modular_framework.cli.commands.make_common import run_crud, run_make
from fastapi_modular_framework.cli.generators import (
    CommandGenerator,
    ControllerGenerator,
    MiddlewareGenerator,
    ModelGenerator,
    ProviderGenerator,
    RepositoryGenerator,
    ResourceGenerator,
    ServiceGenerator,
)


@dataclass(frozen=True)
class MakeTarget:
    """One menu entry: a key, a label and how to run it."""

    key: str  # also accepted as typed input, e.g. "crud"
    label: str
    command: str  # the equivalent non-interactive command
    run: Callable[[str, bool], None]


def _single(generator_class: type) -> Callable[[str, bool], None]:
    return lambda name, force: run_make(generator_class, name, force)


# Order defines the menu numbering (1..9).
MAKE_TARGETS: tuple[MakeTarget, ...] = (
    MakeTarget("controller", "Controller", "make:controller", _single(ControllerGenerator)),
    MakeTarget("model", "Model", "make:model", _single(ModelGenerator)),
    MakeTarget("service", "Service", "make:service", _single(ServiceGenerator)),
    MakeTarget("repository", "Repository", "make:repository", _single(RepositoryGenerator)),
    MakeTarget("crud", "CRUD Module", "make:crud", run_crud),
    MakeTarget("resource", "Resource", "make:resource", _single(ResourceGenerator)),
    MakeTarget("middleware", "Middleware", "make:middleware", _single(MiddlewareGenerator)),
    MakeTarget("provider", "Service Provider", "make:provider", _single(ProviderGenerator)),
    MakeTarget("command", "Custom Command", "make:command", _single(CommandGenerator)),
)


def find_target(selection: str) -> MakeTarget | None:
    """Resolve a number (1-based), key or label (case-insensitive) to a target."""
    text = selection.strip().lower()
    if not text:
        return None
    if text.isdigit():
        index = int(text)
        return MAKE_TARGETS[index - 1] if 1 <= index <= len(MAKE_TARGETS) else None
    for target in MAKE_TARGETS:
        if text in {target.key, target.label.lower()}:
            return target
    return None
