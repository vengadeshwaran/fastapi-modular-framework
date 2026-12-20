"""Framework collision pre-flight (STEP 9 Phase 3.3; Arch §3.4, AD-3).

A **read-only** check that runs before any DDL and before any version-table write of either scope. It never executes a revision:
the tables a revision creates are read statically from its ``upgrade()`` (``op.create_table`` and the new name of
``op.rename_table``). A refusal changes nothing.

* CF-1  framework upgrade: a table a *pending framework revision* creates already exists (framework-owned without history, or a
  foreign/project table that has the name of a table of a newer framework revision).
* CF-2  project upgrade: a pending project revision creates a reserved framework table or either version table.
* CF-3  ``--scope all`` only: pending project and pending framework revisions create the same table.
* CF-4  ``make:migration``: a new revision may not use a reserved name or a name the installed framework chain creates
  (:func:`reserved_name_problems`, :func:`validate_revision_file`).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi_modular_framework.cli.utils.errors import DatabaseConnectionError, MigrationError
from fastapi_modular_framework.migrations.names import (
    FRAMEWORK_VERSION_TABLE,
    IRREVERSIBLE_FRAMEWORK_REVISIONS,
    PINNED_FRAMEWORK_TABLES,
    RESERVED_FRAMEWORK_TABLES,
)

if TYPE_CHECKING:
    from fastapi_modular_framework.cli.services.migrations import MigrationService

FORBIDDEN_IMPORTS = ("fastapi_modular_framework.models", "fastapi_modular_framework.services", "fastapi_modular_framework.repositories")


class PreflightError(MigrationError):
    """The pre-flight found collisions; nothing was changed."""

    def __init__(self, message: str, collisions: tuple["Collision", ...] = ()) -> None:
        super().__init__(message)
        self.collisions = collisions


@dataclass(frozen=True)
class Collision:
    check: str  # "CF-1" | "CF-2" | "CF-3"
    table: str
    revision: str
    detail: str


# ---------------------------------------------------------------------------------------------------- static scan


def _upgrade_function(tree: ast.AST) -> ast.FunctionDef | None:
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            return node
    return None


def _op_calls(function: ast.FunctionDef | None, attrs: set[str]):  # type: ignore[no-untyped-def]
    if function is None:
        return
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in attrs:
            owner = node.func.value
            if isinstance(owner, ast.Name) and owner.id in {"op", "batch_op"} or isinstance(owner, ast.Attribute):
                yield node


def created_tables(path: Path) -> tuple[set[str], list[str]]:
    """``(table names the revision's upgrade() creates, warnings for names that cannot be resolved statically)``."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return set(), [f"{Path(path).name}: could not be parsed for the collision check"]
    names: set[str] = set()
    warnings: list[str] = []
    for call in _op_calls(_upgrade_function(tree), {"create_table", "rename_table"}):
        index = 0 if call.func.attr == "create_table" else 1  # type: ignore[union-attr]
        arg = call.args[index] if len(call.args) > index else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            names.add(arg.value)
        else:
            warnings.append(f"{Path(path).name}: a table name is not a string literal, so it cannot be checked statically")
    return names, warnings


def declared_requirement(path: Path) -> str | None:
    """The module-level ``framework_requires = "<revision>"`` of a project revision (read statically)."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return None
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == "framework_requires" for t in targets):
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
    return None


def reserved_name_problems(path: Path, reserved: set[str] | frozenset[str]) -> list[str]:
    """Tables a revision creates whose names are reserved (CF-2 / CF-4)."""
    names, _ = created_tables(path)
    return [f"{Path(path).name}: table '{t}' is reserved (framework table or version table)." for t in sorted(names & set(reserved))]


def validate_revision_file(path: Path, reserved: set[str] | frozenset[str]) -> list[str]:
    """Safety net for a freshly generated project revision (AD-9, AD-10): problems, empty when the file is acceptable."""
    path = Path(path)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return [f"{path.name}: the generated revision could not be parsed."]
    problems = reserved_name_problems(path, reserved)
    upgrade = _upgrade_function(tree)
    created, _ = created_tables(path)
    for call in _op_calls(upgrade, {"drop_table"}):
        problems.append(f"{path.name}: upgrade() contains drop_table; autogenerate never drops tables.")
    downgrade = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade"), None)
    for call in _op_calls(downgrade, {"drop_table"}):
        arg = call.args[0] if call.args else None
        if not (isinstance(arg, ast.Constant) and arg.value in created):
            problems.append(f"{path.name}: downgrade() drops a table this revision does not create.")
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        if any(m == f or m.startswith(f + ".") for m in modules for f in FORBIDDEN_IMPORTS):
            problems.append(f"{path.name}: project revisions must not import framework models, services or repositories.")
    return problems


def chain_created_tables(framework: "MigrationService") -> dict[str, str]:
    """``{table: first revision that creates it}`` for the whole installed framework chain (read from the files)."""
    found: dict[str, str] = {}
    for rev in reversed(list(framework.script.walk_revisions("base", "heads"))):
        for table in sorted(created_tables(Path(rev.path))[0]):
            found.setdefault(table, rev.revision)
    return found


# ---------------------------------------------------------------------------------------------------- Phase 3.4 static checks

SUPPORTED_FOREIGN_KEYS = frozenset({("users", "id"), ("roles", "id")})


def downgrade_is_irreversible(path: Path) -> bool:
    """True when ``downgrade()`` starts by raising ``NotImplementedError`` unconditionally (a top-level ``raise`` statement)."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return False
    function = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade"), None)
    if function is None:
        return False
    for statement in function.body:
        if isinstance(statement, ast.Raise):
            exc = statement.exc
            target = exc.func if isinstance(exc, ast.Call) else exc
            return isinstance(target, ast.Name) and target.id == "NotImplementedError"
    return False


def _string_values(node: ast.AST | None) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [v for element in node.elts for v in _string_values(element)]
    return []


def framework_edge_problems(versions_directory: Path, framework_revisions: set[str]) -> list[str]:
    """CF-6: a project revision must not name a framework revision in ``down_revision`` or ``depends_on`` (read statically)."""
    problems: list[str] = []
    for path in sorted(Path(versions_directory).glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeError):
            continue  # an unreadable file is reported by Alembic itself
        for node in tree.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            for target in targets:
                if isinstance(target, ast.Name) and target.id in ("down_revision", "depends_on"):
                    for value in _string_values(node.value):
                        if value in framework_revisions:
                            problems.append(
                                f"{path.name}: {target.id} names framework revision {value}; project revisions must not reference framework "
                                'revisions (use framework_requires = "<revision>" for a minimum framework requirement).'
                            )
    return problems


def foreign_key_problems(path: Path) -> tuple[list[str], list[str]]:
    """CF-7: ``(problems, warnings)`` for foreign keys to framework tables written by hand (string literals only)."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError):
        return [], []
    name = Path(path).name
    problems: list[str] = []
    warnings: list[str] = []

    def check(table: str, column: str, has_ondelete: bool) -> None:
        if table not in PINNED_FRAMEWORK_TABLES:
            return
        if (table, column) not in SUPPORTED_FOREIGN_KEYS:
            problems.append(f"{name}: foreign key to {table}.{column} is not supported; only users.id and roles.id may be referenced.")
        elif not has_ondelete:
            warnings.append(f"{name}: foreign key to {table}.{column} declares no ondelete; the framework deletes these rows, so set it explicitly.")

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else ""
        keywords = {k.arg: k.value for k in node.keywords if k.arg}
        has_ondelete = "ondelete" in keywords
        if function == "ForeignKey":
            for value in _string_values(node.args[0] if node.args else keywords.get("column")):
                parts = value.split(".")
                if len(parts) >= 2:
                    check(parts[-2], parts[-1], has_ondelete)
        elif function == "ForeignKeyConstraint":
            for value in _string_values(node.args[1] if len(node.args) > 1 else keywords.get("refcolumns")):
                parts = value.split(".")
                if len(parts) >= 2:
                    check(parts[-2], parts[-1], has_ondelete)
        elif function == "create_foreign_key":
            table = _string_values(node.args[2] if len(node.args) > 2 else keywords.get("referent_table"))
            columns = _string_values(node.args[4] if len(node.args) > 4 else keywords.get("remote_cols"))
            for t in table:
                for column in columns:
                    check(t, column, has_ondelete)
    return problems, warnings


def ensure_project_files_valid(project: "MigrationService", framework: "MigrationService") -> None:
    """Static, database-free validation of the project's revision files; runs before any script graph or database access."""
    versions = Path(project.config.get_main_option("script_location") or ".") / "versions"
    known = {rev.revision for rev in framework.script.walk_revisions("base", "heads")}
    problems = framework_edge_problems(versions, known)
    if problems:
        raise PreflightError("Project migration files are invalid; nothing was changed:\n" + "\n".join(f"  - {p}" for p in problems))


def rollback_problems(service: "MigrationService", undone: list[str], project: "MigrationService | None") -> list[str]:
    """RB-1 / RB-2 (read-only): irreversible revisions in the range, and applied project revisions that require an undone framework revision."""
    problems: list[str] = []
    irreversible = []
    for revision in undone:
        path = Path(service.script.get_revision(revision).path)
        if (service.scope.is_framework and revision in IRREVERSIBLE_FRAMEWORK_REVISIONS) or downgrade_is_irreversible(path):
            irreversible.append(revision)
    if irreversible:
        problems.append(
            f"Irreversible migration(s) in this range: {', '.join(irreversible)}. Their downgrade cannot run, so the operation would fail part-way."
        )
    if service.scope.is_framework and project is not None:
        status = project.status()
        if status.unknown_current:
            problems.append(
                f"Applied project revision(s) {', '.join(status.unknown_current)} have no migration file, so their framework requirements "
                "cannot be checked."
            )
        undone_set = set(undone)
        for info in status.applied:
            required = declared_requirement(Path(project.script.get_revision(info.revision).path))
            if required in undone_set:
                problems.append(
                    f"Applied project revision {info.revision} requires framework revision {required}, which would be undone. "
                    "Roll back the project migration first."
                )
    return problems


# ---------------------------------------------------------------------------------------------------- database / chain


def pending_files(service: "MigrationService") -> list[tuple[str, Path]]:
    """``(revision id, file)`` of the revisions the database has not applied yet, oldest first."""
    status = service.status()
    return [(info.revision, Path(service.script.get_revision(info.revision).path)) for info in status.pending]


def existing_tables() -> set[str]:
    from sqlalchemy import inspect
    from sqlalchemy.exc import SQLAlchemyError

    from fastapi_modular_framework.cli.services.database import import_error_to_cli_error, safe_connection_error, temporary_engine

    try:
        with temporary_engine() as engine:
            return set(inspect(engine).get_table_names())
    except ImportError as exc:
        raise import_error_to_cli_error(exc) from exc
    except (SQLAlchemyError, OSError) as exc:
        raise DatabaseConnectionError(safe_connection_error(exc)) from exc


def _requirement_problems(framework: "MigrationService | None", project: "MigrationService", project_files: list[tuple[str, Path]], will_upgrade_framework: bool) -> list[str]:
    needed: dict[str, str] = {}
    for revision, path in project_files:
        required = declared_requirement(path)
        if required:
            needed[revision] = required
    if not needed or framework is None:
        return []
    known = {r.revision for r in framework.script.walk_revisions("base", "heads")}
    problems = []
    applied = set()
    if not will_upgrade_framework:
        for current in framework.current_revisions():
            applied |= {r.revision for r in framework.script.iterate_revisions(current, "base")}
    for revision, required in needed.items():
        if required not in known:
            problems.append(f"project revision {revision} requires framework revision {required}, which this framework does not have; upgrade the framework package.")
        elif not will_upgrade_framework and required not in applied:
            problems.append(f"project revision {revision} requires framework revision {required}, which is not applied yet; run 'python manage.py migrate --scope framework' first.")
    return problems


def run_preflight(root: Path, scope: str, *, framework: "MigrationService | None" = None, project: "MigrationService | None" = None) -> list[str]:
    """Run the checks for ``scope`` (``framework`` | ``project`` | ``all``). Returns warnings; raises :class:`PreflightError`."""
    collisions: list[Collision] = []
    problems: list[str] = []
    warnings: list[str] = []
    framework_files = pending_files(framework) if framework is not None and scope in ("framework", "all") else []
    project_files = pending_files(project) if project is not None and scope in ("project", "all") else []
    framework_names: dict[str, str] = {}

    existing: set[str] = existing_tables() if (framework_files or project_files) else set()
    if framework_files:  # CF-1
        for revision, path in framework_files:
            names, notes = created_tables(path)
            warnings += notes
            for table in sorted(names):
                framework_names.setdefault(table, revision)
                if table in existing:
                    kind = "a framework table" if table in RESERVED_FRAMEWORK_TABLES else "a table that is not a framework table"
                    collisions.append(Collision("CF-1", table, revision, f"table '{table}' already exists in the database ({kind}), but pending framework revision {revision} creates it"))
    elif framework is not None and scope == "all":
        pass

    if project is not None and project_files:  # CF-2 / CF-3
        reserved = set(RESERVED_FRAMEWORK_TABLES) | {FRAMEWORK_VERSION_TABLE, project.scope.version_table}
        for revision, path in project_files:
            names, notes = created_tables(path)
            warnings += notes
            for table in sorted(names & reserved):
                collisions.append(Collision("CF-2", table, revision, f"pending project revision {revision} creates '{table}', a name reserved by the framework or a version table"))
            for table in sorted((names - reserved) & existing):  # CF-5
                collisions.append(
                    Collision(
                        "CF-5", table, revision,
                        f"table '{table}' already exists in the database, but pending project revision {revision} creates it; apply the revisions "
                        "to a scratch database, or write an --empty baseline revision instead",
                    )
                )
            fk_problems, fk_warnings = foreign_key_problems(path)
            problems += fk_problems
            warnings += fk_warnings
            if scope == "all":
                for table in sorted(names & set(framework_names)):
                    collisions.append(Collision("CF-3", table, revision, f"table '{table}' is created by pending framework revision {framework_names[table]} and by pending project revision {revision}"))
        problems += _requirement_problems(framework, project, project_files, scope == "all" and framework is not None)

    if collisions or problems:
        lines = ["Migration pre-flight failed; nothing was changed:"] + [f"  - {c.detail}" for c in collisions] + [f"  - {p}" for p in problems]
        if collisions:
            lines.append("Rename or remove the conflicting table (framework table names are reserved), then run the command again.")
        raise PreflightError("\n".join(lines), tuple(collisions))
    return warnings


# ---------------------------------------------------------------------------------------------------- Phase 3.5 static scans
# Additions only (migrate:check). Nothing above this line changed; every function here is read-only and never imports the file.

#: ``op.<name>`` -> ((positional index, keyword name), ...) of the argument(s) that name the table the operation is applied to.
OPERATION_TABLE_ARGUMENTS: dict[str, tuple[tuple[int, str], ...]] = {
    "add_column": ((0, "table_name"),),
    "drop_column": ((0, "table_name"),),
    "alter_column": ((0, "table_name"),),
    "drop_table": ((0, "table_name"),),
    "rename_table": ((0, "old_table_name"),),
    "batch_alter_table": ((0, "table_name"),),
    "create_index": ((1, "table_name"),),
    "drop_index": ((1, "table_name"),),
    "create_unique_constraint": ((1, "table_name"),),
    "create_check_constraint": ((1, "table_name"),),
    "create_primary_key": ((1, "table_name"),),
    "drop_constraint": ((1, "table_name"),),
    "create_foreign_key": ((1, "source_table"),),  # the referent is judged by the foreign-key contract instead
}


def _parse(path: Path) -> ast.AST | None:
    try:
        return ast.parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeError, ValueError):
        return None


def operated_tables(path: Path) -> list[tuple[str, str]]:
    """``(operation, table)`` for every ``op.*`` call (upgrade or downgrade) whose table argument is a string literal."""
    tree = _parse(path)
    found: list[tuple[str, str]] = []
    if tree is None:
        return found
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in OPERATION_TABLE_ARGUMENTS):
            continue
        if not (isinstance(node.func.value, ast.Name) and node.func.value.id == "op"):
            continue
        for index, keyword in OPERATION_TABLE_ARGUMENTS[node.func.attr]:
            arg = node.args[index] if len(node.args) > index else next((k.value for k in node.keywords if k.arg == keyword), None)
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                found.append((node.func.attr, arg.value))
    return found


def raw_sql_mentions(path: Path, tables: set[str] | frozenset[str]) -> list[str]:
    """Reserved table names that appear (as whole words) in the string literals of ``op.execute(...)`` calls."""
    import re

    tree = _parse(path)
    mentioned: set[str] = set()
    if tree is None:
        return []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
            for part in ast.walk(node):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    for table in tables:
                        if re.search(rf"\b{re.escape(table)}\b", part.value, re.IGNORECASE):
                            mentioned.add(table)
    return sorted(mentioned)


def forbidden_import_problems(path: Path) -> list[str]:
    """Imports of framework models, services or repositories in a project revision (O8)."""
    tree = _parse(path)
    if tree is None:
        return []
    problems: list[str] = []
    for node in ast.walk(tree):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        if any(m == f or m.startswith(f + ".") for m in modules for f in FORBIDDEN_IMPORTS):
            problems.append(f"{Path(path).name}: imports framework models, services or repositories.")
    return sorted(set(problems))


def dropped_tables_in_upgrade(path: Path) -> list[str]:
    tree = _parse(path)
    if tree is None:
        return []
    names = []
    for call in _op_calls(_upgrade_function(tree), {"drop_table"}):
        arg = call.args[0] if call.args else None
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            names.append(arg.value)
    return names
