"""Metadata ownership: which tables belong to the framework and which to the project (STEP 9 Phase 3.2).

Framework and project models share the single declarative :class:`~fastapi_modular_framework.database.base.Base`, so ownership
is derived - never from import order - from **the module of each mapped class**: a table whose mapper class lives in
``fastapi_modular_framework.*`` is framework-owned, every other mapped table is project-owned, and a table without any mapper
is *unclassified* (excluded from autogenerate and reported by validation, never guessed).

Four guarantees live here:

* a pinned set of the nine framework tables and a registry of the revision that creates each (a project can never reuse the name);
* the foreign-key contract: project tables may reference only ``users.id`` and ``roles.id``;
* :class:`OwnershipFilter`, the ``include_object`` callable that keeps framework tables, unknown reflected tables and both
  version tables out of project autogenerate; and
* :func:`strip_drop_table_ops`, a ``process_revision_directives`` hook that guarantees autogenerate never emits ``drop_table``
  for anything that was not created by that same revision.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, MutableSequence
from dataclasses import dataclass
import importlib
import re
from typing import Any

from sqlalchemy import MetaData
from sqlalchemy.exc import InvalidRequestError

from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.migrations.names import (  # noqa: F401 - re-exported: the stdlib-only single definition
    FRAMEWORK_VERSION_TABLE,
    PINNED_FRAMEWORK_TABLES,
    RESERVED_FRAMEWORK_TABLES,
)

FRAMEWORK_PACKAGE = "fastapi_modular_framework"
FRAMEWORK_MODEL_MODULES = (
    "fastapi_modular_framework.models",
    "fastapi_modular_framework.queue.models",
    "fastapi_modular_framework.scheduler.models",
    "fastapi_modular_framework.notifications.models",
)
class OwnershipError(RuntimeError):
    """A table-ownership rule was violated; the message is actionable and safe to print."""


@dataclass(frozen=True)
class OwnershipReport:
    framework: frozenset[str]
    project: frozenset[str]
    unclassified: frozenset[str]


@dataclass(frozen=True)
class FKTarget:
    supported: bool
    reason: str


#: Foreign-key contract: the primary key of every framework table and whether a project table may reference it.
FK_TARGET_CONTRACT: dict[tuple[str, str], FKTarget] = {
    ("users", "id"): FKTarget(True, "stable integer identity of an account"),
    ("roles", "id"): FKTarget(True, "stable integer identity of a role"),
    ("user_roles", "id"): FKTarget(False, "surrogate key of an association row that is replaced when roles change"),
    ("refresh_tokens", "id"): FKTarget(False, "tokens are rotated, revoked and pruned"),
    ("queued_jobs", "id"): FKTarget(False, "jobs are deleted once processed"),
    ("failed_jobs", "id"): FKTarget(False, "failed jobs are retried or purged"),
    ("scheduler_locks", "key"): FKTarget(False, "an ephemeral lease row"),
    ("scheduler_runs", "id"): FKTarget(False, "run history is pruned"),
    ("notifications", "id"): FKTarget(False, "notifications are pruned and have a text identifier"),
}
SUPPORTED_FK_TARGETS = frozenset(key for key, target in FK_TARGET_CONTRACT.items() if target.supported)

_DUPLICATE = re.compile(r"Table '([^']+)' is already defined")


def import_framework_models() -> None:
    """Import every framework model package so classification never depends on what the caller imported first.

    A project model that reuses a framework table name makes the *framework* import fail inside SQLAlchemy with a generic
    ``InvalidRequestError``; that is turned into an actionable :class:`OwnershipError` naming the reserved table.
    """
    try:
        for module in FRAMEWORK_MODEL_MODULES:
            importlib.import_module(module)
    except InvalidRequestError as exc:
        match = _DUPLICATE.search(str(exc))
        table = match.group(1) if match else None
        if table in RESERVED_FRAMEWORK_TABLES:
            raise OwnershipError(
                f"Table '{table}' is reserved by the framework (created by revision {RESERVED_FRAMEWORK_TABLES[table]}) "
                "but a project model also declares it. Rename the project table; framework tables are never redefined."
            ) from None
        raise OwnershipError(f"A model declares a table name that is already registered ({table or 'unknown'}). Rename it.") from None


def import_project_models(module_name: str) -> list[str]:
    """Import the project's models module and, when it is a package, every submodule of it (sorted, ``_``-prefixed names skipped).

    Discovery is limited to the project's own models package, so a model file is registered even when ``models/__init__.py`` does
    not import it. A broken module is reported by name only; a table declared twice (the same module under two names, two classes
    with one ``__tablename__``, or a name reserved by the framework) becomes an :class:`OwnershipError`. Returns the imported module names.
    """
    import pkgutil

    imported: list[str] = []

    def load(name: str) -> Any:
        try:
            module = importlib.import_module(name)
        except InvalidRequestError as exc:
            match = _DUPLICATE.search(str(exc))
            table = match.group(1) if match else "unknown"
            if table in RESERVED_FRAMEWORK_TABLES:
                raise OwnershipError(
                    f"Table '{table}' is reserved by the framework (created by revision {RESERVED_FRAMEWORK_TABLES[table]}); "
                    f"module '{name}' declares it. Rename the project table."
                ) from None
            raise OwnershipError(f"Table '{table}' is declared more than once (module '{name}'). Give each model its own __tablename__ and import each module under one name.") from None
        except ImportError:
            raise OwnershipError(f"The models module '{name}' could not be imported.") from None
        except Exception as exc:  # noqa: BLE001 - reported by module name only, never a traceback or a message that may hold secrets
            raise OwnershipError(f"The models module '{name}' failed to load ({type(exc).__name__}).") from None
        imported.append(name)
        return module

    package = load(module_name)
    paths = getattr(package, "__path__", None)
    if paths is not None:
        for info in pkgutil.walk_packages(paths, prefix=module_name + ".", onerror=lambda failed: None):
            if any(part.startswith("_") for part in info.name.split(".")):
                continue
            load(info.name)
    return imported


def reserved_table_conflicts(metadata: MetaData | None = None) -> list[str]:
    """Project-mapped tables that use a name reserved by the framework."""
    report = classify(metadata)
    return [
        f"Table '{name}' is reserved by the framework (revision {RESERVED_FRAMEWORK_TABLES[name]}) but is mapped by a project class."
        for name in sorted(report.project & PINNED_FRAMEWORK_TABLES)
    ]


def _owner_of(mapper: Any) -> str:
    module = getattr(mapper.class_, "__module__", "") or ""
    return "framework" if module == FRAMEWORK_PACKAGE or module.startswith(FRAMEWORK_PACKAGE + ".") else "project"


def classify(metadata: MetaData | None = None) -> OwnershipReport:
    """Classify every table of ``metadata`` (default: the shared ``Base``) by the module of its mapped class."""
    import_framework_models()
    metadata = metadata if metadata is not None else Base.metadata
    framework: set[str] = set()
    project: set[str] = set()
    for mapper in Base.registry.mappers:
        for table in mapper.tables:
            if table.metadata is not metadata:
                continue
            (framework if _owner_of(mapper) == "framework" else project).add(table.name)
    unclassified = set(metadata.tables) - framework - project
    return OwnershipReport(frozenset(framework), frozenset(project), frozenset(unclassified))


def validate_ownership(metadata: MetaData | None = None) -> list[str]:
    """Human-readable ownership problems (empty when sound)."""
    report = classify(metadata)
    problems = [
        f"Table '{name}' is reserved by the framework (revision {RESERVED_FRAMEWORK_TABLES[name]}) but is mapped by a project class."
        for name in sorted(report.project & PINNED_FRAMEWORK_TABLES)
    ]
    problems += [f"Framework table '{name}' is missing from the metadata." for name in sorted(PINNED_FRAMEWORK_TABLES - report.framework)]
    problems += [f"Table '{name}' has no mapped class, so its owner is unknown and it is excluded from migrations." for name in sorted(report.unclassified)]
    return problems


def validate_foreign_keys(metadata: MetaData | None = None) -> list[str]:
    """Problems with project foreign keys that point at framework tables (empty when every one is supported)."""
    metadata = metadata if metadata is not None else Base.metadata
    report = classify(metadata)
    problems: list[str] = []
    for name in sorted(report.project):
        table = metadata.tables[name]
        for fk in table.foreign_keys:
            parts = fk.target_fullname.split(".")
            target_table, target_column = (parts[-2], parts[-1]) if len(parts) >= 2 else (parts[0], "")
            if target_table not in PINNED_FRAMEWORK_TABLES:
                continue
            source = f"{name}.{fk.parent.name}"
            target = f"{target_table}.{target_column}"
            entry = FK_TARGET_CONTRACT.get((target_table, target_column))
            if entry is None or not entry.supported:
                why = entry.reason if entry else "it is not the primary key"
                problems.append(f"{source} references {target}, which is not a supported foreign-key target ({why}); only the users and roles primary keys are supported.")
            elif fk.ondelete is None:
                problems.append(f"{source} references {target} without an explicit ondelete; the framework hard-deletes rows, so set ondelete (CASCADE, SET NULL or RESTRICT).")
    return problems


class OwnershipFilter:
    """``include_object`` for project autogenerate: only project-owned tables (and their children) are ever compared."""

    def __init__(self, version_tables: Iterable[str] = (FRAMEWORK_VERSION_TABLE,), project_tables: Iterable[str] | None = None) -> None:
        self.version_tables = frozenset(version_tables) | {FRAMEWORK_VERSION_TABLE}
        self._project_tables = frozenset(project_tables) if project_tables is not None else None

    @property
    def project_tables(self) -> frozenset[str]:
        if self._project_tables is None:
            self._project_tables = classify().project
        return self._project_tables

    def allows(self, table_name: str | None) -> bool:
        return (
            table_name is not None
            and table_name not in self.version_tables
            and table_name not in PINNED_FRAMEWORK_TABLES
            and table_name in self.project_tables
        )

    def __call__(self, obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
        if type_ == "table":
            return self.allows(name)
        parent = getattr(obj, "table", None)
        return self.allows(getattr(parent, "name", None))


def strip_drop_table_ops(context: Any, revision: Any, directives: MutableSequence[Any]) -> None:
    """``process_revision_directives`` hook: no ``drop_table`` in upgrades, and in downgrades only for tables the same
    revision creates (the reversal of its own ``create_table``)."""
    from alembic.operations import ops

    for script in directives:
        upgrade = script.upgrade_ops
        created = {op.table_name for op in upgrade.ops if isinstance(op, ops.CreateTableOp)}
        dropped = {op.table_name for op in upgrade.ops if isinstance(op, ops.DropTableOp)}
        upgrade.ops[:] = [op for op in upgrade.ops if not isinstance(op, ops.DropTableOp)]
        downgrade = script.downgrade_ops
        downgrade.ops[:] = [
            op
            for op in downgrade.ops
            if not (isinstance(op, ops.DropTableOp) and op.table_name not in created)
            and not (isinstance(op, ops.CreateTableOp) and op.table_name in dropped)
        ]


Predicate = Callable[[Any, str | None, str, bool, Any], bool]
