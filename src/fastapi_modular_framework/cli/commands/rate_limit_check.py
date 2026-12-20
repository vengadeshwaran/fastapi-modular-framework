"""rate-limit:check (read-only; credentials are never printed)."""

import typer
from pydantic import ValidationError

from fastapi_modular_framework.cli.commands.runner import exit_on_error
from fastapi_modular_framework.cli.commands.spec import CommandSpec
from fastapi_modular_framework.cli.services.rate_limit import open_runtime
from fastapi_modular_framework.cli.utils import console
from fastapi_modular_framework.cli.utils.errors import EXIT_FAILURE
from fastapi_modular_framework.core.config import get_settings


def rate_limit_check() -> None:
    """Check whether rate limiting is enabled, its configuration and that the driver works."""
    console.info("Rate Limit Check")
    console.info()
    try:
        settings = get_settings()
    except ValidationError as exc:
        # field names and messages only: never the offending values (they may be secrets)
        console.error("Invalid configuration:")
        for error in exc.errors():
            console.error(f"  {'.'.join(str(p) for p in error['loc']) or 'settings'}: {error['msg']}")
        raise typer.Exit(EXIT_FAILURE) from None
    console.info(f"Enabled: {'yes' if settings.RATE_LIMIT_ENABLED else 'no'}")
    console.info(f"Driver: {settings.RATE_LIMIT_DRIVER}")
    console.info(
        f"Global policy: {settings.RATE_LIMIT_DEFAULT_LIMIT} requests per {settings.RATE_LIMIT_DEFAULT_PERIOD}s (token bucket)"
    )
    console.info(f"On backend failure: {'fail-open (allow)' if settings.RATE_LIMIT_FAIL_OPEN else 'fail-closed (503)'}")
    console.info(f"Trusted proxies: {len(settings.rate_limit_trusted_proxies)} configured")
    console.info(f"Excluded paths: {', '.join(settings.rate_limit_excluded_paths)}")
    if settings.RATE_LIMIT_DRIVER == "redis":
        console.info(
            f"Redis: {settings.REDIS_HOST}:{settings.REDIS_PORT} (db {settings.REDIS_DB}) "
            f"password={'configured' if settings.REDIS_PASSWORD.get_secret_value() else 'none'} "
            f"timeout={settings.REDIS_RATE_LIMIT_TIMEOUT}s"
        )
    else:
        console.warning("memory driver: limits are per process; use RATE_LIMIT_DRIVER=redis with several workers or servers.")
    if not settings.RATE_LIMIT_ENABLED:
        console.info()
        console.info("Rate limiting is disabled; nothing else to check.")
        return
    problems = 0
    with exit_on_error(), open_runtime(settings) as rt:
        console.info(f"Policies: {', '.join(rt.manager.policies())}; rules: {len(rt.manager.rules)}")
        try:
            rt.manager.check()
            console.info(f"Driver {settings.RATE_LIMIT_DRIVER}: OK")
        except Exception as exc:  # noqa: BLE001 - report, never crash a check
            problems += 1
            console.error(f"Driver {settings.RATE_LIMIT_DRIVER}: Failed ({getattr(exc, 'message', type(exc).__name__)})")
    console.info()
    if problems:
        console.error(f"{problems} problem(s) found.")
        raise typer.Exit(EXIT_FAILURE)
    console.success("All checks passed.")


SPEC = CommandSpec(name="rate-limit:check", callback=rate_limit_check, help="Check rate limiting configuration and driver.")
