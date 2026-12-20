"""The project migration skeleton: one shared definition used by ``create:project`` and by the first ``make:migration``.

(STEP 9 Phase 3.3.) This module owns **what a project migration skeleton is** - the files, the ``pyproject.toml`` table, the
decision table for existing projects and the staged, restorable write. ``create:project`` merges :func:`skeleton_files` into its
staged tree and renders :func:`pyproject_table` into the generated ``pyproject.toml``; the first ``make:migration`` of an
existing project calls :func:`decide` and :func:`apply`. Both paths therefore produce byte-identical files.

Only the standard library is imported at import time (SQLAlchemy/Alembic are never needed here), so a core-only installation can
generate database projects.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib import resources
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import tomllib
import uuid

from fastapi_modular_framework.cli.services.migration_scopes import _read_toml, load_project_scope
from fastapi_modular_framework.cli.utils.errors import MigrationError
from fastapi_modular_framework.cli.utils.paths import CONFIG_TABLE, valid_package_name
from fastapi_modular_framework.migrations import names
from fastapi_modular_framework.migrations.names import MARKER_FILENAME, MARKER_SCHEMA, SHIM_HEADER

LEGACY = "legacy"  # the project has its own alembic.ini: the existing behaviour, unchanged
USE_EXISTING = "use_existing"  # a valid project scope is configured
INITIALIZE = "initialize"  # nothing exists yet: write the skeleton
DIRECTORY = "migrations"

_ENV_BODY = '''"""Alembic environment of this project's migrations (managed by fastapi-modular: do not edit)."""

from alembic import context

from fastapi_modular_framework.migrations.runtime import run_from_context

run_from_context(context)
'''

_README = """# Project migrations

This directory is managed by `fastapi-modular`. It holds the **project's own** migration history; the framework's tables
(users, roles, queue, scheduler, notifications) are migrated separately by the framework and are never touched here.

* Create a revision: `python manage.py make:migration create_posts` (add `--empty` for a hand-written one).
* Apply: `python manage.py migrate` (framework first, then this project). `--scope project` runs only this history.
* The version table is stored in `pyproject.toml` (`[tool.fastapi-modular.migrations] version_table`) and is never recomputed.
* Always review generated revisions. Autogenerate never drops tables; removing a table needs a hand-written revision.
* Run migrations only through `manage.py`; the files here refuse to run under raw `alembic`.
* Commit this directory. Do not rename the marker file `.fastapi-modular-migrations` or edit `env.py`.
"""


class SkeletonError(MigrationError):
    """The skeleton cannot be created or is not applicable (message is safe to print)."""


@dataclass(frozen=True)
class InitializationPlan:
    action: str
    package: str | None = None


@dataclass
class InitializationResult:
    """What :func:`apply` created; :meth:`rollback` restores the project exactly (only valid before a revision exists)."""

    created: tuple[str, ...]
    _undo: Callable[[], None] = field(repr=False, default=lambda: None)

    def rollback(self) -> None:
        self._undo()


# ---------------------------------------------------------------------------------------------------- definition


def skeleton_files(package: str) -> dict[str, str]:
    """``{project-relative path: content}`` of the skeleton (pure: no filesystem writes, no database)."""
    mako = resources.files("fastapi_modular_framework").joinpath("migrations", "script.py.mako").read_text(encoding="utf-8")
    return {
        f"{DIRECTORY}/{MARKER_FILENAME}": json.dumps({"schema": MARKER_SCHEMA, "package": package}),
        f"{DIRECTORY}/env.py": SHIM_HEADER + "\n" + _ENV_BODY,
        f"{DIRECTORY}/script.py.mako": mako,
        f"{DIRECTORY}/versions/.gitkeep": "",
        f"{DIRECTORY}/README.md": _README,
    }


def pyproject_table(package: str, newline: str = "\n") -> str:
    """The ``[tool.fastapi-modular.migrations]`` table; the version-table name is generated here, once."""
    version_table = names.generate_version_table_name(package)
    lines = [
        "# Project migrations (managed by fastapi-modular; version_table was generated once and is never recomputed).",
        f"[tool.{CONFIG_TABLE}.migrations]",
        "enabled = true",
        f'directory = "{DIRECTORY}"',
        f'version_table = "{version_table}"',
        f'models_module = "{package}.models"',
    ]
    return newline.join(lines) + newline


def validate(root_or_files: Path | Mapping[str, str]) -> None:
    """Validate a skeleton with the existing project-scope loader (a directory, or ``{path: content}`` incl. ``pyproject.toml``)."""
    if isinstance(root_or_files, Mapping):
        with tempfile.TemporaryDirectory(prefix="fmf-skeleton-") as tmp:
            root = Path(tmp)
            for relative, content in root_or_files.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="")
            scope = load_project_scope(root)
    else:
        scope = load_project_scope(Path(root_or_files))
    if scope is None:
        raise SkeletonError("The project migration configuration does not enable project migrations.")


# ---------------------------------------------------------------------------------------------------- existing projects


def decide(root: Path) -> InitializationPlan:
    """The decision table for an existing project (see ``STEP_9_PHASE_3_3_IMPLEMENTATION_PLAN.md`` section 2.2)."""
    root = Path(root).resolve()
    data = _read_toml(root)  # {} when absent, None when unreadable
    table = ((data or {}).get("tool", {}) or {}).get(CONFIG_TABLE, {})
    section = table.get("migrations") if isinstance(table, dict) else None
    if data is not None and section is not None:  # rows 2/3: configuration exists, the loader decides
        scope = load_project_scope(root)
        if scope is None:
            raise SkeletonError("Project migrations are disabled: set [tool.fastapi-modular.migrations] enabled = true in pyproject.toml.")
        return InitializationPlan(USE_EXISTING, scope.package)
    if (root / "alembic.ini").is_file():  # row 1: the project's own Alembic setup (framework checkout or user-owned)
        return InitializationPlan(LEGACY)
    if data is None:
        raise SkeletonError("pyproject.toml could not be read, so project migrations cannot be set up.")
    if not (root / "pyproject.toml").is_file():
        raise SkeletonError("pyproject.toml is missing: project migrations are configured there.")
    package = table.get("package") if isinstance(table, dict) else None
    if not valid_package_name(package):
        raise SkeletonError(
            f'Add the application package to pyproject.toml first:\n[tool.{CONFIG_TABLE}]\npackage = "<your_package>"\n'
            "(a valid lower-case Python package name)."
        )
    if os.path.lexists(root / DIRECTORY):  # rows 5/6: never adopted, never modified
        raise SkeletonError(
            f"'{DIRECTORY}' already exists and is not managed by fastapi-modular; it is never adopted or modified. "
            "Nothing was changed."
        )
    return InitializationPlan(INITIALIZE, package)


def apply(root: Path, plan: InitializationPlan) -> InitializationResult:
    """Write the skeleton and append the configuration table. Validated first; exclusive directory creation; restorable."""
    root = Path(root).resolve()
    if plan.action != INITIALIZE or not plan.package:
        raise SkeletonError("There is nothing to initialise.")
    pyproject = root / "pyproject.toml"
    try:
        original = pyproject.read_bytes()
        newline = "\r\n" if b"\r\n" in original else "\n"
        addition = pyproject_table(plan.package, newline)
        appended = original + (b"" if original.endswith(b"\n") else newline.encode()) + addition.encode("utf-8")
        files = skeleton_files(plan.package)
        validate({**files, "pyproject.toml": appended.decode("utf-8")})
        tomllib.loads(appended.decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        raise SkeletonError("pyproject.toml could not be read or extended safely. Nothing was changed.") from None

    target = root / DIRECTORY
    try:
        os.mkdir(target)  # exclusive: a concurrent first run (or a late foreign directory) loses here
    except FileExistsError:
        raise SkeletonError(f"'{DIRECTORY}' already exists and is not managed by fastapi-modular. Nothing was changed.") from None
    except OSError:
        raise SkeletonError("The migrations directory could not be created. Nothing was changed.") from None

    temporary = root / f".pyproject.tmp-{uuid.uuid4().hex[:8]}"

    def restore() -> None:
        shutil.rmtree(target, ignore_errors=True)
        temporary.unlink(missing_ok=True)
        if pyproject.read_bytes() != original:
            temporary.write_bytes(original)
            os.chmod(temporary, stat.S_IMODE(pyproject.stat().st_mode))
            os.replace(temporary, pyproject)

    try:
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="") as handle:
                handle.write(content)
        temporary.write_bytes(appended)
        os.chmod(temporary, stat.S_IMODE(pyproject.stat().st_mode))
        os.replace(temporary, pyproject)
    except BaseException as exc:
        try:
            shutil.rmtree(target, ignore_errors=True)
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        if isinstance(exc, OSError):
            raise SkeletonError("The project migration skeleton could not be written; nothing was changed.") from None
        raise
    return InitializationResult(created=tuple(sorted(files)) + ("pyproject.toml",), _undo=restore)
