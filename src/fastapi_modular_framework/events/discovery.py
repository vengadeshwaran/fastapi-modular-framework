"""Opt-in automatic listener discovery.

Enabled with ``EVENT_AUTO_DISCOVERY=true``; explicit registration always works
and discovery is never required.

What is (and is not) imported
-----------------------------
Only files named ``*_listener.py`` directly inside the listeners package
(default ``fastapi_modular_framework.events.listeners``) are considered, in sorted order, and symlinks
are ignored. Each file is first **parsed, not imported**: it is imported only
if it defines a top-level class with a ``listen_to`` attribute. Every other
module is left alone, so unrelated module-level code never runs.

A discoverable listener::

    class SendWelcomeEmailListener:
        listen_to = UserRegistered         # class, name, pattern, or a tuple of them
        priority = 0                       # optional

        async def handle(self, event: UserRegistered) -> None: ...

``listen_to = None`` (or no ``listen_to``) means "explicit registration only".
Registering something that is already registered is skipped, so running
discovery twice is harmless.
"""

import ast
from dataclasses import dataclass
import importlib
import importlib.util
import inspect
from pathlib import Path

from fastapi_modular_framework.events.dispatcher import EventDispatcher
from fastapi_modular_framework.events.exceptions import (
    DuplicateListenerError,
    EventException,
    ListenerDiscoveryError,
)
from fastapi_modular_framework.events.registry import describe, subscription_label

DEFAULT_PACKAGE = "fastapi_modular_framework.events.listeners"
FILE_SUFFIX = "_listener.py"


@dataclass(frozen=True)
class DiscoveryReport:
    """What a discovery run did."""

    modules_scanned: int = 0
    modules_imported: int = 0
    registered: tuple[str, ...] = ()
    skipped_duplicates: int = 0


def _package_directories(package: str) -> list[Path]:
    try:
        spec = importlib.util.find_spec(package)
    except (ImportError, ValueError) as exc:
        raise ListenerDiscoveryError(f"Listener package '{package}' cannot be imported.") from exc
    if spec is None or not spec.submodule_search_locations:
        raise ListenerDiscoveryError(f"Listener package '{package}' was not found.")
    return [Path(location) for location in spec.submodule_search_locations]


def _declares_listen_to(source: str, filename: str) -> bool:
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        raise ListenerDiscoveryError(f"Listener module '{filename}' has a syntax error.") from exc
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        for statement in node.body:
            if isinstance(statement, ast.Assign):
                names = [t.id for t in statement.targets if isinstance(t, ast.Name)]
            elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                names = [statement.target.id]
            else:
                continue
            if "listen_to" in names:
                return True
    return False


def discover_listeners(
    dispatcher: EventDispatcher, package: str = DEFAULT_PACKAGE
) -> DiscoveryReport:
    """Register discoverable listeners from ``package`` on ``dispatcher``."""
    scanned = imported = skipped = 0
    registered: list[str] = []

    for directory in _package_directories(package):
        files = sorted(
            p for p in directory.iterdir()
            if p.is_file() and not p.is_symlink() and p.name.endswith(FILE_SUFFIX)
        )
        for path in files:
            stem = path.stem
            if not stem.isidentifier():
                continue
            scanned += 1
            if not _declares_listen_to(path.read_text(encoding="utf-8"), path.name):
                continue
            try:
                module = importlib.import_module(f"{package}.{stem}")
            except Exception as exc:  # any import-time failure is a configuration error
                raise ListenerDiscoveryError(f"Could not import listener module '{stem}'.") from exc
            imported += 1

            classes = sorted(
                (name, obj) for name, obj in vars(module).items()
                if inspect.isclass(obj) and obj.__module__ == module.__name__ and not name.startswith("_")
            )
            for _, cls in classes:
                targets = getattr(cls, "listen_to", None)
                if targets is None:
                    continue
                subscriptions = targets if isinstance(targets, (tuple, list)) else (targets,)
                if not subscriptions:
                    raise ListenerDiscoveryError(f"{describe(cls)} has an empty listen_to.")
                priority = getattr(cls, "priority", 0)
                for subscription in subscriptions:
                    try:
                        dispatcher.listen(subscription, cls, priority=priority)
                    except DuplicateListenerError:
                        skipped += 1
                    except EventException as exc:
                        raise ListenerDiscoveryError(
                            f"{describe(cls)} is not a valid listener: {exc.message}"
                        ) from exc
                    else:
                        registered.append(f"{describe(cls)} -> {subscription_label(subscription)}")

    return DiscoveryReport(scanned, imported, tuple(registered), skipped)
