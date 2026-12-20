"""Cache exceptions.

Messages are fixed, safe strings: they never contain cache values, passwords
or connection details. The original driver error is chained (``__cause__``)
for debugging only.
"""

from fastapi_modular_framework.framework.exceptions import AppException


class CacheException(AppException):
    """Base class for every cache error."""

    status_code = 500
    error_code = "CACHE_ERROR"
    default_message = "A cache error occurred."


class InvalidCacheArgumentError(CacheException, ValueError):
    """A key, TTL or amount supplied by the caller is invalid (a programming error)."""

    error_code = "CACHE_INVALID_ARGUMENT"
    default_message = "Invalid cache argument."


class CacheConfigurationError(CacheException):
    """Cache settings are unusable (e.g. unknown driver)."""

    error_code = "CACHE_CONFIGURATION_ERROR"
    default_message = "Cache configuration is invalid."


class CacheDriverUnavailableError(CacheException):
    """An optional driver dependency (the Redis client) is not installed."""

    error_code = "CACHE_DRIVER_UNAVAILABLE"
    default_message = "The configured cache driver is not available."


class CacheConnectionError(CacheException):
    """The cache backend cannot be reached."""

    status_code = 503
    error_code = "CACHE_UNAVAILABLE"
    default_message = "The cache backend is unavailable."


class CacheOperationError(CacheException):
    """The cache backend rejected or failed an operation."""

    error_code = "CACHE_OPERATION_FAILED"
    default_message = "A cache operation failed."


class CacheSerializationError(CacheException):
    """A value could not be serialized, or a stored value could not be read back."""

    error_code = "CACHE_SERIALIZATION_ERROR"
    default_message = "A cache value could not be serialized or deserialized."
