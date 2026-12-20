"""Rate limiting exceptions. Messages are fixed, safe strings: no keys, client addresses,
Redis hosts or credentials. Original errors are chained."""

from fastapi_modular_framework.framework.exceptions import AppException


class RateLimitException(AppException):
    status_code = 500
    error_code = "RATE_LIMIT_ERROR"
    default_message = "A rate limiting error occurred."


class RateLimitConfigurationError(RateLimitException):
    error_code = "RATE_LIMIT_CONFIGURATION_ERROR"
    default_message = "Rate limiting configuration is invalid."


class RateLimitDependencyError(RateLimitConfigurationError):
    """An optional package (redis) is not installed."""

    error_code = "RATE_LIMIT_DEPENDENCY_MISSING"
    default_message = "A required optional package is not installed."


class InvalidPolicyError(RateLimitConfigurationError, ValueError):
    error_code = "RATE_LIMIT_INVALID_POLICY"
    default_message = "The rate limit policy is not valid."


class UnknownPolicyError(RateLimitConfigurationError):
    error_code = "RATE_LIMIT_UNKNOWN_POLICY"
    default_message = "The rate limit policy is not registered."


class RateLimitBackendError(RateLimitException):
    """The limiter's store failed (Redis down, timeout...). Subject to RATE_LIMIT_FAIL_OPEN."""

    status_code = 503
    error_code = "RATE_LIMIT_UNAVAILABLE"
    default_message = "The rate limiter is temporarily unavailable."


class RateLimitExceededError(RateLimitException):
    """HTTP 429. Carries the standard rate limit headers."""

    status_code = 429
    error_code = "TOO_MANY_REQUESTS"
    default_message = "Too many requests. Please retry later."
