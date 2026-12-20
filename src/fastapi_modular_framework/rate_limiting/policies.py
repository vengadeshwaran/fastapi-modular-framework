"""Rate limit policies: reusable, validated definitions (never hard-coded in middleware).

    RateLimitPolicy(name="api", limit=100, period=60)      # 100 requests burst, refilled at 100 per 60 s
    RateLimitPolicy(name="login", limit=5, period=60, by="ip")
    RateLimitPolicy(name="upload", limit=10, period=300, refill_amount=1, refill_interval=30)

Token bucket parameters
-----------------------
``limit``            capacity: the largest burst, and what a fresh client may do at once.
``refill_amount`` /  tokens added every ``refill_interval`` seconds (continuously, not in steps).
``refill_interval``  Default ``refill_amount=limit`` and ``refill_interval=period``, i.e. the bucket
                     refills completely over ``period`` seconds: "limit requests per period".
"""

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from typing import Any

from fastapi_modular_framework.rate_limiting.algorithm import BucketParams
from fastapi_modular_framework.rate_limiting.exceptions import InvalidPolicyError

_NAME = re.compile(r"[a-z][a-z0-9_\-]{0,31}")
BY_VALUES = ("user", "ip", "custom")
MAX_LIMIT = 1_000_000
MAX_PERIOD = 604_800  # one week


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    limit: int
    period: int
    refill_amount: int | None = None
    refill_interval: int | None = None
    #: Who is limited: "user" (authenticated user id; anonymous requests fall back to their IP, so
    #: they are never unlimited), "ip", or "custom" (``identifier`` callable; None falls back to IP).
    by: str = "user"
    #: Tokens one request costs (heavier endpoints can cost more).
    cost: int = 1
    #: Count each route separately (the same client gets a separate bucket per route).
    per_route: bool = False
    #: For ``by="custom"``: ``(request) -> str | None``. The result is always hashed into the key.
    identifier: Callable[[Any], str | None] | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        def bad(message: str) -> InvalidPolicyError:
            return InvalidPolicyError(f"Policy '{self.name}': {message}" if isinstance(self.name, str) else message)

        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise InvalidPolicyError("A policy name is 1-32 lowercase letters, digits, '_' or '-', starting with a letter.")
        for label, value, low, high in (
            ("limit", self.limit, 1, MAX_LIMIT),
            ("period", self.period, 1, MAX_PERIOD),
            ("refill_amount", self.refill_amount if self.refill_amount is not None else self.limit, 1, MAX_LIMIT),
            ("refill_interval", self.refill_interval if self.refill_interval is not None else self.period, 1, MAX_PERIOD),
            ("cost", self.cost, 1, MAX_LIMIT),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise bad(f"{label} must be an integer between {low} and {high}.")
        if self.cost > self.limit:
            raise bad("cost cannot exceed limit (such a request could never be allowed).")
        if self.by not in BY_VALUES:
            raise bad(f"by must be one of {', '.join(BY_VALUES)}.")
        if self.by == "custom" and not callable(self.identifier):
            raise bad("by='custom' needs an identifier callable.")
        if self.identifier is not None and self.by != "custom":
            raise bad("identifier is only used with by='custom'.")

    @property
    def params(self) -> BucketParams:
        return BucketParams(
            capacity=self.limit,
            refill_amount=self.refill_amount if self.refill_amount is not None else self.limit,
            interval=self.refill_interval if self.refill_interval is not None else self.period,
        )


@dataclass(frozen=True)
class RateLimitRule:
    """Apply ``policy`` to requests matching ``path`` (exact, or ``prefix=True`` for the path and below)
    and, optionally, only for some HTTP methods. Rules *add* to the global policy."""

    policy: str
    path: str
    methods: tuple[str, ...] = ()
    prefix: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path.startswith("/") or "?" in self.path:
            raise InvalidPolicyError("A rule path must be an absolute URL path such as /api/v1/auth/login.")
        object.__setattr__(self, "methods", tuple(m.upper() for m in self.methods))
        object.__setattr__(self, "path", self.path.rstrip("/") or "/")

    def matches(self, method: str, path: str) -> bool:
        if self.methods and method.upper() not in self.methods:
            return False
        if path == self.path:
            return True
        return self.prefix and (self.path == "/" or path.startswith(self.path + "/"))
