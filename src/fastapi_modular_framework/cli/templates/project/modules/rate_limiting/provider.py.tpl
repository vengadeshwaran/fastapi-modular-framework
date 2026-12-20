"""This project's rate-limit provider: the framework's ``RateLimitServiceProvider`` plus this project's policies."""

from fastapi_modular_framework.providers.rate_limit import RateLimitServiceProvider

from {{ package }}.modules.rate_limiting import POLICIES as PROJECT_POLICIES, RULES as PROJECT_RULES


class ProjectRateLimitServiceProvider(RateLimitServiceProvider):
    POLICIES = (*RateLimitServiceProvider.POLICIES, *PROJECT_POLICIES)
    RULES = (*RateLimitServiceProvider.RULES, *PROJECT_RULES)
