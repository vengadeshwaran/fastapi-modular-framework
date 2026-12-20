"""Global / rule-based rate limiting as a pure-ASGI middleware.

Where it sits: innermost of the framework stack (after request id, logging, security headers and
CORS, right before routing). So a 429 carries ``X-Request-ID``, security headers and CORS headers,
and the access log records it. CORS preflight (``OPTIONS``) requests are never counted.

What it applies, per request (all must pass; the request is rejected by the first that denies):

1. every matching :class:`RateLimitRule` (route-specific policies such as ``login`` on the login path);
2. the global policy (``api``, built from ``RATE_LIMIT_DEFAULT_LIMIT`` / ``..._PERIOD``).

Rules are tried first so a client already blocked on a strict route does not also spend global tokens.
Excluded paths (health, docs, extras from ``RATE_LIMIT_EXCLUDED_PATHS``) are skipped entirely. The path is
normalised first (``//``, ``.`` and ``..`` segments collapsed; query strings are not part of the path),
so ``/docs/../api/x`` is limited as ``/api/x`` and cannot ride on an exclusion.

The manager is looked up per request from the application's own container, so applications never
share limiter state and tests can swap the manager.
"""

import logging

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from fastapi_modular_framework.framework.exception_handlers import error_response
from fastapi_modular_framework.rate_limiting.exceptions import RateLimitBackendError
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.results import RateLimitResult, most_restrictive

logger = logging.getLogger(__name__)
RESULTS_KEY = "rate_limit_results"
CONSUMED_KEY = "rate_limit_consumed"


def normalize_request_path(path: str) -> str:
    segments: list[str] = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    return "/" + "/".join(segments)


def record(scope: Scope, result: RateLimitResult) -> None:
    """Remember a decision on the request so headers (and route-level dependencies) can see it."""
    state = scope.setdefault("state", {})
    state.setdefault(RESULTS_KEY, []).append(result)
    state.setdefault(CONSUMED_KEY, set()).add(result.policy)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        container = getattr(scope.get("app"), "state", None) and scope["app"].state.container
        manager: RateLimitManager | None = container.resolve(RateLimitManager) if container is not None and container.has(RateLimitManager) else None
        path = normalize_request_path(scope["path"])
        if manager is None or manager.is_excluded(path):
            await self.app(scope, receive, send)
            return

        applicable = [(rule.policy, rule.path) for rule in manager.rules if rule.matches(scope["method"], path)]
        applicable.append((manager.default_policy, "/"))
        seen: set[str] = set()
        request = Request(scope)
        try:
            for name, route in applicable:
                if name in seen:
                    continue
                seen.add(name)
                policy = manager.policy(name)
                result = await manager.consume(policy, scope, request=request, route=route)
                if not result.allowed:
                    logger.info("Rate limit exceeded (policy %s)", policy.name)
                    response = error_response(
                        request, status_code=429, message="Too many requests. Please retry later.",
                        error_code="TOO_MANY_REQUESTS", headers=result.headers(),
                    )
                    await response(scope, receive, send)
                    return
                record(scope, result)
        except RateLimitBackendError as exc:  # fail-closed
            response = error_response(
                request, status_code=503, message=exc.message, error_code=exc.error_code, headers=exc.headers,
            )
            await response(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                best = most_restrictive(scope.get("state", {}).get(RESULTS_KEY, []))
                if best is not None:
                    headers = MutableHeaders(scope=message)
                    for name, value in best.headers().items():
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)
