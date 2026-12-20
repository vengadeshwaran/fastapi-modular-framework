"""Alembic integration: a thin, centralized wrapper around the existing setup.

Alembic remains the migration engine. This module only

* builds an Alembic ``Config`` from the project's own ``alembic.ini``
  (which in turn runs ``alembic/env.py`` and the app's database settings),
* calls Alembic's public ``command`` / ``ScriptDirectory`` /
  ``MigrationContext`` APIs,
* translates failures into safe, credential-free messages.

No SQL is executed here other than Alembic's own reads of ``alembic_version``.
"""

from dataclasses import dataclass
from pathlib import Path
import contextlib
import ctypes
import errno
import io
import os
import re
import sys
import uuid
from typing import Callable

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy.exc import SQLAlchemyError

from fastapi_modular_framework.cli.services.database import (
    check_connection,
    import_error_to_cli_error,
    is_missing_driver_error,
    safe_connection_error,
    temporary_engine,
)
from fastapi_modular_framework.cli.utils.errors import (
    DatabaseConnectionError,
    InvalidNameError,
    MigrationError,
    MigrationUsageError,
)
from fastapi_modular_framework.cli.services.migration_scopes import (  # noqa: F401 - re-exported for compatibility
    BUNDLED_VERSION_DIRECTORIES,
    MigrationScope,
    bundled_config,
    framework_scope,
    load_project_scope,
    parse_scope_name,
)
from fastapi_modular_framework.cli.services import migration_preflight
from fastapi_modular_framework.cli.services.migration_plan import (
    ALL_SCOPES,
    ROLLBACK_SCOPES,
    default_scope,
    parse_scope,
    require_project_scope,
)
from fastapi_modular_framework.cli.services import project_migration_skeleton as skeleton
from fastapi_modular_framework.framework.logging import redact
from fastapi_modular_framework.migrations.names import FRAMEWORK_VERSION_TABLE, RESERVED_FRAMEWORK_TABLES
from fastapi_modular_framework.migrations.runtime import MigrationRuntimeError

MAX_MESSAGE_LENGTH = 100
_MESSAGE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-]*$")


@dataclass(frozen=True)
class RevisionInfo:
    """One migration script, oldest first by ``order``."""

    order: int
    revision: str
    parents: tuple[str, ...]
    message: str
    is_head: bool
    branch_labels: tuple[str, ...]


@dataclass(frozen=True)
class MigrationStatus:
    """Read-only snapshot of database vs. migration scripts."""

    current: tuple[str, ...]  # revisions recorded in the database
    heads: tuple[str, ...]  # latest revisions available in scripts
    applied: tuple[RevisionInfo, ...]
    pending: tuple[RevisionInfo, ...]
    unknown_current: tuple[str, ...]  # DB revisions with no matching script

    @property
    def has_multiple_heads(self) -> bool:
        return len(self.heads) > 1


@dataclass(frozen=True)
class RollbackPlan:
    """What a rollback will do: an absolute target (a revision id or ``base``) and the revisions undone, newest first."""

    scope: str
    current: tuple[str, ...]
    target: str
    undo: tuple[RevisionInfo, ...]


def ensure_linear_history(status: MigrationStatus) -> None:
    """Refuse to upgrade when the history is branched or the database is unknown."""
    if status.unknown_current:
        raise MigrationError(
            f"The database is at revision(s) {', '.join(status.unknown_current)} "
            f"which have no migration script in this project."
        )
    if status.has_multiple_heads:
        raise MigrationError(
            f"Multiple migration heads detected ({', '.join(status.heads)}). "
            f"Merge them first with 'alembic merge heads'."
        )


def validate_migration_message(message: str) -> str:
    """Return a cleaned migration message or raise :class:`InvalidNameError`."""
    cleaned = message.strip()
    if not cleaned:
        raise InvalidNameError("Migration message must not be empty.")
    if len(cleaned) > MAX_MESSAGE_LENGTH:
        raise InvalidNameError(
            f"Migration message is too long (max {MAX_MESSAGE_LENGTH} characters)."
        )
    if not _MESSAGE_PATTERN.match(cleaned):
        raise InvalidNameError(
            "Invalid migration message: use letters, digits, spaces, '_' or '-' "
            "and start with a letter or digit (e.g. create_products_table)."
        )
    return cleaned


def safe_error_text(exc: BaseException) -> str:
    """One-line, redacted description of an exception (no tracebacks/URLs)."""
    if isinstance(exc, SQLAlchemyError):
        orig = getattr(exc, "orig", None)
        # Database errors may embed connection details: keep only the class.
        return f"{type(exc).__name__}" + (f" ({type(orig).__name__})" if orig else "")
    first_line = (str(exc).strip().splitlines() or [""])[0]
    return redact(f"{type(exc).__name__}: {first_line}" if first_line else type(exc).__name__)


class MigrationService:
    """All Alembic interaction for the CLI."""

    def __init__(self, root: Path, config: Config | None = None, scope: MigrationScope | None = None) -> None:
        self.root = root.resolve()
        self.scope = scope or framework_scope()
        ini = self.root / "alembic.ini"
        injected = config is not None
        if config is None:
            if not ini.is_file():
                raise MigrationError(
                    f"Alembic configuration not found: {ini.name} "
                    f"(expected in the project root)."
                )
            config = Config(str(ini))
        self.config = config
        self.bundled = injected and not ini.is_file() and self.scope.is_framework
        self._script: ScriptDirectory | None = None

    @classmethod
    def for_project(cls, root: Path) -> "MigrationService":
        """The project's own ``alembic.ini`` when it has one (a framework checkout), else the bundled migrations.

        A project that configured project migrations must have a valid setup: a broken one is an error here, never a silent
        fall back to the framework migrations. Project migrations themselves are selected with :meth:`for_scope`.
        """
        load_project_scope(root)
        return cls.for_scope(root, "framework")

    @classmethod
    def for_scope(cls, root: Path, scope: str) -> "MigrationService":
        """The service of one explicitly chosen scope; scopes never mix."""
        if parse_scope_name(scope) == "project":
            project = load_project_scope(root)
            if project is None:
                raise MigrationError("This project has no project migrations configured ([tool.fastapi-modular.migrations] enabled = true).")
            return cls(root, project.alembic_config(root), project)
        if (root / "alembic.ini").is_file():
            return cls(root)
        return cls(root, framework_scope().alembic_config(root), framework_scope())

    # -- scripts (no database access) -------------------------------------
    @property
    def script(self) -> ScriptDirectory:
        """The script directory configured by ``alembic.ini``."""
        if self._script is None:
            try:
                self._script = ScriptDirectory.from_config(self.config)
            except CommandError as exc:
                raise MigrationError(f"Invalid Alembic configuration: {exc}") from None
        return self._script

    def _info(self, order: int, rev: Script, heads: set[str]) -> RevisionInfo:
        down = rev.down_revision
        parents = (down,) if isinstance(down, str) else tuple(down or ())
        return RevisionInfo(
            order=order,
            revision=rev.revision,
            parents=parents,
            message=rev.doc or "",
            is_head=rev.revision in heads,
            branch_labels=tuple(sorted(rev.branch_labels or ())),
        )

    def history(self) -> list[RevisionInfo]:
        """Every migration oldest -> newest (Alembic's own topological order)."""
        heads = set(self.script.get_heads())
        revisions = list(self.script.walk_revisions("base", "heads"))
        revisions.reverse()
        return [self._info(i, rev, heads) for i, rev in enumerate(revisions, start=1)]

    def heads(self) -> tuple[str, ...]:
        """Latest revision id(s) in the scripts."""
        return tuple(self.script.get_heads())

    # -- database reads ---------------------------------------------------
    def current_revisions(self) -> tuple[str, ...]:
        """Revision id(s) recorded in the database (read-only)."""
        try:
            with temporary_engine() as engine, engine.connect() as connection:
                context = MigrationContext.configure(connection, opts={"version_table": self.scope.version_table})
                return tuple(sorted(context.get_current_heads()))
        except ImportError as exc:
            raise import_error_to_cli_error(exc) from exc
        except (SQLAlchemyError, OSError) as exc:
            raise DatabaseConnectionError(safe_connection_error(exc)) from exc

    def status(self) -> MigrationStatus:
        """Compare database state with scripts without modifying anything."""
        history = self.history()
        by_id = {info.revision: info for info in history}
        current = self.current_revisions()

        applied_ids: set[str] = set()
        unknown: list[str] = []
        stack = list(current)
        while stack:
            rev_id = stack.pop()
            if rev_id in applied_ids:
                continue
            info = by_id.get(rev_id)
            if info is None:
                unknown.append(rev_id)
                continue
            applied_ids.add(rev_id)
            stack.extend(info.parents)

        return MigrationStatus(
            current=current,
            heads=self.heads(),
            applied=tuple(i for i in history if i.revision in applied_ids),
            pending=tuple(i for i in history if i.revision not in applied_ids),
            unknown_current=tuple(unknown),
        )

    # -- Alembic commands -------------------------------------------------
    def create_revision(self, message: str, *, autogenerate: bool = True) -> Script:
        """Create a revision through ``alembic revision`` (never writes into the installed package)."""
        if self.scope.is_project:
            return self._create_project_revision(message, autogenerate=autogenerate)
        if self.bundled:
            raise MigrationError(
                "make:migration needs the project's own alembic.ini: the bundled framework migrations live inside the "
                "installed package and are never modified. Project migrations are created in the project's own "
                "'migrations/' directory (see docs/migration-packaging.md)."
            )
        cleaned = validate_migration_message(message)
        if autogenerate:
            check_connection()  # autogenerate compares models with the live schema
        result = self._run(
            lambda: command.revision(
                self.config,
                message=cleaned,
                autogenerate=autogenerate,
                version_path=self._version_path(),
            ),
            "Could not create the migration",
        )
        if isinstance(result, list):  # only returned for multiple branch heads
            result = result[0]
        return result  # type: ignore[no-any-return]

    def _create_project_revision(self, message: str, *, autogenerate: bool) -> Script:
        """A project revision: independent chain, project-specific id and file name, never overwrites, validated after writing."""
        cleaned = validate_migration_message(message)
        script = self.script
        heads = script.get_heads()
        if len(heads) > 1:
            raise MigrationError(f"Multiple project migration heads detected ({', '.join(heads)}). Merge them first with 'alembic merge heads'.")
        slug = _slug(cleaned)
        for rev in script.walk_revisions("base", "heads"):
            if _slug(rev.doc or "") == slug or (rev.path and Path(rev.path).stem.endswith("_" + slug)):
                raise MigrationError(f"A project migration named '{slug}' already exists; choose a different message.")
        existing = {rev.revision for rev in script.walk_revisions("base", "heads")}
        for _ in range(5):
            revision_id = new_revision_id()
            if revision_id not in existing:
                break
        else:
            raise MigrationError("Could not find an unused revision id; run the command again.")

        if autogenerate:
            check_connection()  # autogenerate compares the models with the live schema
            framework = MigrationService.for_scope(self.root, "framework")
            framework_heads = tuple(sorted(framework.heads()))
            if tuple(sorted(framework.current_revisions())) != framework_heads:
                raise MigrationError(
                    "The framework tables are not at the latest framework revision. "
                    "Run 'python manage.py migrate --scope framework' first, then run make:migration again."
                )
            if tuple(sorted(self.current_revisions())) != tuple(sorted(heads)):
                raise MigrationError(
                    "This database has pending project migrations. Apply them with 'python manage.py migrate --scope project' "
                    "before generating a new migration, so the new revision is compared with an up-to-date schema."
                )
            self.config.attributes["fmf_autogenerate"] = True
        def generate():  # type: ignore[no-untyped-def]
            # Alembic prints 'Generating <absolute path>'; the command prints the project-relative path instead.
            with contextlib.redirect_stdout(io.StringIO()), _exclusive_revision_writer():
                return command.revision(self.config, message=cleaned, autogenerate=autogenerate, rev_id=revision_id)

        result = self._run(generate, "Could not create the migration")
        if isinstance(result, list):
            result = result[0]
        path = Path(result.path)
        reserved = set(RESERVED_FRAMEWORK_TABLES) | {FRAMEWORK_VERSION_TABLE, self.scope.version_table}
        problems = migration_preflight.validate_revision_file(path, reserved)
        if problems:
            path.unlink(missing_ok=True)
            raise MigrationError("The generated migration was rejected and removed:\n" + "\n".join(f"  - {p}" for p in problems))
        return result  # type: ignore[no-any-return]

    def _version_path(self) -> str | None:
        """Where new revisions go when several ``version_locations`` exist.

        The queue tables' migration lives in a second location (``app/queue/migrations``);
        user migrations always belong in ``<script_location>/versions``.
        """
        if not self.config.get_main_option("version_locations"):
            return None
        return str(Path(self.config.get_main_option("script_location") or "alembic") / "versions")

    def upgrade(self, target: str = "head") -> None:
        """Run ``alembic upgrade``."""
        self._run(lambda: command.upgrade(self.config, target), "Migration failed")

    def downgrade(self, target: str, *, expected_current: tuple[str, ...] | None = None) -> None:
        """Run ``alembic downgrade`` (``-1``, a revision id, or ``base``).

        ``expected_current`` asks the runtime to verify, after the migration lock is held, that the database is still at the
        revision(s) the caller confirmed (the expected-current guard).
        """
        if expected_current is not None:
            self.config.attributes["fmf_expected_current"] = tuple(expected_current)
        try:
            self._run(lambda: command.downgrade(self.config, target), "Rollback failed")
        finally:
            self.config.attributes.pop("fmf_expected_current", None)

    def rollback_plan(self, *, steps: int | None = None, to: str | None = None) -> RollbackPlan:
        """Resolve an absolute rollback target within this scope's chain (``steps`` or an explicit earlier revision)."""
        current = self.current_revisions()
        if not current:
            raise MigrationError("Nothing to roll back: the database has no applied migrations.")
        if len(current) > 1:
            raise MigrationError("The database is at multiple heads; roll back a specific revision with Alembic directly.")
        by_id = {i.revision: i for i in self.history()}
        origin = position = current[0]
        if origin not in by_id:
            raise MigrationError(f"Database revision '{origin}' has no migration script.")
        if to is not None and to != "base":
            if to not in by_id:
                raise MigrationError(f"'{to}' is not a revision of the {self.scope.name} migrations.")
            if to == origin:
                raise MigrationError(f"The database is already at revision '{to}'. Nothing to roll back.")
        undo: list[RevisionInfo] = []
        wanted = steps if to is None else None
        while True:
            if to is not None and position == to:
                break
            if wanted is not None and len(undo) == wanted:
                break
            if position == "base":
                if to == "base":
                    break
                if to is not None:
                    raise MigrationError(f"'{to}' is not an earlier revision of the current revision {origin}.")
                raise MigrationError(
                    f"Cannot roll back {steps} migration(s): only {len(undo)} can be rolled back from revision {origin}. Use a smaller --steps value."
                )
            info = by_id.get(position)
            if info is None:
                raise MigrationError(f"Database revision '{position}' has no migration script.")
            if len(info.parents) > 1:
                raise MigrationError("Cannot roll back across a merge point automatically.")
            undo.append(info)
            position = info.parents[0] if info.parents else "base"
        return RollbackPlan(scope=self.scope.name, current=current, target=position, undo=tuple(undo))

    def _run(self, action, failure_prefix: str):  # type: ignore[no-untyped-def]
        """Run an Alembic action, converting errors to safe messages (never swallowed)."""
        try:
            return action()
        except (MigrationError, DatabaseConnectionError):
            raise
        except MigrationRuntimeError as exc:
            raise MigrationError(str(exc)) from None
        except ImportError as exc:
            if is_missing_driver_error(exc):
                raise DatabaseConnectionError(safe_connection_error(exc)) from exc
            # Any other ImportError is a bug in a migration/env script.
            raise MigrationError(f"{failure_prefix}: {safe_error_text(exc)}") from exc
        except SQLAlchemyError as exc:
            # Connectivity is verified up-front by callers, so an error here
            # happened while executing migration steps.
            raise MigrationError(f"{failure_prefix}: {safe_error_text(exc)}") from None
        except Exception as exc:  # noqa: BLE001 - re-raised as a safe CLIError
            raise MigrationError(f"{failure_prefix}: {safe_error_text(exc)}") from None

    # -- helpers for commands ----------------------------------------------
    def rollback_target(self, steps: int) -> tuple[str, str]:
        """Return (alembic target, human description) for rolling back ``steps``.

        Raises :class:`MigrationError` when there is nothing to roll back, more
        steps are requested than the history allows, or the position is
        ambiguous (multiple database heads or a merge point).
        """
        current = self.current_revisions()
        if not current:
            raise MigrationError("Nothing to roll back: the database has no applied migrations.")
        if len(current) > 1:
            raise MigrationError(
                "The database is at multiple heads; roll back a specific revision "
                "with Alembic directly."
            )
        by_id = {i.revision: i for i in self.history()}
        origin = position = current[0]
        for taken in range(steps):
            if position == "base":
                raise MigrationError(
                    f"Cannot roll back {steps} migration(s): only {taken} can be "
                    f"rolled back from revision {origin}. Use a smaller --steps value."
                )
            info = by_id.get(position)
            if info is None:
                raise MigrationError(f"Database revision '{position}' has no migration script.")
            if len(info.parents) > 1:
                raise MigrationError("Cannot roll back across a merge point automatically.")
            position = info.parents[0] if info.parents else "base"
        return f"-{steps}", position



# ---------------------------------------------------------------------------------------------------- module functions


_RENAME_NOREPLACE_LINUX = 1  # renameat2(2) flag
_RENAME_EXCL_DARWIN = 0x4  # renamex_np(3) flag
_AT_FDCWD = -100


def _rename_noreplace(temporary: Path, destination: Path) -> bool:
    """Atomically rename ``temporary`` to ``destination``, failing instead of replacing an existing file.

    Returns ``True`` once the file is published. Raises ``FileExistsError`` if ``destination`` exists. Returns ``False``
    when this platform or filesystem has no atomic no-replace rename (the caller must then refuse; it must never fall back
    to writing into the destination, which would let readers see a partial file).

    * Windows: ``os.rename`` is ``MoveFileEx`` without ``MOVEFILE_REPLACE_EXISTING`` and refuses an existing target.
    * Linux: ``renameat2(..., RENAME_NOREPLACE)`` (glibc >= 2.28, kernel >= 3.15, filesystem support required).
    * macOS: ``renamex_np(..., RENAME_EXCL)``.
    * Anything else: unsupported.
    """
    if sys.platform == "win32":
        os.rename(temporary, destination)  # raises FileExistsError when the destination exists
        return True
    if sys.platform not in ("linux", "darwin"):
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "linux":
            call, args = libc.renameat2, (_AT_FDCWD, os.fsencode(temporary), _AT_FDCWD, os.fsencode(destination), _RENAME_NOREPLACE_LINUX)
        else:
            call, args = libc.renamex_np, (os.fsencode(temporary), os.fsencode(destination), _RENAME_EXCL_DARWIN)
    except (OSError, AttributeError):  # no libc handle, or the symbol is missing (old libc)
        return False
    ctypes.set_errno(0)
    if call(*args) == 0:
        return True
    code = ctypes.get_errno()
    if code == errno.EEXIST:
        raise FileExistsError(code, os.strerror(code), str(destination))
    if code in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):  # kernel or filesystem lacks the flag
        return False
    raise OSError(code, os.strerror(code), str(destination))


def _publish_exclusive(temporary: Path, destination: Path) -> None:
    """Publish the finished ``temporary`` file as ``destination``: atomically, complete, and never over an existing file.

    Strategies, in order, all of which make the whole file appear at once and fail with ``FileExistsError`` if the
    destination appeared in the meantime:

    1. ``os.link`` (hard link; the temporary is removed by the caller afterwards);
    2. an atomic no-replace rename (:func:`_rename_noreplace`) where hard links are unavailable.

    If neither exists the revision is **not** written: creating the destination with ``O_EXCL`` and then writing into it
    prevents overwriting but lets a reader see a half-written revision, so it is refused with a clear message.
    """
    try:
        os.link(temporary, destination)
        return
    except FileExistsError:
        raise
    except OSError:
        pass  # hard links not supported here (filesystem, permissions, platform)
    if _rename_noreplace(temporary, destination):
        return
    raise MigrationError(
        "Cannot create the migration file safely: this platform/filesystem supports neither hard links nor an atomic "
        "no-replace rename, so a complete file cannot be published without risking a partial one. Nothing was written."
    )


@contextlib.contextmanager
def _exclusive_revision_writer():  # type: ignore[no-untyped-def]
    """Within the block, Alembic writes new revision files exclusively (never opening an existing target with "w").

    Alembic renders the template into a hidden temporary file next to the target (no ``.py`` suffix, so it is never mistaken
    for a revision); the finished file is then published with :func:`_publish_exclusive`. The temporary file is removed on
    every outcome, and an existing target is left byte-for-byte unchanged.
    """
    from unittest import mock

    from alembic.util import template_to_file

    def generate(self, src, dest, **kw):  # type: ignore[no-untyped-def]
        dest = Path(dest)
        temporary = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            template_to_file(src, temporary, self.output_encoding, **kw)
            try:
                _publish_exclusive(temporary, dest)
            except FileExistsError:
                raise MigrationError(
                    f"The migration file '{dest.name}' already exists (created at the same time?); nothing was overwritten. "
                    "Run the command again."
                ) from None
        finally:
            temporary.unlink(missing_ok=True)

    with mock.patch.object(ScriptDirectory, "_generate_template", generate):
        yield


def new_revision_id() -> str:
    """A fresh 12-hex-digit revision id (independent of the framework's descriptive ids)."""
    return uuid.uuid4().hex[-12:]


def _slug(text: str) -> str:
    return "_".join(re.findall(r"\w+", text)).lower()


def create_project_migration(root: Path, message: str, *, empty: bool) -> tuple[Script, "skeleton.InitializationResult | None"]:
    """``make:migration`` for the project at ``root``: initialises the skeleton first when this is the first migration.

    Returns the new revision and what initialisation created (``None`` when nothing was created). A failure after
    initialisation restores the project exactly as it was.
    """
    plan = skeleton.decide(root)
    if plan.action == skeleton.LEGACY:
        return MigrationService.for_project(root).create_revision(message, autogenerate=not empty), None
    created = None
    if plan.action == skeleton.INITIALIZE:
        validate_migration_message(message)
        created = skeleton.apply(root, plan)
    try:
        script = MigrationService.for_scope(root, "project").create_revision(message, autogenerate=not empty)
    except BaseException:
        if created is not None:
            created.rollback()
        raise
    return script, created


@dataclass(frozen=True)
class ScopeRun:
    scope: str
    pending: tuple[RevisionInfo, ...]
    before: tuple[str, ...]
    after: tuple[str, ...]


@dataclass(frozen=True)
class MigrateOutcome:
    runs: tuple[ScopeRun, ...]
    warnings: tuple[str, ...] = ()


def _state_note() -> str:
    """Honest statement about what a failed run may have left behind (PostgreSQL rolls a scope back as a whole)."""
    from fastapi_modular_framework.core.config import get_settings

    try:
        postgresql = get_settings().sqlalchemy_database_url.startswith("postgresql")
    except Exception:  # noqa: BLE001 - never let a diagnostic hide the real error
        postgresql = False
    if postgresql:
        return "The failed scope was rolled back as a whole."
    return (
        "This database backend does not run DDL transactionally, so a failed run may be partially applied: "
        "verify the schema or restore a backup before retrying."
    )


def _reread(service: "MigrationService") -> str:
    try:
        return ", ".join(service.current_revisions()) or "base"
    except Exception:  # noqa: BLE001 - diagnostics only
        return "unknown"


def _first_line(exc: BaseException) -> str:
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0]


def _partial_report(selected: list[tuple[str, "MigrationService"]], runs: list["ScopeRun"], failed: str, cause: BaseException) -> str:
    lines = ["Migration did not complete."]
    not_run: list[str] = []
    for name, service in selected:
        title = name.capitalize()
        done = next((r for r in runs if r.scope == name), None)
        if name == failed:
            lines.append(f"  {title}: FAILED - {_first_line(cause)}  (current: {_reread(service)})")
        elif done is not None and done.pending:
            lines.append(f"  {title}: applied {', '.join(done.before) or 'base'} -> {', '.join(done.after) or 'base'}  (current: {_reread(service)})")
        elif done is not None:
            lines.append(f"  {title}: up to date  (current: {_reread(service)})")
        else:
            not_run.append(name)
    lines.append("  Not run: " + (", ".join(not_run) if not_run else "-"))
    if failed == "project":
        lines.append("The framework migrations stay applied; fix the project migration and run 'python manage.py migrate --scope project'.")
    else:
        lines.append("Fix the problem above, then run 'python manage.py migrate'.")
    lines.append(_state_note())
    return "\n".join(lines)


def _scopes_of(root: Path) -> bool:
    """Whether project migrations are configured (a broken configuration is an error, never a silent fall back)."""
    return load_project_scope(root) is not None


def run_migrate(
    root: Path,
    scope: str = "all",
    *,
    framework: MigrationService | None = None,
    project: MigrationService | None = None,
    announce: Callable[[str, MigrationStatus], None] | None = None,
) -> MigrateOutcome:
    """``migrate``: pre-flight (read-only) for every selected scope, then framework before project."""
    scope = parse_scope(scope)
    framework = framework or MigrationService.for_project(root)  # also rejects a configured-but-broken project setup
    has_project = project is not None or load_project_scope(root) is not None
    if scope == "project":
        require_project_scope(has_project)
    if has_project and project is None and scope in ("project", "all"):
        project = MigrationService.for_scope(root, "project")
    if project is not None and scope in ("project", "all"):
        migration_preflight.ensure_project_files_valid(project, framework)
    selected: list[tuple[str, MigrationService]] = []
    if scope in ("all", "framework"):
        selected.append(("framework", framework))
    if scope in ("all", "project") and project is not None:
        selected.append(("project", project))

    statuses: dict[str, MigrationStatus] = {}
    for name, service in selected:
        statuses[name] = service.status()  # the first call also verifies the database is reachable
        ensure_linear_history(statuses[name])
    names = [n for n, _ in selected]
    effective = "all" if len(names) == 2 else names[0]
    warnings = migration_preflight.run_preflight(
        root, effective, framework=framework, project=project if "project" in names else None
    )

    runs: list[ScopeRun] = []
    for name, service in selected:
        status = statuses[name]
        if announce is not None and status.pending:
            announce(name, status)
        if status.pending:
            try:
                service.upgrade("head")
            except MigrationError as exc:
                if len(selected) == 1:
                    raise
                raise MigrationError(_partial_report(selected, runs, name, exc)) from None
        after = service.current_revisions() if status.pending else status.current
        runs.append(ScopeRun(name, status.pending, status.current, after))
    return MigrateOutcome(tuple(runs), tuple(warnings))


# ---------------------------------------------------------------------------------------------------- rollback


@dataclass(frozen=True)
class PreparedRollback:
    service: MigrationService
    plan: RollbackPlan
    scope: str
    production: bool


def _refuse(title: str, problems: list[str]) -> None:
    raise MigrationError(f"{title}; nothing was changed:\n" + "\n".join(f"  - {p}" for p in problems))


def prepare_rollback(root: Path, scope: str | None, *, steps: int | None, to: str | None) -> PreparedRollback:
    """Everything a rollback checks before it may ask for confirmation: scope, production block, target, irreversible and requirement checks."""
    from fastapi_modular_framework.core.config import get_settings

    if steps is not None and to is not None:
        raise MigrationUsageError("Use either --steps or --to, not both.")
    configured = _scopes_of(root)
    chosen = parse_scope(scope, allowed=ROLLBACK_SCOPES) if scope else default_scope(configured)
    if chosen == "project":
        require_project_scope(configured)
    production = get_settings().is_production
    if chosen == "framework" and production:  # evaluated before any database access; no flag overrides it
        raise MigrationError(
            "Rolling back the framework migrations is blocked when ENVIRONMENT=production: it can destroy the tables the application and its "
            "authentication depend on. Restore a database backup and deploy the previous framework package version instead."
        )
    service = MigrationService.for_scope(root, chosen)
    project = MigrationService.for_scope(root, "project") if configured else None
    if configured:
        framework = service if chosen == "framework" else MigrationService.for_scope(root, "framework")
        migration_preflight.ensure_project_files_valid(project, framework)  # type: ignore[arg-type]
    plan = service.rollback_plan(steps=None if to is not None else (steps or 1), to=to)
    problems = migration_preflight.rollback_problems(service, [i.revision for i in plan.undo], project)
    if problems:
        _refuse("Rollback refused", problems)
    return PreparedRollback(service=service, plan=plan, scope=chosen, production=production)


def execute_rollback(prepared: PreparedRollback) -> tuple[str, ...]:
    """Run the confirmed rollback to its absolute target; on failure report the re-read state (redacted)."""
    service = prepared.service
    try:
        service.downgrade(prepared.plan.target, expected_current=prepared.plan.current)
    except MigrationError as exc:
        raise MigrationError(f"{exc}\nCurrent revision: {_reread(service)}\n{_state_note()}") from None
    return service.current_revisions()


# ---------------------------------------------------------------------------------------------------- reset


@dataclass(frozen=True)
class ResetScope:
    name: str
    service: MigrationService
    current: tuple[str, ...]


@dataclass(frozen=True)
class PreparedReset:
    scopes: tuple[ResetScope, ...]  # execution order: project, then framework


def prepare_reset(root: Path, scope: str | None) -> PreparedReset:
    """Scope, production block and the OD-7 pre-flight (irreversible ranges, requirements), all before any scope is changed."""
    from fastapi_modular_framework.core.config import get_settings

    configured = _scopes_of(root)
    chosen = parse_scope(scope) if scope else default_scope(configured)
    if chosen in ("project", "all"):
        require_project_scope(configured)
    if get_settings().is_production:
        raise MigrationError("migrate:reset is disabled when ENVIRONMENT=production.")
    names = ["project", "framework"] if chosen == "all" else [chosen]
    services = {n: MigrationService.for_scope(root, n) for n in names}
    project = services.get("project") or (MigrationService.for_scope(root, "project") if configured else None)
    if configured:
        framework_service = services.get("framework") or MigrationService.for_scope(root, "framework")
        migration_preflight.ensure_project_files_valid(project, framework_service)  # type: ignore[arg-type]
    problems: list[str] = []
    scopes: list[ResetScope] = []
    for name in names:
        service = services[name]
        status = service.status()
        ensure_linear_history(status)
        scopes.append(ResetScope(name, service, status.current))
        if not status.current:
            continue
        undone = [i.revision for i in status.applied]
        guard = project if (name == "framework" and "project" not in names) else None  # a project reset removes its own requirements first
        problems += migration_preflight.rollback_problems(service, undone, guard)
    if problems:
        _refuse("Reset refused", problems)
    return PreparedReset(scopes=tuple(scopes))


def execute_reset(prepared: PreparedReset) -> dict[str, tuple[str, ...]]:
    """Downgrade each scope to base (project first); a failure names the scopes already reset."""
    done: list[str] = []
    final: dict[str, tuple[str, ...]] = {}
    for scope in prepared.scopes:
        if not scope.current:
            final[scope.name] = ()
            continue
        try:
            scope.service.downgrade("base", expected_current=scope.current)
        except MigrationError as exc:
            earlier = f"Already reset: {', '.join(done)}.\n" if done else ""
            raise MigrationError(f"{exc}\n{earlier}{scope.name.capitalize()} current revision: {_reread(scope.service)}\n{_state_note()}") from None
        done.append(scope.name)
        final[scope.name] = scope.service.current_revisions()
    return final
