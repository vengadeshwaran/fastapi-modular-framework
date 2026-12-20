"""{{ class_name }}: a pure-ASGI middleware.

Not registered automatically. To enable it add a ``MiddlewareSpec`` to
``build_middleware_stack`` in the framework's ``core/middleware.py``::

    from {{ app_package }}.middleware.{{ snake }} import {{ class_name }}

    MiddlewareSpec("{{ snake }}", {{ class_name }}, {})
"""

import logging

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("{{ app_package }}.middleware.{{ snake }}")


class {{ class_name }}:
    """Example middleware: logs method, path and status of each HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # --- request handling: inspect ``scope`` before the app runs.
        # Never log query strings, headers or bodies (they may hold secrets).
        method: str = scope["method"]
        path: str = scope["path"]
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                # --- response handling: inspect/modify the outgoing response.
                status_code = message["status"]
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-{{ name }}", "handled")
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            logger.info("%s %s -> %s", method, path, status_code)
