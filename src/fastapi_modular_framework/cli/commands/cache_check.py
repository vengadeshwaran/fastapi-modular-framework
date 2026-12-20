"""cache:check - report the configured cache driver and whether it works."""

from pydantic import ValidationError
import typer

from fastapi_modular_framework.cache.exceptions import CacheException
from fastapi_modular_framework.cache.factory import create_cache_manager
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.core.config import Settings, get_settings


def _config_fields(exc: ValidationError) -> str:
    """Name invalid settings without echoing their values."""
    fields = sorted({str(err["loc"][0]) if err["loc"] else "settings" for err in exc.errors()})
    return ", ".join(fields)


def _load_settings() -> Settings:
    try:
        return get_settings()
    except ValidationError as exc:
        console.info("Cache Check")
        console.error(f"Invalid configuration for: {_config_fields(exc)}.")
        raise typer.Exit(EXIT_FAILURE) from exc


def cache_check() -> None:
    """Check the configured cache backend (read-only; stores nothing).

    Never prints passwords or other secrets.
    """
    settings = _load_settings()
    console.info("Cache Check")
    console.info()
    console.info(f"Driver: {settings.CACHE_DRIVER}")
    console.info(f"Prefix: {settings.CACHE_PREFIX}")
    console.info(f"Default TTL: {settings.CACHE_DEFAULT_TTL}s")
    if settings.CACHE_DRIVER == "redis":
        console.info(f"Redis: {settings.REDIS_HOST}:{settings.REDIS_PORT} (db {settings.REDIS_DB})")

    manager = None
    try:
        manager = create_cache_manager(settings)
        manager.check()
    except CacheException as exc:
        console.info("Connection: Failed")
        console.error(exc.message)  # fixed, secret-free text
        raise typer.Exit(EXIT_FAILURE) from exc
    finally:
        if manager is not None:
            manager.close()
    console.info("Connection: OK")
    console.info()
    console.info("Overall Status: HEALTHY")


SPEC = CommandSpec(
    name="cache:check",
    callback=cache_check,
    help="Check the configured cache driver and connection.",
)
