"""Project-name rules for ``create:project`` (built on the shared naming utilities)."""

from dataclasses import dataclass
import re
import sys

from fastapi_modular_framework.cli.utils.errors import InvalidNameError
from fastapi_modular_framework.cli.utils.naming import (
    _ACRONYM_BOUNDARY,
    _CAMEL_BOUNDARY,
    parse_component_name,
    to_snake_case,
)

#: Names that would shadow the framework, the generated layout, tooling or the OS.
RESERVED_PROJECT_NAMES = frozenset(
    {
        # generated layout / framework
        "app", "config", "fastapi_modular_framework", "tests", "test", "manage", "framework", "alembic", "docs", "storage",
        # tooling and common third-party top-level packages
        "fastapi", "starlette", "pydantic", "pydantic_settings", "uvicorn", "typer", "rich", "sqlalchemy",
        "pytest", "httpx", "httpx2", "jwt", "argon2", "redis", "boto3", "dotenv", "email_validator",
        "pip", "setuptools", "wheel", "venv", "env", "site", "node_modules",
        # operating system directories / devices
        "bin", "boot", "dev", "etc", "home", "lib", "opt", "proc", "root", "run", "sbin", "srv", "tmp", "usr", "var",
        "con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10)),
    }
)


@dataclass(frozen=True)
class ProjectNames:
    """Every form of a project name."""

    pascal: str  # BlogAPI
    slug: str  # blog-api            (directory)
    package: str  # blog_api         (Python package)
    title: str  # Blog API           (display name)


def _title(pascal: str) -> str:
    spaced = _CAMEL_BOUNDARY.sub(r"\1 \2", _ACRONYM_BOUNDARY.sub(r"\1 \2", pascal))
    return spaced


def parse_project_name(raw: str) -> ProjectNames:
    """Validate ``raw`` (BlogAPI, blog-api, blog_api, blogApi ...) and derive its forms.

    Rejects empty names, separators/dots/``..``/absolute paths, invalid characters, Python keywords,
    digit-first names and reserved names (stdlib modules, the generated layout, OS names).
    """
    names = parse_component_name(raw)  # also rejects '/', '\\', '.', '..', ':', NUL, keywords, too long
    package = to_snake_case(names.pascal)
    if package in RESERVED_PROJECT_NAMES or package in sys.stdlib_module_names or package.startswith("_"):
        raise InvalidNameError(
            f"'{raw}' is a reserved name ('{package}' would shadow a standard-library module, the generated "
            f"layout or a system name). Choose another project name."
        )
    if not package.isidentifier() or not re.fullmatch(r"[a-z][a-z0-9_]*", package):
        raise InvalidNameError(f"'{raw}' cannot be turned into a valid Python package name.")
    return ProjectNames(
        pascal=names.pascal,
        slug=package.replace("_", "-"),
        package=package,
        title=_title(names.pascal),
    )
