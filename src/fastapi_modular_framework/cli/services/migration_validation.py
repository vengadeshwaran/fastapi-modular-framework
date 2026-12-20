"""``migrate:check`` - read-only validation of both migration scopes (STEP 9 Phase 3.5).

Stages (each collects *all* of its problems; a stage whose prerequisite failed reports ``skip``, not noise):

1. configuration  (``MC-CFG-*``)  2. chains per scope  (``MC-CHN-*``)  3. cross-scope and ownership  (``MC-X-*``)
4. models, only with ``--models``  (``MC-MOD-*``, imports the project's models)  5. database, read-only  (``MC-DB-*``).

Guarantees: revision files are parsed with :mod:`ast` and **never imported or executed**; ``upgrade()``/``downgrade()`` never run;
Alembic's script-directory loader is not used; the database is only read (SELECT / PRAGMA); no lock is taken; nothing is written to the
project tree. SQLAlchemy/Alembic are imported lazily, so the static stages and ``--offline`` need only the core install.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Any

from fastapi_modular_framework.cli.services import migration_preflight as pf
from fastapi_modular_framework.cli.services import revision_graph as rg
from fastapi_modular_framework.cli.services.migration_scopes import ScopeConfigurationError, load_project_scope
from fastapi_modular_framework.migrations.names import (
    FRAMEWORK_VERSION_TABLE,
    IRREVERSIBLE_FRAMEWORK_REVISIONS,
    RESERVED_FRAMEWORK_TABLES,
    generate_version_table_name,
)

ERROR, WARNING, INFO, SKIP = "error", "warning", "info", "skip"
SCOPES = ("all", "framework", "project")
MAX_LISTED = 10


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str
    scope: str
    message: str
    fix: str = ""
    file: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "scope": self.scope, "severity": self.severity, "message": self.message, "fix": self.fix}
        if self.file:
            data["file"] = self.file
        return data


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)
    offline: bool = False

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def ok(self) -> bool:
        return self.count(ERROR) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "summary": {"errors": self.count(ERROR), "warnings": self.count(WARNING), "info": self.count(INFO), "skipped": self.count(SKIP)},
            "scopes": list(self.scopes),
            "offline": self.offline,
            "findings": [f.to_dict() for f in self.findings],
        }


def _listed(names: list[str]) -> str:
    shown = ", ".join(names[:MAX_LISTED])
    return shown + (f" and {len(names) - MAX_LISTED} more" if len(names) > MAX_LISTED else "")


def additive_policy_problems(path: Path) -> list[str]:
    """AD-10: a framework revision after 0007 may only add; destructive or altering operations are reported."""
    forbidden = {"drop_table", "drop_column", "drop_index", "drop_constraint", "rename_table", "alter_column"}
    return [f"{Path(path).name}: {op} is not additive." for op, _ in pf.operated_tables(path) if op in forbidden]


def lock_key_finding(dialect: str, database_name: str | None) -> Finding:
    """Diagnostic only (Q-9): database name and derived advisory-lock key; never a URL or credentials."""
    if dialect != "postgresql" or not database_name:
        return Finding("MC-DB-8", SKIP, "all", "Migration lock key: only reported for PostgreSQL.")
    from fastapi_modular_framework.migrations.runtime import advisory_lock_key

    return Finding("MC-DB-8", INFO, "all", f"Migration lock: database '{database_name}', advisory-lock key {advisory_lock_key(database_name)} (transaction-scoped).")


_CONFIG_IDS = (("version_table is invalid", "MC-CFG-2", "Use a lower-case name such as alembic_version_<package>; it must differ from 'alembic_version'."),
               ("versions' directory is missing", "MC-CFG-5", "Create the versions/ directory (python manage.py make:migration recreates a missing skeleton)."))


class _Context:
    def __init__(self, root: Path, scope: str, models: bool, offline: bool, framework_dirs: list[Path] | None) -> None:
        self.root, self.scope, self.models, self.offline = root, scope, models, offline
        self.report = Report(offline=offline)
        self.framework_graph = rg.build_graph(framework_dirs if framework_dirs is not None else rg.framework_directories())
        self.project_graph: rg.Graph | None = None
        self.project: Any = None  # MigrationScope | None
        self.project_ok = False
        self.project_requested = False

    def add(self, id: str, severity: str, scope: str, message: str, fix: str = "", file: str | None = None) -> None:
        self.report.findings.append(Finding(id, severity, scope, message, fix, file))

    @property
    def want_framework(self) -> bool:
        return self.scope in ("all", "framework")

    @property
    def want_project(self) -> bool:
        return self.scope in ("all", "project")


def validate(root: Path, scope: str = "all", *, models: bool = False, offline: bool = False, framework_dirs: list[Path] | None = None) -> Report:
    """Validate ``scope`` of the project at ``root``. ``framework_dirs`` replaces the bundled framework chain (tests only)."""
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r}")
    ctx = _Context(Path(root).resolve(), scope, models, offline, framework_dirs)
    _configuration(ctx)
    _chains(ctx)
    _cross_scope(ctx)
    if models and ctx.project_ok and ctx.want_project:
        _models(ctx)
    if offline:
        ctx.add("MC-DB-1", SKIP, "all", "Database checks skipped (--offline).")
    else:
        _database(ctx)
    return ctx.report


# ------------------------------------------------------------------------------------------------ 1 configuration


def _configuration(ctx: _Context) -> None:
    if ctx.want_framework:
        ctx.report.scopes.append("framework")
        if (ctx.root / "alembic.ini").is_file():
            ctx.add("MC-CFG-6", INFO, "framework", "A legacy alembic.ini is present; the framework migrations are bundled and do not need it.")
    try:
        ctx.project = load_project_scope(ctx.root)
    except ScopeConfigurationError as exc:
        text = str(exc)
        for needle, code, fix in _CONFIG_IDS:
            if needle in text:
                break
        else:
            code, fix = "MC-CFG-1", "Fix [tool.fastapi-modular.migrations], the marker file, env.py and versions/ so they match; 'make:migration' regenerates a missing skeleton."
        if ctx.want_project:
            ctx.report.scopes.append("project")
            ctx.add(code, ERROR, "project", text, fix)
            ctx.add("MC-CHN-1", SKIP, "project", f"Project checks skipped: the project migration configuration is invalid ({code}).")
        return
    if ctx.project is None:
        if ctx.scope == "project":
            ctx.report.scopes.append("project")
            ctx.add("MC-CFG-1", ERROR, "project", "Project migrations are not configured for this project.",
                    "Add [tool.fastapi-modular.migrations] enabled = true to pyproject.toml, or run 'python manage.py make:migration' once.")
        return
    if not ctx.want_project:
        return
    ctx.report.scopes.append("project")
    ctx.project_ok = True
    package = ctx.project.package
    if package and generate_version_table_name(package) != ctx.project.version_table:
        ctx.add("MC-CFG-3", WARNING, "project", f"The stored version table '{ctx.project.version_table}' differs from the name generated for package '{package}'. The stored name is used.",
                "Keep the stored name unless you deliberately moved the project; renaming a version table needs a manual database change.")
    if not (ctx.project.script_location / "script.py.mako").is_file():
        ctx.add("MC-CFG-4", WARNING, "project", "script.py.mako is missing from the migrations directory.", "Restore it from a generated project; new revisions use it.")


# ------------------------------------------------------------------------------------------------ 2 chains

_CHAIN_SEVERITY = {"error": ERROR, "info": INFO}


def _chain_findings(ctx: _Context, graph: rg.Graph, scope: str) -> None:
    for problem in graph.problems:
        ctx.add(problem.code, _CHAIN_SEVERITY[problem.severity], scope, problem.message, problem.fix, problem.file if "," not in problem.file else None)


def _chains(ctx: _Context) -> None:
    graph = ctx.framework_graph
    if ctx.want_framework:
        _chain_findings(ctx, graph, "framework")
        if not graph.nodes:
            ctx.add("MC-CHN-6", ERROR, "framework", "No framework revisions were found.", "Reinstall the framework package.")
        created: dict[str, str] = {}
        for revision in graph.order:
            for table in sorted(pf.created_tables(graph.nodes[revision].path)[0]):
                created.setdefault(table, revision)
        wrong = sorted(t for t, r in RESERVED_FRAMEWORK_TABLES.items() if created.get(t) != r)
        if wrong and graph.nodes:
            ctx.add("MC-CHN-6", ERROR, "framework", f"The framework chain does not create the pinned table(s) in the expected revision: {_listed(wrong)}.",
                    "Reinstall the framework package; its bundled migrations are damaged or incomplete.")
        present = [r for r in sorted(IRREVERSIBLE_FRAMEWORK_REVISIONS) if r in graph.nodes]
        if present:
            ctx.add("MC-CHN-7", INFO, "framework", f"Framework migrations are not reversible below {present[0]} (its downgrade cannot run).")
    if ctx.project_ok:
        directory = ctx.project.script_location / "versions"
        ctx.project_graph = rg.build_graph([directory], external_parents=frozenset(graph.nodes))
        _chain_findings(ctx, ctx.project_graph, "project")
        for revision in ctx.project_graph.order:
            node = ctx.project_graph.nodes[revision]
            if pf.downgrade_is_irreversible(node.path):
                ctx.add("MC-CHN-7", INFO, "project", f"Project revision {revision} is irreversible (its downgrade raises NotImplementedError).", file=node.path.name)


# ------------------------------------------------------------------------------------------------ 3 cross scope


def _cross_scope(ctx: _Context) -> None:
    graph = ctx.project_graph
    if graph is None:
        return
    framework_ids = set(ctx.framework_graph.nodes)
    framework_created: set[str] = set()
    for node in ctx.framework_graph.nodes.values():
        framework_created |= pf.created_tables(node.path)[0]
    version_tables = {FRAMEWORK_VERSION_TABLE, ctx.project.version_table}
    reserved = set(RESERVED_FRAMEWORK_TABLES) | version_tables
    protected = reserved | framework_created

    for revision in sorted(graph.nodes):
        node = graph.nodes[revision]
        name = node.path.name
        for parent in node.parents:
            if parent in framework_ids:
                ctx.add("MC-X-1", ERROR, "project", f"{name}: down_revision/depends_on names framework revision {parent}; project revisions must not reference framework revisions.",
                        'Use framework_requires = "<framework revision>" for a minimum framework requirement.', name)
        if node.requires_invalid:
            ctx.add("MC-X-2", ERROR, "project", f"{name}: framework_requires must be a string literal naming a framework revision.", 'Write framework_requires = "0004_rbac_refresh_tokens".', name)
        elif node.requires is not None and node.requires not in framework_ids:
            ctx.add("MC-X-2", ERROR, "project", f"{name}: framework_requires names unknown framework revision '{node.requires}'.",
                    "Use an existing framework revision id, or upgrade the framework package.", name)
        created, notes = pf.created_tables(node.path)
        for table in sorted(created & protected):
            ctx.add("MC-X-3", ERROR, "project", f"{name}: creates table '{table}', which is owned by the framework or is a version table.",
                    "Rename the project table; framework table names are reserved.", name)
        for note in notes:
            ctx.add("MC-X-8", WARNING, "project", note, "Use a literal table name so it can be checked.", name)
        for operation, table in pf.operated_tables(node.path):
            if table in protected and not (operation == "drop_table" and False):
                ctx.add("MC-X-4", ERROR, "project", f"{name}: op.{operation} is applied to '{table}', which is owned by the framework or is a version table.",
                        "Project migrations may only change project tables; framework tables change only through framework revisions.", name)
        for message in pf.forbidden_import_problems(node.path):
            ctx.add("MC-X-5", ERROR, "project", message, "Project revisions must not import fastapi_modular_framework models, services or repositories; use plain SQLAlchemy.", name)
        problems, warnings = pf.foreign_key_problems(node.path)
        for message in problems:
            ctx.add("MC-X-6", ERROR, "project", message, "Reference only users.id or roles.id, with an explicit ondelete.", name)
        for message in warnings:
            ctx.add("MC-X-6", WARNING, "project", message, "Set ondelete explicitly (CASCADE, SET NULL or RESTRICT).", name)
        for table in pf.raw_sql_mentions(node.path, protected):
            ctx.add("MC-X-7", WARNING, "project", f"{name}: raw SQL mentions '{table}', a framework-owned table; static analysis cannot verify it.", "Review the statement; project migrations must not change framework tables.", name)
        for table in pf.dropped_tables_in_upgrade(node.path):
            if table not in protected:
                ctx.add("MC-X-9", INFO, "project", f"{name}: upgrade() drops project table '{table}' (allowed for hand-written revisions).", file=name)


# ------------------------------------------------------------------------------------------------ 4 models


def _models(ctx: _Context) -> None:
    try:
        from fastapi_modular_framework.database import ownership
    except ImportError:
        ctx.add("MC-MOD-1", ERROR, "project", "The model checks need the database extra (SQLAlchemy).", "Install the 'database' extra or omit --models.")
        return
    if str(ctx.root) not in sys.path:
        sys.path.insert(0, str(ctx.root))
    try:
        ownership.import_framework_models()
        ownership.import_project_models(ctx.project.models_module)
    except ownership.OwnershipError as exc:
        text = str(exc)
        code = "MC-MOD-2" if "declared more than once" in text else "MC-MOD-3" if "reserved by the framework" in text else "MC-MOD-1"
        ctx.add(code, ERROR, "project", text, "Fix the models module named in the message (each table mapped once, no framework table names).")
        return
    except Exception as exc:  # noqa: BLE001 - never a traceback or a message that may hold secrets
        ctx.add("MC-MOD-1", ERROR, "project", f"The models module could not be imported ({type(exc).__name__}).", "Make 'python -c \"import <models module>\"' succeed.")
        return
    for message in ownership.reserved_table_conflicts():
        ctx.add("MC-MOD-3", ERROR, "project", message, "Rename the project table.")
    for message in ownership.validate_foreign_keys():
        ctx.add("MC-MOD-4", ERROR, "project", message, "Reference only users.id or roles.id with an explicit ondelete.")
    report = ownership.classify()
    if not report.project:
        ctx.add("MC-MOD-5", WARNING, "project", f"No project tables were found in '{ctx.project.models_module}'.", "Check models_module in [tool.fastapi-modular.migrations].")
    if report.unclassified:
        ctx.add("MC-MOD-6", WARNING, "project", f"Table(s) with no mapped class: {_listed(sorted(report.unclassified))}.", "Map them with a model class so their owner is known.")
    ctx.models_loaded = True  # type: ignore[attr-defined]


# ------------------------------------------------------------------------------------------------ 5 database


def _scope_usable(ctx: _Context, scope: str) -> bool:
    graph = ctx.framework_graph if scope == "framework" else ctx.project_graph
    return graph is not None and not any(p.severity == "error" for p in graph.problems)


def _read_versions(connection: Any, tables: set[str], table: str) -> list[str]:
    from sqlalchemy import text

    if table not in tables:
        return []
    quoted = connection.dialect.identifier_preparer.quote(table)
    return sorted(str(row[0]) for row in connection.execute(text(f"SELECT version_num FROM {quoted}")))


def _database(ctx: _Context) -> None:
    scopes = [s for s, wanted in (("framework", ctx.want_framework), ("project", ctx.project_ok and ctx.want_project)) if wanted]
    if not scopes:
        return
    try:
        from sqlalchemy import inspect
        from sqlalchemy.exc import SQLAlchemyError

        from fastapi_modular_framework.cli.services.database import safe_connection_error, temporary_engine
    except ImportError:
        ctx.add("MC-DB-1", ERROR, "all", "The database checks need the database extra (SQLAlchemy and Alembic).", "Install the 'database' extra, or run with --offline to skip the database checks.")
        return
    try:
        with temporary_engine() as engine, engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            _database_checks(ctx, connection, tables, scopes)
    except (SQLAlchemyError, OSError, ImportError) as exc:
        ctx.add("MC-DB-1", ERROR, "all", safe_connection_error(exc), "Check DATABASE_URL, or run with --offline to skip the database checks.")
    except Exception as exc:  # noqa: BLE001 - settings/driver problems; the text may hold a URL, so only the type is shown
        ctx.add("MC-DB-1", ERROR, "all", f"The database could not be checked ({type(exc).__name__}).", "Check DATABASE_URL, or run with --offline to skip the database checks.")


def _database_checks(ctx: _Context, connection: Any, tables: set[str], scopes: list[str]) -> None:
    graphs = {"framework": ctx.framework_graph, "project": ctx.project_graph}
    tables_of = {"framework": FRAMEWORK_VERSION_TABLE, "project": getattr(ctx.project, "version_table", None)}
    applied: dict[str, set[str]] = {}
    pending: dict[str, list[str]] = {}
    for scope in scopes:
        if not _scope_usable(ctx, scope):
            ctx.add("MC-DB-2", SKIP, scope, f"Database checks for the {scope} scope skipped: its revision chain has errors (MC-CHN).")
            continue
        graph = graphs[scope]
        assert graph is not None
        current = _read_current(ctx, connection, tables, tables_of[scope], scope)
        if current is None:
            continue
        unknown = [r for r in current if r not in graph.nodes]
        if len(current) > 1:
            ctx.add("MC-DB-2", ERROR, scope, f"The {scope} version table holds {len(current)} revisions ({_listed(current)}); expected exactly one.", "Resolve the branched state manually before migrating.")
        if unknown:
            ctx.add("MC-DB-2", ERROR, scope, f"The database revision(s) {_listed(unknown)} are unknown to the {scope} migration files.", "Restore the missing revision files or use the project version that created them.")
            continue
        done: set[str] = set()
        for revision in current:
            done |= graph.ancestors(revision)
        applied[scope] = done
        pending[scope] = [r for r in graph.order if r not in done]
        ctx.add("MC-DB-5", INFO, scope, f"{len(done)} applied, {len(pending[scope])} pending {scope} revision(s).")

    for scope in scopes:  # collision pre-flight, read-only (CF-1, CF-5; CF-2/CF-3 are the static MC-X-3)
        for revision in pending.get(scope, []):
            node = graphs[scope].nodes[revision]  # type: ignore[union-attr]
            created = pf.created_tables(node.path)[0]
            if scope == "framework":
                for table in sorted(created & tables):
                    ctx.add("MC-DB-4", ERROR, scope, f"Table '{table}' already exists in the database, but pending framework revision {revision} creates it.",
                            "Rename or remove the conflicting table (framework table names are reserved), then migrate.", node.path.name)
            else:
                reserved = set(RESERVED_FRAMEWORK_TABLES) | {FRAMEWORK_VERSION_TABLE, ctx.project.version_table}
                for table in sorted((created - reserved) & tables):
                    ctx.add("MC-DB-4", ERROR, scope, f"Table '{table}' already exists in the database, but pending project revision {revision} creates it.",
                            "Apply the revisions to a scratch database, or write an --empty baseline revision instead.", node.path.name)

    if ctx.project_graph is not None and "project" in scopes and "project" in applied and _scope_usable(ctx, "framework"):
        framework_done = applied.get("framework")
        if framework_done is None:
            framework_done = set()
            for revision in _read_current(ctx, connection, tables, FRAMEWORK_VERSION_TABLE, "framework", quiet=True) or []:
                framework_done |= ctx.framework_graph.ancestors(revision)
        framework_pending = set(pending.get("framework", [])) if "framework" in scopes else set()
        for revision in ctx.project_graph.order:
            node = ctx.project_graph.nodes[revision]
            if node.requires is None or node.requires not in ctx.framework_graph.nodes or node.requires in framework_done:
                continue
            fix = "Run 'python manage.py migrate --scope framework' first."
            if revision in applied["project"]:
                ctx.add("MC-DB-3", ERROR, "project", f"Applied project revision {revision} requires framework revision {node.requires}, which the framework migrations have not reached.", fix, node.path.name)
            elif ctx.scope == "all" and node.requires in framework_pending:
                ctx.add("MC-DB-3", WARNING, "project", f"Pending project revision {revision} requires framework revision {node.requires}; the same 'migrate' run applies it first.", "No action needed.", node.path.name)
            else:
                ctx.add("MC-DB-3", ERROR, "project", f"Pending project revision {revision} requires framework revision {node.requires}, which is not applied and not part of this run.", fix, node.path.name)

    if ctx.models and "project" in scopes:
        _models_database(ctx, connection, tables, pending, applied)


def _read_current(ctx: _Context, connection: Any, tables: set[str], table: str | None, scope: str, quiet: bool = False) -> list[str] | None:
    from sqlalchemy.exc import SQLAlchemyError

    try:
        return _read_versions(connection, tables, table or "")
    except SQLAlchemyError:
        if not quiet:
            ctx.add("MC-DB-2", ERROR, scope, f"The {scope} version table '{table}' exists but cannot be read.", "Check that it was created by this tool (column version_num).")
        return None


def _models_database(ctx: _Context, connection: Any, tables: set[str], pending: dict[str, list[str]], applied: dict[str, set[str]]) -> None:
    if not getattr(ctx, "models_loaded", False):
        return
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from fastapi_modular_framework.database import Base, ownership

    version_table = ctx.project.version_table
    if "project" not in applied:
        ctx.add("MC-DB-6", SKIP, "project", "Pending autogenerate check skipped: the project revision state could not be determined.")
    elif pending.get("project"):
        ctx.add("MC-DB-6", SKIP, "project", f"Pending autogenerate check skipped: {len(pending['project'])} project revision(s) are not applied yet.", "Run 'python manage.py migrate' and check again.")
    else:
        migration_context = MigrationContext.configure(connection, opts={"version_table": version_table, "include_object": ownership.OwnershipFilter(version_tables=(FRAMEWORK_VERSION_TABLE, version_table))})
        described = _describe(compare_metadata(migration_context, Base.metadata))
        if described:
            ctx.add("MC-DB-6", ERROR, "project", f"The models differ from the migrations: {_listed(described)}.", "Create a revision with 'python manage.py make:migration \"message\"' and review it.")
    known = set(RESERVED_FRAMEWORK_TABLES) | {FRAMEWORK_VERSION_TABLE, version_table} | set(ownership.classify().project)
    unknown = sorted(t for t in tables if t not in known)
    if unknown:
        ctx.add("MC-DB-7", WARNING, "all", f"Tables owned by neither migration scope: {_listed(unknown)}.", "They are ignored by migrations; remove them or adopt them with a project revision.")
    name = None
    if connection.dialect.name == "postgresql":
        from sqlalchemy import text

        name = connection.execute(text("SELECT current_database()")).scalar()
    ctx.report.findings.append(lock_key_finding(connection.dialect.name, name))


def _describe(diffs: list[Any]) -> list[str]:
    flat: list[Any] = []
    for entry in diffs:
        flat.extend(entry if isinstance(entry, list) else [entry])
    out: list[str] = []
    for d in flat:
        kind = d[0]
        if kind == "remove_table":  # autogenerate never drops tables
            continue
        if kind in ("add_table",):
            out.append(f"{kind} {d[1].name}")
        elif kind in ("add_column", "remove_column") or kind.startswith("modify_"):
            column = d[3].name if hasattr(d[3], "name") else d[3]
            out.append(f"{kind} {d[2]}.{column}")
        else:
            item = d[1]
            table = getattr(getattr(item, "table", None), "name", None)
            out.append(f"{kind} {table or getattr(item, 'name', '')}".strip())
    return out
