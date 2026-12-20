"""Project root discovery, project layout detection and path safety.

A *project root* is a directory that contains ``manage.py`` **and** a recognisable application package. The package is
found with one deterministic strategy (first match wins):

1. **Configured:** ``[tool.fastapi-modular] package = "blog_api"`` in the root's ``pyproject.toml`` (written by
   ``create:project``). The name must be a valid identifier and the directory must exist inside the root.
2. **Framework checkout:** ``src/fastapi_modular_framework/`` next to a ``pyproject.toml`` of this distribution.
3. **Legacy layout:** an ``app/`` directory (projects and checkouts created before the framework became a package).
4. **Discovery:** the single top-level directory that is a Python package with ``main.py`` and ``api/`` (projects
   generated before the configuration table existed). Zero or several candidates never guess.

The search walks up from the start directory and stops at the **first** directory that has ``manage.py``: a project is never
silently replaced by an unrelated parent project.
"""

from dataclasses import dataclass
import keyword
from pathlib import Path
import tomllib

from fastapi_modular_framework.cli.utils.errors import ProjectRootError, UnsafePathError

PROJECT_MARKERS = ("manage.py",)
#: ``[tool.<name>]`` table of ``pyproject.toml`` that records the project's application package.
CONFIG_TABLE = "fastapi-modular"
FRAMEWORK_PACKAGE = "fastapi_modular_framework"
FRAMEWORK_DISTRIBUTION = "fastapi-modular-framework"
LEGACY_PACKAGE = "app"
#: Top-level directories that are never an application package.
_NOT_PACKAGES = frozenset({"config", "tests", "test", "docs", "venv", "env", "node_modules", "build", "dist", "src", "tools", "scripts"})

KIND_PROJECT = "project"  # generated project: <package>/ at the root
KIND_CHECKOUT = "checkout"  # the framework's own repository: src/fastapi_modular_framework
KIND_LEGACY = "legacy"  # app/ at the root


@dataclass(frozen=True)
class ProjectLayout:
    """Where a project's application package lives."""

    root: Path
    package: str  # dotted import name, e.g. ``blog_api`` (``app`` for the legacy layout)
    package_dir: str  # POSIX path of the package relative to ``root``, e.g. ``blog_api`` or ``src/fastapi_modular_framework``
    kind: str

    @property
    def path(self) -> Path:
        return self.root / self.package_dir


def legacy_layout(root: Path) -> ProjectLayout:
    """The historical default (``app/``), used when a directory has no recognisable layout."""
    return ProjectLayout(root.resolve(), LEGACY_PACKAGE, LEGACY_PACKAGE, KIND_LEGACY)


def valid_package_name(name: object) -> bool:
    return isinstance(name, str) and name.isidentifier() and not keyword.iskeyword(name) and not name.startswith("_") and name.islower()


def _read_pyproject(root: Path) -> dict:
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}


def _inside(root: Path, candidate: Path) -> bool:
    """True when ``candidate`` is a real directory that stays inside ``root`` after resolving symlinks."""
    return candidate.is_dir() and not candidate.is_symlink() and candidate.resolve().is_relative_to(root)


def detect_layout(root: Path) -> ProjectLayout | None:
    """The layout of ``root`` (strategy above), ``None`` if it has none. Raises ``ProjectRootError`` for a broken or
    ambiguous configuration, never guesses."""
    root = root.resolve()
    data = _read_pyproject(root)

    configured = data.get("tool", {}).get(CONFIG_TABLE, {}).get("package")
    if configured is not None:
        if not valid_package_name(configured):
            raise ProjectRootError(f"[tool.{CONFIG_TABLE}] package in pyproject.toml is not a valid Python package name.")
        if not _inside(root, root / configured) or not (root / configured / "__init__.py").is_file():
            raise ProjectRootError(
                f"[tool.{CONFIG_TABLE}] package '{configured}' in pyproject.toml is not a package directory of this project."
            )
        return ProjectLayout(root, configured, configured, KIND_PROJECT)

    checkout = root / "src" / FRAMEWORK_PACKAGE
    if data.get("project", {}).get("name") == FRAMEWORK_DISTRIBUTION and _inside(root, checkout) and (checkout / "__init__.py").is_file():
        return ProjectLayout(root, FRAMEWORK_PACKAGE, f"src/{FRAMEWORK_PACKAGE}", KIND_CHECKOUT)

    if _inside(root, root / LEGACY_PACKAGE):
        return ProjectLayout(root, LEGACY_PACKAGE, LEGACY_PACKAGE, KIND_LEGACY)

    candidates = sorted(
        entry.name
        for entry in root.iterdir()
        if entry.name not in _NOT_PACKAGES
        and valid_package_name(entry.name)
        and _inside(root, entry)
        and (entry / "__init__.py").is_file()
        and (entry / "main.py").is_file()
        and (entry / "api").is_dir()
    )
    if len(candidates) == 1:
        return ProjectLayout(root, candidates[0], candidates[0], KIND_PROJECT)
    if len(candidates) > 1:
        raise ProjectRootError(
            f"Several application packages found ({', '.join(candidates)}). "
            f"Set [tool.{CONFIG_TABLE}] package = \"...\" in pyproject.toml."
        )
    return None


def find_project_layout(start: Path | None = None) -> ProjectLayout:
    """Walk up from ``start`` (default: cwd) to the first directory with ``manage.py`` and return its layout."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if not (candidate / "manage.py").is_file():
            continue
        layout = detect_layout(candidate)
        if layout is None:
            raise ProjectRootError(
                f"'{candidate.name or candidate}' has a manage.py but no application package was found "
                f"(expected [tool.{CONFIG_TABLE}] package in pyproject.toml, a package directory with main.py and api/, or app/)."
            )
        return layout
    raise ProjectRootError(
        "Project root not found. Run this command from the project root "
        "(the directory containing manage.py and the application package)."
    )


def find_project_root(start: Path | None = None) -> Path:
    """The project root for ``start`` (see ``find_project_layout``)."""
    return find_project_layout(start).root


def find_manage_root(start: Path | None = None) -> Path:
    """Walk up from ``start`` (default: cwd) to the directory holding ``manage.py`` (any project layout)."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "manage.py").is_file():
            return candidate
    raise ProjectRootError("Project root not found. Run this command from the project root (the directory containing manage.py).")


def ensure_within(path: Path, boundary: Path) -> Path:
    """Return ``path`` resolved, or raise if it is not inside ``boundary``."""
    resolved = path.resolve()
    if not resolved.is_relative_to(boundary.resolve()):
        raise UnsafePathError(f"Refusing to write outside '{boundary}': {path}")
    return resolved
