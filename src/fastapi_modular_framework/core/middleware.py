"""Centralized middleware registration.

Execution order for an incoming request (outermost first):

1. ``RequestIDMiddleware``       - assigns the request ID used by logs/errors
2. ``RequestLoggingMiddleware``  - access log + ``X-Process-Time`` timing
3. ``SecurityHeadersMiddleware`` - nosniff, frame deny, referrer policy, HSTS (prod)
4. ``CORSMiddleware``            - only when ``CORS_ORIGINS`` is configured
5. ``RateLimitMiddleware``      - only when ``RATE_LIMIT_ENABLED=true`` (innermost)
6. routing / exception handlers / endpoint

Unhandled (500) errors are answered by Starlette's outermost
``ServerErrorMiddleware``, so those responses carry ``X-Request-ID`` (added by
the exception handler) but not the headers from steps 2-4.
"""

from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.middleware import (
    RequestIDMiddleware,
    RequestLoggingMiddleware,
    SecurityHeadersMiddleware,
)


@dataclass(frozen=True)
class MiddlewareSpec:
    """A named middleware and its constructor options."""

    name: str
    cls: type
    options: dict[str, Any]


def build_middleware_stack(settings: Settings) -> list[MiddlewareSpec]:
    """Return the middleware stack ordered outermost -> innermost."""
    stack = [
        MiddlewareSpec("request_id", RequestIDMiddleware, {}),
        MiddlewareSpec("request_logging", RequestLoggingMiddleware, {}),
        MiddlewareSpec(
            "security_headers",
            SecurityHeadersMiddleware,
            {"enable_hsts": settings.is_production},
        ),
    ]
    if settings.cors_origins:
        stack.append(
            MiddlewareSpec(
                "cors",
                CORSMiddleware,
                {
                    "allow_origins": settings.cors_origins,
                    "allow_credentials": settings.CORS_ALLOW_CREDENTIALS,
                    "allow_methods": ["*"],
                    "allow_headers": ["*"],
                    "expose_headers": ["X-Request-ID", "X-Process-Time"],
                },
            )
        )
    if settings.RATE_LIMIT_ENABLED:
        from fastapi_modular_framework.rate_limiting.middleware import RateLimitMiddleware  # lazy: nothing is imported when disabled

        # innermost: 429s still get request id, security and CORS headers; OPTIONS preflights are not counted
        stack.append(MiddlewareSpec("rate_limit", RateLimitMiddleware, {}))
    return stack


def register_middleware(app: FastAPI, settings: Settings) -> list[str]:
    """Register the stack on ``app`` once; return names, outermost first."""
    registered: set[str] = getattr(app.state, "registered_middleware", set())
    app.state.registered_middleware = registered
    stack = build_middleware_stack(settings)
    duplicates = [spec.name for spec in stack if spec.name in registered]
    if duplicates:
        raise RuntimeError(f"Middleware already registered: {', '.join(duplicates)}")

    # Starlette wraps in call order, so the last one added is outermost.
    for spec in reversed(stack):
        app.add_middleware(spec.cls, **spec.options)
        registered.add(spec.name)
    return [spec.name for spec in stack]
