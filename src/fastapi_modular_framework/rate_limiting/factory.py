"""Builds the RateLimitManager from settings. Nothing connects here (Redis connects on first use)."""

from collections.abc import Callable

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.exceptions import RateLimitConfigurationError
from fastapi_modular_framework.rate_limiting.key_resolver import KeyResolver
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy, RateLimitRule

#: Custom backends: ``name -> (settings) -> RateLimiter`` (e.g. a database or a different store).
LimiterFactory = Callable[[Settings], RateLimiter]


def create_limiter(settings: Settings, custom: dict[str, LimiterFactory] | None = None) -> RateLimiter:
    name = settings.RATE_LIMIT_DRIVER
    if custom and name in custom:
        return custom[name](settings)
    if name == "memory":
        from fastapi_modular_framework.rate_limiting.drivers.memory import MemoryRateLimiter

        return MemoryRateLimiter(max_keys=settings.RATE_LIMIT_MEMORY_MAX_KEYS, cleanup_interval=settings.RATE_LIMIT_CLEANUP_INTERVAL)
    if name == "redis":
        from fastapi_modular_framework.rate_limiting.drivers.redis import RedisRateLimiter  # lazy; the redis package loads on first use

        limiter = RedisRateLimiter(
            prefix=f"{settings.RATE_LIMIT_PREFIX}:rate_limit",
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            password=settings.REDIS_PASSWORD.get_secret_value() or None,
            timeout=settings.REDIS_RATE_LIMIT_TIMEOUT,
        )
        limiter.ensure_dependency()  # clear error at startup if `redis` is not installed (no connection)
        return limiter
    raise RateLimitConfigurationError(f"Unsupported RATE_LIMIT_DRIVER '{name}'.")


def create_manager(
    settings: Settings,
    *,
    policies: tuple[RateLimitPolicy, ...] = (),
    rules: tuple[RateLimitRule, ...] = (),
    drivers: dict[str, LimiterFactory] | None = None,
    limiter: RateLimiter | None = None,
) -> RateLimitManager:
    manager = RateLimitManager(
        limiter or create_limiter(settings, drivers),
        KeyResolver(
            trusted_proxies=settings.rate_limit_trusted_proxies,
            jwt_secret=settings.JWT_SECRET_KEY.get_secret_value(),
            jwt_algorithm=settings.JWT_ALGORITHM,
            hash_identifiers=settings.RATE_LIMIT_HASH_IDENTIFIERS,
        ),
        prefix=settings.RATE_LIMIT_PREFIX,
        fail_open=settings.RATE_LIMIT_FAIL_OPEN,
        excluded_paths=settings.rate_limit_excluded_paths,
    )
    try:
        manager.add_policy(RateLimitPolicy(name="api", limit=settings.RATE_LIMIT_DEFAULT_LIMIT, period=settings.RATE_LIMIT_DEFAULT_PERIOD))
        for policy in policies:
            manager.add_policy(policy, replace=policy.name == "api")  # a project may redefine the global policy
        for rule in rules:
            manager.add_rule(rule)
    except Exception:
        manager.close()
        raise
    return manager


