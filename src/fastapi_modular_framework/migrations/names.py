"""Standard-library-only names shared by the migration runtime, the scope loader and the project skeleton (STEP 9 Phase 3.3).

Nothing here imports SQLAlchemy or Alembic, so ``create:project`` can write the migration skeleton (and validate the version-table
name) in an installation that has only the core dependencies. This is the **single definition** of the marker, the managed
``env.py`` header, the reserved framework tables and the version-table rules.
"""

from __future__ import annotations

import hashlib
import re

FRAMEWORK_VERSION_TABLE = "alembic_version"
VERSION_TABLE_PREFIX = "alembic_version_"
MAX_IDENTIFIER_LENGTH = 63  # PostgreSQL identifier limit
MARKER_FILENAME = ".fastapi-modular-migrations"
MARKER_SCHEMA = 1
SHIM_HEADER = "# fastapi-modular: managed project migrations environment (schema 1)"

#: Table -> revision of the framework chain that creates it. Project models can never use these names.
RESERVED_FRAMEWORK_TABLES: dict[str, str] = {
    "users": "0001_create_users",
    "roles": "0004_rbac_refresh_tokens",
    "user_roles": "0004_rbac_refresh_tokens",
    "refresh_tokens": "0004_rbac_refresh_tokens",
    "queued_jobs": "0005_create_queue_tables",
    "failed_jobs": "0005_create_queue_tables",
    "scheduler_locks": "0006_create_scheduler_tables",
    "scheduler_runs": "0006_create_scheduler_tables",
    "notifications": "0007_create_notifications_table",
}
PINNED_FRAMEWORK_TABLES = frozenset(RESERVED_FRAMEWORK_TABLES)

_VERSION_TABLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_PACKAGE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class VersionTableError(ValueError):
    """A version-table name is invalid."""


def validate_version_table_name(name: object) -> str:
    """The project version-table name when valid, else :class:`VersionTableError`. Never normalises or regenerates it."""
    if not isinstance(name, str) or not name:
        raise VersionTableError("The migration version table name must be a non-empty string.")
    if len(name.encode("utf-8")) > MAX_IDENTIFIER_LENGTH:
        raise VersionTableError(f"The migration version table name is longer than the PostgreSQL limit of {MAX_IDENTIFIER_LENGTH} characters.")
    if not _VERSION_TABLE_RE.match(name):
        raise VersionTableError("The migration version table name must match [a-z_][a-z0-9_]* (lower-case ASCII letters, digits, underscores).")
    if name == FRAMEWORK_VERSION_TABLE:
        raise VersionTableError(f"'{FRAMEWORK_VERSION_TABLE}' is the framework's version table; a project needs its own.")
    if name in PINNED_FRAMEWORK_TABLES:
        raise VersionTableError(f"'{name}' is a reserved framework table name.")
    return name


def generate_version_table_name(package: str) -> str:
    """``alembic_version_<package>``, shortened with a stable hash suffix when it would exceed 63 characters.

    Called **once**, when project migrations are set up; the result is stored in ``pyproject.toml`` and never recomputed."""
    normalized = package.lower().replace("-", "_") if isinstance(package, str) else ""
    if not _PACKAGE_RE.match(normalized):
        raise VersionTableError("The package name must be lower-case ASCII letters, digits and underscores, starting with a letter.")
    name = VERSION_TABLE_PREFIX + normalized
    if len(name) > MAX_IDENTIFIER_LENGTH:
        suffix = hashlib.sha256(normalized.encode()).hexdigest()[:8]
        name = name[: MAX_IDENTIFIER_LENGTH - 9] + "_" + suffix
    return validate_version_table_name(name)


# Framework revisions whose downgrade() cannot work (raises NotImplementedError). A rollback or reset whose range would run one
# of these is refused before any DDL. A test compares this set with the installed revision files, so a new irreversible
# revision cannot be added without updating it.
IRREVERSIBLE_FRAMEWORK_REVISIONS: frozenset[str] = frozenset({"0003_hash_plaintext_passwords"})
