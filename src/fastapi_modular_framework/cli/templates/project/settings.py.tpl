"""Project settings for {{ title }}.

``ProjectSettings`` extends the framework's ``Settings`` (environment handling, validation, logging, CORS,
secrets, per-module configuration) and only overrides this project's defaults. Real environment variables
win over ``.env.<ENVIRONMENT>``, which wins over ``.env``.
"""

from functools import lru_cache
import os
from pathlib import Path
import re
from typing import Annotated

PROJECT_ROOT = Path(__file__).resolve().parents[1]


_ENVIRONMENT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def _dotenv_environment(env_file: Path) -> str | None:
    """``ENVIRONMENT`` as written in ``env_file`` (last assignment wins), or None.

    A plain text read: nothing is executed or expanded, and unreadable or malformed content is ignored.
    """
    try:
        text = env_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    value: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, raw = stripped.partition("=")
        if key.removeprefix("export ").strip() != "ENVIRONMENT":
            continue
        raw = raw.strip()
        if raw[:1] in ("'", '"') and raw.find(raw[0], 1) > 0:
            raw = raw[1 : raw.find(raw[0], 1)]
        else:
            raw = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].strip()
        value = raw  # the last assignment wins, even an empty one (which falls back to the default)
    return value


def resolve_environment(root: Path = PROJECT_ROOT) -> str | None:
    """The environment name: the process environment first, else ``ENVIRONMENT`` in the project's ``.env``,
    else ``development``. Returns None for a malformed name (it is then never used to build a file name)."""
    raw = os.environ.get("ENVIRONMENT") or _dotenv_environment(root / ".env") or "development"
    name = raw.strip().lower()
    return name if _ENVIRONMENT_NAME.fullmatch(name) else None


def resolve_env_files(root: Path = PROJECT_ROOT) -> tuple[Path, ...]:
    """``.env`` then ``.env.<ENVIRONMENT>`` (later files override earlier ones), inside the project directory.

    Real environment variables always win over both files (pydantic-settings precedence). Missing files are
    skipped. A malformed ENVIRONMENT yields only ``.env``; the settings validation then rejects the value.
    """
    environment = resolve_environment(root)
    base = root / ".env"
    return (base,) if environment is None else (base, root / f".env.{environment}")


def _export_environment() -> None:
    """Publish the resolved environment name (``ENVIRONMENT`` from ``.env``) to the process environment when it
    is not set there, so the framework - which only looks at the process environment when it picks
    ``.env.<ENVIRONMENT>`` - selects the same file. A real ``ENVIRONMENT`` variable is never overwritten."""
    if os.environ.get("ENVIRONMENT"):
        return
    declared = _dotenv_environment(PROJECT_ROOT / ".env")
    if declared and _ENVIRONMENT_NAME.fullmatch(declared.strip().lower()):
        os.environ["ENVIRONMENT"] = declared.strip().lower()


_export_environment()

from fastapi_modular_framework.core.config import Settings  # noqa: E402 - framework settings (after the environment step above)
from pydantic_settings import NoDecode  # noqa: E402


class ProjectSettings(Settings):
    """This project's defaults. Every value can be overridden through the environment."""

    APP_NAME: str = "{{ title }}"
    APP_VERSION: str = "0.1.0"
    API_PREFIX: str = "/api/v1"
    # The modules selected at project creation (modules: {{ modules_text }}). Core is implicit; a module's
    # required dependencies are listed too. Override with FRAMEWORK_MODULES in the environment or .env.
    FRAMEWORK_MODULES: Annotated[list[str] | None, NoDecode] = {{ modules_literal }}{{ extra_settings }}


def _require_text_files(files: tuple[Path, ...]) -> None:
    """Fail with a clear message (never printing file content, which may hold secrets) on undecodable files."""
    for file in files:
        try:
            file.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            raise ValueError(f"Environment file '{file.name}' is not readable UTF-8 text.") from None


@lru_cache
def get_project_settings() -> ProjectSettings:
    """The validated, cached settings of this project."""
    files = resolve_env_files()
    _require_text_files(files)
    return ProjectSettings(_env_file=files)
