"""Module selection for ``create:project``: parsing, validation and dependency resolution.

All dependency logic is the framework's own :class:`ModuleRegistry` (``include_dependencies=True``): there is
no second resolver here. Required dependencies are added automatically; optional integrations
(``optional_requires``) never are. Nothing is imported except the manifest (pure metadata): no provider, route
or command module is loaded to build the menu.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import difflib
import re

from fastapi_modular_framework.cli.utils.errors import EXIT_USAGE, CLIError
from fastapi_modular_framework.framework.modules.errors import ModuleError
from fastapi_modular_framework.framework.modules.manifest import MANIFEST
from fastapi_modular_framework.framework.modules.registry import CORE_MODULE, ModuleRegistry

#: Presentation only: menu order and the short description of each module (the manifest has no prose).
MENU_ORDER: tuple[str, ...] = (
    "database", "auth", "cache", "events", "queue", "scheduler", "notifications", "storage", "rate_limiting",
)
MODULE_LABELS: dict[str, tuple[str, str]] = {
    "core": ("Core", "Required"),
    "database": ("Database", "PostgreSQL / SQLAlchemy"),
    "auth": ("Authentication", "JWT / RBAC"),
    "cache": ("Cache", "Memory / Redis"),
    "events": ("Events", "Event Dispatcher"),
    "queue": ("Queue", "Background Jobs"),
    "scheduler": ("Scheduler", "Task Scheduling"),
    "notifications": ("Notifications", "Email / SMS / Push"),
    "storage": ("Storage", "Local / S3"),
    "rate_limiting": ("Rate Limiting", "API Protection"),
}


class ModuleSelectionError(CLIError):
    """The requested modules are not acceptable (message is safe to print)."""

    exit_code = EXIT_USAGE


class SelectionCancelled(Exception):
    """The user cancelled the selection (``q`` or Ctrl+C)."""


@dataclass(frozen=True)
class ModuleSelection:
    """A resolved selection. ``modules`` is what goes into ``FRAMEWORK_MODULES``."""

    requested: tuple[str, ...]  # chosen by the user (registry order, without core)
    modules: tuple[str, ...]  # core + requested + required dependencies, dependency-safe registry order
    added: tuple[str, ...]  # required dependencies that were added automatically

    @property
    def selected(self) -> tuple[str, ...]:
        """Everything the user chose, plus core."""
        return tuple(name for name in self.modules if name not in self.added)


def new_registry() -> ModuleRegistry:
    """A fresh registry of the built-in manifest (one per call: no shared state)."""
    return ModuleRegistry(MANIFEST)


def selectable_modules(registry: ModuleRegistry | None = None) -> tuple[str, ...]:
    """Runtime modules the user may pick (never core and never development-only ones), in menu order."""
    registry = registry or new_registry()
    available = [s for s in registry.list_modules() if s.name != CORE_MODULE and not s.development_only and s.provider]
    names = {s.name for s in available}
    ordered = [name for name in MENU_ORDER if name in names]
    return tuple(ordered + [s.name for s in available if s.name not in ordered])


def normalise_name(raw: str) -> str:
    return raw.strip().lower().replace("-", "_")


def parse_module_list(text: str) -> tuple[str, ...]:
    """Parse ``--modules`` (comma separated). An empty string means core only; empty entries are rejected."""
    if not text.strip():
        return ()
    names: list[str] = []
    for part in text.split(","):
        name = normalise_name(part)
        if not name:
            raise ModuleSelectionError("--modules contains an empty module name (check for doubled or trailing commas).")
        names.append(name)
    return tuple(names)


def resolve_selection(names: Iterable[str], registry: ModuleRegistry | None = None) -> ModuleSelection:
    """Validate ``names`` and add their *required* dependencies with the registry's resolver."""
    registry = registry or new_registry()
    chosen: list[str] = []
    for raw in names:
        name = normalise_name(raw)
        if name in chosen:
            continue  # duplicates are harmless
        if not registry.has(name):
            raise ModuleSelectionError(_unknown_message(name, registry))
        spec = registry.get(name)
        if spec.development_only or not spec.provider:
            raise ModuleSelectionError(
                f"Module '{name}' is for development and tests only; it cannot be selected as a runtime module."
            )
        chosen.append(name)
    try:
        modules = registry.resolve(chosen, include_dependencies=True)
    except ModuleError as exc:  # pragma: no cover - the manifest is validated by its own tests
        raise ModuleSelectionError(str(exc)) from exc
    requested = tuple(name for name in modules if name in chosen and name != CORE_MODULE)
    added = tuple(name for name in modules if name != CORE_MODULE and name not in chosen)
    return ModuleSelection(requested=requested, modules=modules, added=added)


def _unknown_message(name: str, registry: ModuleRegistry) -> str:
    runtime = selectable_modules(registry)
    close = difflib.get_close_matches(name, [*runtime, CORE_MODULE], n=1)
    hint = f" Did you mean '{close[0]}'?" if close else ""
    return f"Unknown module '{name}'.{hint} Available modules: {', '.join([CORE_MODULE, *runtime])}."


# ------------------------------------------------------------------------ interactive input
def menu_lines(registry: ModuleRegistry | None = None) -> tuple[str, ...]:
    """The selection screen (plain text)."""
    runtime = selectable_modules(registry)
    rule = "=" * 50

    def row(number: int, name: str) -> str:
        title, detail = MODULE_LABELS.get(name, (name.replace("_", " ").title(), ""))
        detail = f"({detail})" if detail else ""
        return f"{number:>3}. {title:<20}{detail}".rstrip()

    lines = [
        rule,
        "       FASTAPI PROJECT CONFIGURATION",
        rule,
        "",
        "Select the modules required for your project.",
        "",
        "[Core]",
        row(1, CORE_MODULE),
        "",
        "[Optional Modules]",
    ]
    lines += [row(index, name) for index, name in enumerate(runtime, start=2)]
    lines += [
        "",
        "Enter module numbers (or names) separated by commas.",
        "Example: 2,3,4",
        "",
        "Press ENTER for Core Only.",
        "Press Q to cancel.",
    ]
    return tuple(lines)


def parse_choice(text: str, registry: ModuleRegistry | None = None) -> tuple[str, ...]:
    """Parse one answer to the menu into module names (numbers or names; core is always on).

    Raises :class:`SelectionCancelled` for ``q`` and :class:`ModuleSelectionError` for anything invalid.
    """
    registry = registry or new_registry()
    runtime = selectable_modules(registry)
    answer = text.strip()
    if answer.lower() in {"q", "quit", "exit"}:
        raise SelectionCancelled
    if not answer:
        return ()
    chosen: list[str] = []
    for token in (t for t in re.split(r"[,\s]+", answer) if t):
        if token.isascii() and token.isdigit():
            number = int(token)
            if number == 1:
                continue  # core is always enabled
            if not 2 <= number <= len(runtime) + 1:
                raise ModuleSelectionError(f"'{token}' is not a valid choice. Enter numbers from 1 to {len(runtime) + 1}.")
            name = runtime[number - 2]
        else:
            name = normalise_name(token)
            if name == CORE_MODULE:
                continue
            if name not in runtime:
                raise ModuleSelectionError(
                    _unknown_message(name, registry)
                    if not registry.has(name)
                    else f"Module '{name}' cannot be selected as a runtime module."
                )
        if name not in chosen:
            chosen.append(name)
    return tuple(chosen)


def selection_summary(selection: ModuleSelection) -> tuple[str, ...]:
    lines = ["Selected modules:", *(f"  ✓ {name}" for name in selection.selected)]
    if selection.added:
        lines += ["", "Automatically added dependencies:", *(f"  + {name}" for name in selection.added)]
    return tuple(lines)


def validate_module_names(names: Sequence[str]) -> None:
    """Raise if any name is unknown or not a runtime module (used by the project generator)."""
    resolve_selection(names)
