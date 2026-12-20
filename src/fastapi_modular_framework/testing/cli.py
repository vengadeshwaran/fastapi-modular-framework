"""CLI testing on top of the framework's own Typer application (no subprocess, no second CLI).

    result = run_cli("rate-limit:check")
    assert result.exit_code == 0
    run_cli("some:command", input="y\n")          # answers a confirmation prompt

Safety (checked *before* the command runs; a failure raises ``UnsafeTestEnvironmentError`` and nothing executes)
-----------------------------------------------------------------------------------------------------------
The effective settings - environment overlay + the ``.env``/``.env.testing`` of the working directory - are loaded
exactly as the command will load them and validated with :func:`assert_safe_settings`: ``ENVIRONMENT`` must be
``testing`` (staging/development/production and anything else are refused), the database must be SQLite, and no
Redis (cache/queue/rate limit/scheduler lock), SMTP/SMS/push or S3/cloud-credential configuration may be active, whether it
comes from ``env=``, the process environment or a ``.env`` file in ``cwd``. Safe configurations (for example memory-based
rate limiting in a ``.env``) keep working. Cloud credential variables (``AWS_*``, ...) are removed from the process
environment for the duration of the call.

The comparison against the application's *own* database and JWT secret uses the configuration captured **before** anything is
replaced, never the test settings themselves.

Isolation: by default the command runs in an empty temporary directory so no project ``.env`` is read. The
environment, working directory, ``get_settings`` cache and the module-level ``fastapi_modular_framework.core.config.settings`` are restored
afterwards, also when validation or the command fails. ``os.environ`` and the working directory are process-wide: do not
call ``run_cli`` from several threads at once (pytest-xdist uses processes, which is fine).
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

from pydantic import ValidationError
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.core import config as app_config
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.testing.exceptions import UnsafeTestEnvironmentError
from fastapi_modular_framework.testing.settings import CLOUD_CREDENTIAL_ENV, IN_MEMORY_URL, TEST_JWT_SECRET, assert_safe_settings


@dataclass(frozen=True)
class CLIResult:
    exit_code: int
    stdout: str
    stderr: str
    exception: BaseException | None = None

    @property
    def output(self) -> str:
        return self.stdout + self.stderr

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


def _effective_settings() -> Settings:
    """Settings as the command will see them; invalid values are reported by field name only (never the value)."""
    try:
        return app_config.get_settings()
    except ValidationError as exc:
        fields = ", ".join(sorted({".".join(str(p) for p in e["loc"]) or "settings" for e in exc.errors()}))
        raise UnsafeTestEnvironmentError(f"The CLI configuration is invalid (fields: {fields}); refusing to run.") from None


@contextmanager
def _environment(overlay: Mapping[str, str], cwd: Path, original: Settings) -> Iterator[None]:
    touched = set(overlay) | set(CLOUD_CREDENTIAL_ENV)
    saved_env = {key: os.environ.get(key) for key in touched}
    saved_cwd = Path.cwd()
    saved_settings = app_config.settings
    try:
        for key in CLOUD_CREDENTIAL_ENV:
            os.environ.pop(key, None)
        os.environ.update(overlay)
        os.chdir(cwd)
        app_config.get_settings.cache_clear()
        effective = _effective_settings()
        assert_safe_settings(effective, reference=original)  # before any command code runs
        # ``alembic/env.py`` (and some commands) read the module-level ``settings``: point it at the effective
        # configuration too, otherwise a migration command would target whatever database the process was configured with.
        app_config.settings = effective
        yield
    finally:
        app_config.settings = saved_settings
        os.chdir(saved_cwd)
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        app_config.get_settings.cache_clear()


def run_cli(
    *args: str,
    input: str | None = None,  # noqa: A002 - mirrors CliRunner
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    database_url: str = IN_MEMORY_URL,
) -> CLIResult:
    """Invoke a framework command and capture exit code, stdout and stderr (see the module docstring for the safety rules)."""
    overlay = {"ENVIRONMENT": "testing", "DATABASE_URL": database_url, "JWT_SECRET_KEY": TEST_JWT_SECRET, **(env or {})}
    exposed = [name for name in overlay if name in CLOUD_CREDENTIAL_ENV]
    if exposed:
        raise UnsafeTestEnvironmentError(f"run_cli() refuses cloud credential variables: {', '.join(exposed)}.")
    if overlay["ENVIRONMENT"].strip().lower() != "testing":
        raise UnsafeTestEnvironmentError("run_cli() requires ENVIRONMENT=testing.")
    if not overlay["DATABASE_URL"].startswith("sqlite"):
        raise UnsafeTestEnvironmentError("run_cli() only accepts SQLite database URLs.")
    original = app_config.settings  # the application's own configuration, captured before anything is replaced
    runner = CliRunner()
    with tempfile.TemporaryDirectory(prefix="cli-test-") as scratch:
        with _environment(overlay, cwd or Path(scratch), original):
            result = runner.invoke(create_cli(), list(args), input=input)
    return CLIResult(result.exit_code, result.stdout, result.stderr, result.exception)
