"""API rate limiting (optional; off unless ``RATE_LIMIT_ENABLED=true``). Imports are lazy, so importing
``fastapi_modular_framework.rate_limiting`` never loads redis, the middleware or a driver::

    from fastapi_modular_framework.rate_limiting import RateLimitPolicy, rate_limit
"""

from typing import Any

__all__ = ["RateLimitManager", "RateLimitPolicy", "RateLimitResult", "RateLimitRule", "rate_limit"]

_EXPORTS = {
    "RateLimitManager": "fastapi_modular_framework.rate_limiting.manager",
    "RateLimitPolicy": "fastapi_modular_framework.rate_limiting.policies",
    "RateLimitRule": "fastapi_modular_framework.rate_limiting.policies",
    "RateLimitResult": "fastapi_modular_framework.rate_limiting.results",
    "rate_limit": "fastapi_modular_framework.rate_limiting.dependencies",
}


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'fastapi_modular_framework.rate_limiting' has no attribute {name!r}")
    import importlib

    return getattr(importlib.import_module(module), name)
