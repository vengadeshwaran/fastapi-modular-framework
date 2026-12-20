"""Pure-ASGI middleware (no BaseHTTPMiddleware, so contextvars propagate).

``RequestIDMiddleware``      assigns/propagates ``X-Request-ID``.
``RequestLoggingMiddleware`` logs method, path, status and duration, and adds
                             ``X-Process-Time`` (this is the timing middleware).
                             Query strings, headers and bodies are never logged.
``SecurityHeadersMiddleware`` adds conservative response security headers.
"""

import logging
import re
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fastapi_modular_framework.framework.exception_handlers import REQUEST_ID_SCOPE_KEY
from fastapi_modular_framework.framework.logging import request_id_ctx

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

logger = logging.getLogger("app.request")


class RequestIDMiddleware:
    """Accept a well-formed inbound request ID or generate a new one."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        inbound = dict(scope["headers"]).get(REQUEST_ID_HEADER.lower().encode(), b"")
        candidate = inbound.decode("latin-1")
        request_id = candidate if _SAFE_REQUEST_ID.match(candidate) else uuid4().hex
        scope.setdefault("state", {})[REQUEST_ID_SCOPE_KEY] = request_id
        token = request_id_ctx.set(request_id)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if REQUEST_ID_HEADER not in headers:
                    headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            request_id_ctx.reset(token)


class RequestLoggingMiddleware:
    """Log one line per request and expose the processing time."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                elapsed = (time.perf_counter() - start) * 1000
                MutableHeaders(scope=message)["X-Process-Time"] = f"{elapsed:.2f}ms"
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "%s %s -> %s (%.2fms)",
                scope["method"],
                scope["path"],
                status_code,
                duration_ms,
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )


class SecurityHeadersMiddleware:
    """Add baseline security headers to every HTTP response.

    No Content-Security-Policy is set: Swagger UI loads assets from a CDN and
    a naive policy would break ``/docs``. HSTS is opt-in (production/HTTPS).
    """

    def __init__(self, app: ASGIApp, *, enable_hsts: bool = False) -> None:
        self.app = app
        self._headers = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }
        if enable_hsts:
            self._headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains"
            )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)
