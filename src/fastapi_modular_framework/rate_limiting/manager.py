"""The RateLimitManager: policies + key building + fail-open/closed handling over one driver."""

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from fastapi_modular_framework.rate_limiting.contracts.rate_limiter import RateLimiter
from fastapi_modular_framework.rate_limiting.exceptions import (
    RateLimitBackendError,
    RateLimitConfigurationError,
    RateLimitExceededError,
    UnknownPolicyError,
)
from fastapi_modular_framework.rate_limiting.key_resolver import Identity, KeyResolver
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy, RateLimitRule
from fastapi_modular_framework.rate_limiting.results import RateLimitResult

logger = logging.getLogger(__name__)
_LOG_EVERY_SECONDS = 30.0


class RateLimitManager:
    def __init__(
        self,
        limiter: RateLimiter,
        resolver: KeyResolver,
        *,
        prefix: str,
        fail_open: bool = True,
        excluded_paths: list[str] | None = None,
        default_policy: str = "api",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limiter = limiter
        self.resolver = resolver
        self.prefix = prefix
        self.fail_open = fail_open
        self.excluded_paths = tuple(excluded_paths or ())
        self.default_policy = default_policy
        self.rules: list[RateLimitRule] = []
        self._policies: dict[str, RateLimitPolicy] = {}
        self._clock = clock
        self._last_logged = float("-inf")
        self.backend_failures = 0

    # -- policies & rules -----------------------------------------------------------------------
    def add_policy(self, policy: RateLimitPolicy, *, replace: bool = False) -> None:
        if policy.name in self._policies and not replace:
            raise RateLimitConfigurationError(f"Policy '{policy.name}' is already registered.")
        self._policies[policy.name] = policy

    def policy(self, name: str) -> RateLimitPolicy:
        try:
            return self._policies[name]
        except KeyError:
            raise UnknownPolicyError(f"The rate limit policy '{name}' is not registered (known: {', '.join(sorted(self._policies)) or 'none'}).") from None

    def policies(self) -> tuple[str, ...]:
        return tuple(sorted(self._policies))

    def add_rule(self, rule: RateLimitRule) -> None:
        self.policy(rule.policy)  # fail at startup, not on the first request
        self.rules.append(rule)

    def is_excluded(self, path: str) -> bool:
        return any(path == p or (p != "/" and path.startswith(p + "/")) for p in self.excluded_paths)

    # -- keys -----------------------------------------------------------------------------------
    def key_for(self, policy: RateLimitPolicy, identity: Identity, route: str | None = None) -> str:
        key = f"{self.prefix}:rate_limit:{policy.name}:{identity.key_part}"
        if policy.per_route and route:
            key += f":route:{self.resolver.route_part(route)}"
        return key

    # -- decisions ------------------------------------------------------------------------------
    async def consume(self, policy: RateLimitPolicy | str, scope: dict[str, Any], *, request: Any = None, route: str | None = None, cost: int | None = None) -> RateLimitResult:
        """Consume for the request's identity. Backend failures follow ``fail_open``."""
        policy = self.policy(policy) if isinstance(policy, str) else policy
        key = self.key_for(policy, self.resolver.resolve(scope, policy, request), route)
        return await self.consume_key(key, policy, cost)

    async def consume_key(self, key: str, policy: RateLimitPolicy, cost: int | None = None) -> RateLimitResult:
        try:
            if self.limiter.blocking:
                return await asyncio.to_thread(self.limiter.consume, key, policy, cost)
            return self.limiter.consume(key, policy, cost)
        except RateLimitBackendError as exc:
            return self._backend_failed(policy, exc)

    def _backend_failed(self, policy: RateLimitPolicy, exc: RateLimitBackendError) -> RateLimitResult:
        self.backend_failures += 1
        now = self._clock()
        if now - self._last_logged >= _LOG_EVERY_SECONDS:  # one line per 30 s, not one per request
            self._last_logged = now
            logger.error(
                "Rate limiter backend failed (%s); %s (policy %s)",
                exc.message, "allowing requests (fail-open)" if self.fail_open else "rejecting requests (fail-closed)", policy.name,
            )
        if self.fail_open:
            return RateLimitResult(policy.name, True, policy.limit, policy.limit, 0, 0, degraded=True)
        raise RateLimitBackendError("The service is temporarily unable to process requests.", headers={"Retry-After": "5"}) from exc

    def deny(self, result: RateLimitResult) -> RateLimitExceededError:
        return RateLimitExceededError(headers=result.headers())

    # -- admin ----------------------------------------------------------------------------------
    def status(self, policy: RateLimitPolicy | str, identity: Identity, route: str | None = None) -> RateLimitResult:
        policy = self.policy(policy) if isinstance(policy, str) else policy
        return self.limiter.get_status(self.key_for(policy, identity, route), policy)

    def reset(self, policy: RateLimitPolicy | str, identity: Identity, route: str | None = None) -> bool:
        policy = self.policy(policy) if isinstance(policy, str) else policy
        return self.limiter.reset(self.key_for(policy, identity, route))

    def clear(self) -> int:
        return self.limiter.clear()

    def check(self) -> None:
        self.limiter.check()

    def close(self) -> None:
        self.limiter.close()
