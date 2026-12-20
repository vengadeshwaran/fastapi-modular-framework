"""Build a :class:`CacheManager` from application settings."""

from pydantic import SecretStr

from fastapi_modular_framework.cache.contracts import CacheDriver
from fastapi_modular_framework.cache.drivers.memory_driver import MemoryDriver
from fastapi_modular_framework.cache.drivers.redis_driver import RedisDriver
from fastapi_modular_framework.cache.exceptions import CacheConfigurationError
from fastapi_modular_framework.cache.manager import CacheManager
from fastapi_modular_framework.core.config import Settings

SUPPORTED_DRIVERS = ("memory", "redis")


def create_driver(settings: Settings) -> CacheDriver:
    """Create the configured driver. Creating a Redis driver does not connect."""
    name = settings.CACHE_DRIVER
    if name == "memory":
        return MemoryDriver(max_items=settings.CACHE_MEMORY_MAX_ITEMS)
    if name == "redis":
        password: SecretStr = settings.REDIS_PASSWORD
        return RedisDriver(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=settings.REDIS_DB,
            password=password.get_secret_value() or None,
            socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        )
    raise CacheConfigurationError(
        f"Unsupported CACHE_DRIVER. Supported drivers: {', '.join(SUPPORTED_DRIVERS)}."
    )


def create_cache_manager(settings: Settings) -> CacheManager:
    """Create a manager with its own, unshared driver instance."""
    return CacheManager(
        create_driver(settings),
        prefix=settings.CACHE_PREFIX,
        default_ttl=settings.CACHE_DEFAULT_TTL,
    )
