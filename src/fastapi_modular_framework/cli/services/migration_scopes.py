"""Migration scopes: the framework chain and an optional, explicitly activated project chain (STEP 9 Phase 3.2).

Each scope has its own Alembic configuration and its own version table, so neither can modify the other's history:

* ``framework`` - the migrations bundled in the package, version table ``alembic_version``;
* ``project``   - the project's own ``migrations/`` directory, version table stored in ``pyproject.toml``.

A project scope exists only when ``[tool.fastapi-modular.migrations]`` has ``enabled = true`` **and** the directory carries the
marker file, a framework-managed ``env.py`` and a ``versions/`` directory. Configuration without those is an error (never a
silent fall back to the framework migrations); a marker without configuration is ignored; no configuration means no project scope.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
import json
import os
from pathlib import Path
import tomllib
from typing import TYPE_CHECKING, Literal

from fastapi_modular_framework.cli.utils.errors import MigrationError
from fastapi_modular_framework.cli.utils.paths import CONFIG_TABLE, valid_package_name
from fastapi_modular_framework.migrations.names import (  # noqa: F401 - re-exported
    FRAMEWORK_VERSION_TABLE,
    MARKER_FILENAME,
    MARKER_SCHEMA,
    SHIM_HEADER,
    VersionTableError,
    validate_version_table_name,
)

if TYPE_CHECKING:  # Alembic is imported lazily so the scope loader works without the database extra
    from alembic.config import Config

#: Directories (relative to the package) that hold the bundled revisions, in revision order. The chain is
#: linear (0001 -> ... -> 0007), so every directory is always part of it.
BUNDLED_VERSION_DIRECTORIES = ("migrations/versions", "queue/migrations", "scheduler/migrations", "notifications/migrations")
MIGRATIONS_TABLE = "migrations"
_MIGRATION_KEYS = frozenset({"enabled", "directory", "version_table", "models_module"})

ScopeName = Literal["framework", "project"]


class ScopeConfigurationError(MigrationError):
    """The project migration configuration is invalid (message is safe to print)."""


def parse_scope_name(name: str) -> ScopeName:
    if name not in ("framework", "project"):
        raise MigrationError("Unknown migration scope: choose 'framework' or 'project'.")
    return name  # type: ignore[return-value]


def bundled_config() -> "Config":
    """An Alembic ``Config`` built from the migrations shipped inside the installed package.

    No ``alembic.ini`` and no framework checkout are needed: the script location and the revision
    directories are package resources, and the bundled ``env.py`` reads the active settings.
    """
    from alembic.config import Config

    package = Path(str(resources.files("fastapi_modular_framework")))
    config = Config()
    config.set_main_option("script_location", str(package / "migrations").replace("%", "%%"))
    config.set_main_option(
        "version_locations", os.pathsep.join(str(package / d) for d in BUNDLED_VERSION_DIRECTORIES).replace("%", "%%")
    )
    config.set_main_option("path_separator", "os")
    return config


@dataclass(frozen=True)
class MigrationScope:
    name: ScopeName
    version_table: str
    script_location: Path | None = None  # project scope only; the framework scope uses the bundled directories
    package: str | None = None
    models_module: str | None = None

    @property
    def is_framework(self) -> bool:
        return self.name == "framework"

    @property
    def is_project(self) -> bool:
        return self.name == "project"

    def alembic_config(self, root: Path) -> "Config":
        """A fresh, independent Alembic ``Config`` for this scope."""
        if self.is_framework:
            config = bundled_config()
        else:
            from alembic.config import Config

            assert self.script_location is not None
            config = Config()
            config.set_main_option("script_location", str(self.script_location).replace("%", "%%"))
            config.set_main_option("path_separator", "os")
            config.set_main_option("file_template", "%%(year)d_%%(month).2d_%%(day).2d_%%(rev)s_%%(slug)s")
            config.attributes["fmf_project_root"] = str(root.resolve())
            config.attributes["fmf_models_module"] = self.models_module
            config.attributes["fmf_cli"] = True
        config.attributes["fmf_scope"] = self.name
        config.attributes["fmf_version_table"] = self.version_table
        return config


def framework_scope() -> MigrationScope:
    return MigrationScope("framework", FRAMEWORK_VERSION_TABLE)


def _fail(message: str) -> ScopeConfigurationError:
    return ScopeConfigurationError(f"Project migrations are misconfigured: {message}")


def _read_toml(root: Path) -> dict | None:
    """The parsed ``pyproject.toml``, ``{}`` when absent, ``None`` when unreadable."""
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None


def _valid_dotted(name: object) -> bool:
    return isinstance(name, str) and bool(name) and all(part.isidentifier() for part in name.split("."))


def load_project_scope(root: Path) -> MigrationScope | None:
    """The validated project scope of ``root``; ``None`` when the project has not enabled project migrations."""
    root = root.resolve()
    data = _read_toml(root)
    if data is None:
        if (root / "migrations" / MARKER_FILENAME).exists():
            raise _fail("pyproject.toml could not be read, so the project migration configuration cannot be verified.")
        return None
    table = data.get("tool", {}).get(CONFIG_TABLE, {})
    section = table.get(MIGRATIONS_TABLE) if isinstance(table, dict) else None
    if section is None:
        return None
    if not isinstance(section, dict):
        raise _fail(f"[tool.{CONFIG_TABLE}.{MIGRATIONS_TABLE}] must be a table.")
    enabled = section.get("enabled", False)
    if not isinstance(enabled, bool):
        raise _fail("'enabled' must be true or false.")
    if not enabled:
        return None
    unknown = sorted(set(section) - _MIGRATION_KEYS)
    if unknown:
        raise _fail(f"unknown key(s): {', '.join(str(k) for k in unknown)}.")

    package = table.get("package")
    if not valid_package_name(package):
        raise _fail(f"[tool.{CONFIG_TABLE}] package must name the project's application package.")

    directory = section.get("directory", "migrations")
    if not isinstance(directory, str) or not directory:
        raise _fail("'directory' must be a path inside the project.")
    raw = Path(directory)
    if raw.is_absolute() or ".." in raw.parts:
        raise _fail("the migrations directory must be inside the project root.")
    location = (root / raw).resolve()
    if not location.is_relative_to(root) or location == root:
        raise _fail("the migrations directory must be inside the project root.")
    shown = raw.as_posix()
    if not location.is_dir():
        raise _fail(f"the migrations directory '{shown}' does not exist.")

    try:
        version_table = validate_version_table_name(section.get("version_table"))
    except VersionTableError as exc:
        raise _fail(f"version_table is invalid: {exc}") from None

    models_module = section.get("models_module")
    if not _valid_dotted(models_module) or not (models_module == package or str(models_module).startswith(f"{package}.")):
        raise _fail(f"models_module must be '{package}' or a module inside it.")

    marker = location / MARKER_FILENAME
    if not marker.is_file():
        raise _fail(f"'{shown}/{MARKER_FILENAME}' (the marker file) is missing.")
    try:
        content = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise _fail(f"the marker file '{shown}/{MARKER_FILENAME}' is not valid JSON.") from None
    if not isinstance(content, dict) or set(content) != {"schema", "package"} or type(content["schema"]) is not int or content["schema"] != MARKER_SCHEMA:
        raise _fail(f"the marker file '{shown}/{MARKER_FILENAME}' is not a schema {MARKER_SCHEMA} marker.")
    if content["package"] != package:
        raise _fail(f"the marker's package does not match [tool.{CONFIG_TABLE}] package '{package}'.")

    env = location / "env.py"
    try:
        first_line = env.read_text(encoding="utf-8").splitlines()[0] if env.is_file() else None
    except (OSError, UnicodeDecodeError, IndexError):
        first_line = None
    if first_line is None or first_line.strip() != SHIM_HEADER:
        raise _fail(f"'{shown}/env.py' is missing or is not the framework-managed environment; refusing to run it.")
    if not (location / "versions").is_dir():
        raise _fail(f"'{shown}/versions' directory is missing.")
    return MigrationScope("project", version_table, location, package, str(models_module))
