"""This project's rate-limit policies and rules. The token bucket, drivers, middleware and the 429 responses are
the framework's; define policies here and apply them to routes.

    from {{ package }}.modules.rate_limiting import RateLimitPolicy, RateLimitRule, rate_limit

    POLICIES = (RateLimitPolicy(name="search", limit=30, period=60, by="user"),)
    RULES = (RateLimitRule("search", "/api/v1/search", methods=("GET",)),)      # applied by the global middleware

    @router.get("/search", dependencies=[Depends(rate_limit("search"))])         # or per route
    def search(): ...
"""

from fastapi_modular_framework.rate_limiting.dependencies import rate_limit
from fastapi_modular_framework.rate_limiting.policies import RateLimitPolicy, RateLimitRule

#: Extra reusable policies (handed to the framework's ``RateLimitServiceProvider.POLICIES``).
POLICIES: tuple[RateLimitPolicy, ...] = ()
#: Extra rules that apply a policy to a path (``RateLimitServiceProvider.RULES``).
RULES: tuple[RateLimitRule, ...] = ()

__all__ = ["POLICIES", "RULES", "RateLimitPolicy", "RateLimitRule", "rate_limit"]
