# Rate limiting

The framework provides token-bucket rate limiting: a global limit (the `api` policy), strict built-in `login` and
`upload` policies, per-route limits and the `429` responses with `Retry-After` headers. This package holds the
project's own policies and rules (`POLICIES`, `RULES` in `__init__.py`); `{{ package }}/providers/rate_limiting.py`
hands them to the framework's provider.

## Global limit

Configured with settings (no code): `RATE_LIMIT_DEFAULT_LIMIT` (100) per `RATE_LIMIT_DEFAULT_PERIOD` seconds (60),
`RATE_LIMIT_EXCLUDED_PATHS`, `RATE_LIMIT_TRUSTED_PROXIES` (set it when running behind a proxy), `RATE_LIMIT_FAIL_OPEN`.

## Route-level limit

```python
from fastapi import Depends
from {{ package }}.modules.rate_limiting import rate_limit

@router.post("/export", dependencies=[Depends(rate_limit("upload"))])
def export(): ...
```

Define a new policy in `POLICIES` (`RateLimitPolicy(name="search", limit=30, period=60, by="user")`; `by` is `user`,
`ip` or `custom`) and apply it to a path with a `RateLimitRule` in `RULES`, or per route as above. Policies stack: the
global policy and a route policy must both pass.

## Driver

`RATE_LIMIT_DRIVER=memory` (default, per process) or `redis` (shared between processes; needs the optional
`pip install redis` and the `REDIS_*` settings). Check with `python manage.py rate-limit:check`.
