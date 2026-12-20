"""Cache layer: driver contract, drivers, manager and exceptions.

Importing this package never imports the optional Redis client.
"""

from fastapi_modular_framework.cache.contracts import CacheDriver
from fastapi_modular_framework.cache.exceptions import (
    CacheConfigurationError,
    CacheConnectionError,
    CacheDriverUnavailableError,
    CacheException,
    CacheOperationError,
    CacheSerializationError,
    InvalidCacheArgumentError,
)
from fastapi_modular_framework.cache.manager import DEFAULT_TTL, CacheManager

__all__ = [
    "DEFAULT_TTL",
    "CacheConfigurationError",
    "CacheConnectionError",
    "CacheDriver",
    "CacheDriverUnavailableError",
    "CacheException",
    "CacheManager",
    "CacheOperationError",
    "CacheSerializationError",
    "InvalidCacheArgumentError",
]
