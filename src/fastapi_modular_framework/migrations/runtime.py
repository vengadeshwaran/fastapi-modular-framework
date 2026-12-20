"""Shared migration runtime used by the framework ``env.py`` and by every project ``env.py`` shim (STEP 9 Phase 3.2).

One place decides how a migration scope runs: which version table, which metadata, which objects autogenerate may see, one
transaction per scope upgrade, and - on PostgreSQL - a **transaction-scoped** advisory lock so concurrent instances sharing a
database never migrate at the same time.

Locking
-------
Inside the migration transaction, before any revision runs (PostgreSQL only)::

    SET LOCAL lock_timeout = '<lock wait>ms'
    SELECT current_database()
    SELECT pg_advisory_xact_lock(CAST(<key> AS bigint))
    SET LOCAL lock_timeout = '<ddl wait>ms'

The lock is released by PostgreSQL when the transaction ends (commit, rollback or a dropped connection): no session-level lock,
no separate lock connection, nothing to leak through a connection pool or PgBouncer. The same key is used by both scopes and by
every instance connected to the same database.

The key is the first 8 bytes of ``SHA-256("fastapi-modular-framework:migrations:v1:" + current_database())`` read as a signed
64-bit integer, so different databases on one server get different keys. *Collision considerations:* the key space is 64-bit,
so two different database names collide with probability about 2**-64 per pair; a collision would only make two unrelated
databases' migrations wait for each other (never skip or corrupt anything), and ``pg_advisory_xact_lock`` keys are shared with
any other application that uses the same 64-bit space in the same database, which is why the namespace string is hashed in.
"""

from __future__ import annotations

import hashlib
import importlib
from logging.config import fileConfig
from pathlib import Path
import re
import sys
from typing import Any

from sqlalchemy import engine_from_config, pool
from sqlalchemy.exc import DBAPIError

from fastapi_modular_framework.database import ownership
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.migrations.names import (  # noqa: F401 - re-exported: the stdlib-only single definition
    FRAMEWORK_VERSION_TABLE,
    MARKER_FILENAME,
    MAX_IDENTIFIER_LENGTH,
    VERSION_TABLE_PREFIX,
    VersionTableError,
    generate_version_table_name,
    validate_version_table_name,
)

LOCK_NAMESPACE = "fastapi-modular-framework:migrations:v1:"
LOCK_NOT_AVAILABLE = "55P03"


class MigrationRuntimeError(RuntimeError):
    """A migration could not run; the message is safe to print (no URLs, credentials or driver text)."""


class MigrationLockTimeoutError(MigrationRuntimeError):
    """The cross-instance migration lock was not obtained in time."""


# ---- version tables -----------------------------------------------------------------------------------------------


# ---- advisory lock ------------------------------------------------------------------------------------------------


def advisory_lock_key(database_name: str) -> int:
    """The signed 64-bit advisory-lock key for a database (see the module docstring for the derivation and collisions)."""
    if not isinstance(database_name, str) or not database_name:
        raise ValueError("A database name is required to derive the migration lock key.")
    digest = hashlib.sha256(LOCK_NAMESPACE.encode() + database_name.encode()).digest()[:8]
    return int.from_bytes(digest, "big", signed=True)


def _seconds(value: object, name: str) -> int:
    if type(value) is not int or not 1 <= value <= 3600:
        raise ValueError(f"{name} must be an integer number of seconds between 1 and 3600.")
    return value


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def acquire_migration_lock(connection: Any, *, lock_timeout: int, ddl_timeout: int) -> int | None:
    """Take the transaction-scoped advisory lock on PostgreSQL; do nothing elsewhere. Returns the key, or ``None``."""
    lock_wait = _seconds(lock_timeout, "MIGRATION_LOCK_TIMEOUT")
    ddl_wait = _seconds(ddl_timeout, "MIGRATION_DDL_LOCK_TIMEOUT")
    if connection.dialect.name != "postgresql":
        return None
    try:
        connection.exec_driver_sql(f"SET LOCAL lock_timeout = '{lock_wait * 1000}ms'")
        database = connection.exec_driver_sql("SELECT current_database()").scalar()
        key = advisory_lock_key(str(database))
        connection.exec_driver_sql(f"SELECT pg_advisory_xact_lock(CAST({key} AS bigint))")
        connection.exec_driver_sql(f"SET LOCAL lock_timeout = '{ddl_wait * 1000}ms'")
    except DBAPIError as exc:
        if _sqlstate(exc) == LOCK_NOT_AVAILABLE:
            raise MigrationLockTimeoutError(
                f"Another migration is running against this database and did not finish within {lock_wait} seconds "
                "(MIGRATION_LOCK_TIMEOUT). Nothing was changed. Retry when it has finished, or raise the timeout."
            ) from None
        raise
    return key


def verify_expected_current(current: Any, expected: Any) -> None:
    """Abort when the database is not at the revision(s) the caller confirmed (checked after the lock is held).

    A relative downgrade target is resolved by Alembic only after the advisory lock is obtained; without this guard a runner that
    waited for the lock could undo something different from what its user confirmed. ``expected`` is ``None`` for every caller
    that does not ask for the guard (raw Alembic, upgrades): behaviour is then unchanged.
    """
    if expected is None:
        return
    if tuple(sorted(current)) != tuple(sorted(expected)):
        raise MigrationRuntimeError(
            "The database changed while waiting for the migration lock (it is now at "
            f"{', '.join(sorted(current)) or 'base'}). Nothing was changed; run the command again."
        )


# ---- environment --------------------------------------------------------------------------------------------------


def configure_options(*, version_table: str, target_metadata: Any, include_object: Any = None, process_revision_directives: Any = None, **extra: Any) -> dict[str, Any]:
    """Options for ``context.configure``: one transaction per scope upgrade is explicit, never inherited."""
    options: dict[str, Any] = {
        "target_metadata": target_metadata,
        "version_table": version_table,
        "transaction_per_migration": False,
    }
    if include_object is not None:
        options["include_object"] = include_object
    if process_revision_directives is not None:
        options["process_revision_directives"] = process_revision_directives
    options.update(extra)
    return options


def _scope_of(config: Any) -> str:
    attributes = config.attributes
    scope = attributes.get("fmf_scope")
    if scope is None:
        # Legacy alembic.ini path (no fastapi-modular attributes): framework scope, unless the directory is a project's.
        location = config.get_main_option("script_location")
        if location and (Path(location) / MARKER_FILENAME).exists():
            raise MigrationRuntimeError("Project migrations must be run with `fastapi-modular migrate`, not with raw alembic.")
        return "framework"
    if scope not in {"framework", "project"}:
        raise MigrationRuntimeError("Unknown migration scope.")
    if scope == "project" and attributes.get("fmf_cli") is not True:
        raise MigrationRuntimeError("Project migrations must be run with `fastapi-modular migrate`, not with raw alembic.")
    return scope


def _load_project_models(attributes: Any) -> None:
    root = attributes.get("fmf_project_root")
    module = attributes.get("fmf_models_module")
    if not root or not module:
        raise MigrationRuntimeError("The project migration scope is missing its project root or models module.")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    ownership.import_framework_models()
    try:
        ownership.import_project_models(module)
    except ownership.OwnershipError as exc:
        raise MigrationRuntimeError(str(exc)) from None
    problems = ownership.reserved_table_conflicts(Base.metadata) + ownership.validate_foreign_keys(Base.metadata)
    if problems:
        raise MigrationRuntimeError("Project models break the framework table contract: " + " ".join(problems))


def _framework_tables_referenced(operations: Any) -> set[str]:
    """Framework tables that the foreign keys of the given Alembic operations point at."""
    from alembic.operations import ops
    from sqlalchemy import Column, ForeignKeyConstraint

    found: set[str] = set()

    def target(fullname: str) -> None:
        parts = fullname.split(".")
        if len(parts) >= 2:
            found.add(parts[-2])

    for op in operations:
        if isinstance(op, ops.ModifyTableOps):
            found |= _framework_tables_referenced(op.ops)
        elif isinstance(op, ops.CreateTableOp):
            for item in op.columns:
                if isinstance(item, Column):
                    for fk in item.foreign_keys:
                        target(fk.target_fullname)
                elif isinstance(item, ForeignKeyConstraint):
                    for element in item.elements:
                        target(element.target_fullname)
        elif isinstance(op, ops.AddColumnOp):
            for fk in op.column.foreign_keys:
                target(fk.target_fullname)
        elif isinstance(op, ops.CreateForeignKeyOp):
            found.add(op.referent_table)
    return found


def project_revision_directives(context: Any, revision: Any, directives: Any) -> None:
    """Project ``process_revision_directives``: the ownership hook (never ``drop_table``) plus ``framework_requires`` stamping."""
    from fastapi_modular_framework.migrations.requirements import required_framework_revision

    ownership.strip_drop_table_ops(context, revision, directives)
    for script in directives:
        required = required_framework_revision(_framework_tables_referenced(script.upgrade_ops.ops))
        if required:
            context.opts["template_args"]["framework_requires"] = required


def _autogenerate_guards(connection: Any, context: Any) -> None:
    """Refuse an autogenerate that cannot be right (zero project tables; project tables already exist without project history)."""
    from sqlalchemy import inspect

    project = ownership.classify(Base.metadata).project
    if not project:
        raise MigrationRuntimeError(
            "No project tables were found. Check that the models module in [tool.fastapi-modular.migrations] imports your models "
            "(or put them in that package), or use --empty for a hand-written revision."
        )
    if not context.get_context().get_current_heads():
        clash = sorted(set(inspect(connection).get_table_names()) & set(project))
        if clash:
            raise MigrationRuntimeError(
                f"The database already contains project table(s) ({', '.join(clash)}) but the project has no migration history, so an "
                "autogenerated first revision would omit them. Generate it against an empty scratch database "
                "(set DATABASE_URL to a new database) or write the baseline by hand with --empty."
            )


def run_environment(context: Any) -> None:
    """Run ``context`` (an Alembic ``EnvironmentContext``) for the scope its config selects."""
    from fastapi_modular_framework.core.config import get_settings

    config = context.config
    scope = _scope_of(config)
    attributes = config.attributes
    if scope == "project":
        version_table = validate_version_table_name(attributes.get("fmf_version_table"))
        _load_project_models(attributes)
        include_object = ownership.OwnershipFilter(version_tables=(FRAMEWORK_VERSION_TABLE, version_table))
        directives = project_revision_directives
    else:
        version_table = FRAMEWORK_VERSION_TABLE
        ownership.import_framework_models()
        include_object = None
        directives = None
    settings = get_settings()
    config.set_main_option("sqlalchemy.url", settings.sqlalchemy_database_url.replace("%", "%%"))
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)
    options = configure_options(version_table=version_table, target_metadata=Base.metadata, include_object=include_object, process_revision_directives=directives)

    if context.is_offline_mode():
        context.configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True, dialect_opts={"paramstyle": "named"}, **options)
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, **options)
        if scope == "project" and attributes.get("fmf_autogenerate"):
            _autogenerate_guards(connection, context)
        with context.begin_transaction():
            acquire_migration_lock(
                connection, lock_timeout=settings.MIGRATION_LOCK_TIMEOUT, ddl_timeout=settings.MIGRATION_DDL_LOCK_TIMEOUT
            )
            expected = attributes.get("fmf_expected_current")
            if expected is not None:
                verify_expected_current(context.get_context().get_current_heads(), expected)
            context.run_migrations()


def run_from_context(context: Any) -> None:
    """Entry point called by every ``env.py``."""
    run_environment(context)
