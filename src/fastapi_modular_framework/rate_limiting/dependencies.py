"""Route-level rate limiting as a FastAPI dependency.

    @router.post("/login", dependencies=[Depends(rate_limit("login"))])
    def login(...): ...

A dependency (rather than a decorator) is the idiomatic FastAPI hook: it receives the ``Request``,
works for sync and async endpoints, shows up in the router configuration, and 429s flow through the
application's normal exception handlers, so the error envelope is the same everywhere.

Combining with the global middleware
------------------------------------
* The same policy is never charged twice in one request: if the middleware already consumed
  ``login`` (via a rule), the dependency for ``login`` does nothing.
* Different policies *stack*: the global ``api`` policy and a route's ``upload`` policy must both pass.
* Response headers describe the most restrictive result of the request.
* The dependency applies to its route even if the middleware excludes the path or is not installed.
"""

from collections.abc import Callable

from fastapi import Request, Response

from fastapi_modular_framework.core.emails import normalize_email
from fastapi_modular_framework.rate_limiting.key_resolver import Identity
from fastapi_modular_framework.rate_limiting.manager import RateLimitManager
from fastapi_modular_framework.rate_limiting.middleware import CONSUMED_KEY, RESULTS_KEY, record
from fastapi_modular_framework.rate_limiting.results import most_restrictive


def rate_limit(policy: str, *, cost: int | None = None) -> Callable[[Request, Response], None]:
    async def dependency(request: Request, response: Response) -> None:
        manager: RateLimitManager = request.app.state.container.resolve(RateLimitManager)
        scope = request.scope
        if policy in scope.setdefault("state", {}).get(CONSUMED_KEY, set()):
            return  # already counted by the middleware in this request
        route = getattr(scope.get("route"), "path", None)
        result = await manager.consume(policy, scope, request=request, route=route, cost=cost)
        record(scope, result)  # denied results too: the 429 headers must describe the policy that denied
        if not result.allowed:
            raise manager.deny(result)
        best = most_restrictive(scope["state"][RESULTS_KEY])
        if best is not None:
            for name, value in best.headers().items():
                response.headers[name] = value

    dependency.__name__ = f"rate_limit_{policy}"
    return dependency


def account_key(manager: RateLimitManager, policy: str, identifier: str) -> str:
    """The bucket key for one *account* (a normalised e-mail address) under ``policy``.

    The address is lower-cased and stripped, then keyed-hashed: the key never contains the raw address, and the
    bucket does not depend on the client's IP address at all, so spreading attempts over many addresses does not help.
    """
    identity = Identity("account", manager.resolver.digest(normalize_email(identifier)))
    return manager.key_for(manager.policy(policy), identity)


async def rate_limit_account(request: Request, response: Response, identifier: str, policy: str = "login") -> None:
    """Charge ``policy`` against the account ``identifier`` (in addition to whatever the IP-based rules charged).

    Does nothing when rate limiting is not enabled for this application. Denials raise the normal 429.
    """
    container = request.app.state.container
    if not request.app.state.settings.RATE_LIMIT_ENABLED or not container.has(RateLimitManager):
        return
    manager: RateLimitManager = container.resolve(RateLimitManager)
    result = await manager.consume_key(account_key(manager, policy, identifier), manager.policy(policy))
    record(request.scope, result)
    if not result.allowed:
        raise manager.deny(result)
    best = most_restrictive(request.scope["state"][RESULTS_KEY])
    if best is not None:
        for name, value in best.headers().items():
            response.headers[name] = value
