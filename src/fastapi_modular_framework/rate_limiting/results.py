"""What a limiter answers: a decision plus the numbers behind the rate limit headers."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome of one ``consume()`` / ``get_status()``.

    * ``limit``       - bucket capacity (maximum burst);
    * ``remaining``   - whole tokens left after this decision;
    * ``retry_after`` - seconds until a request of the same cost would be allowed (0 when allowed);
    * ``reset_after`` - seconds until the bucket is completely full again.
    * ``degraded``    - the backend failed and the request was let through (fail-open); the
                        numbers are not meaningful and no headers are emitted.
    """

    policy: str
    allowed: bool
    limit: int
    remaining: int
    retry_after: int
    reset_after: int
    degraded: bool = False

    def headers(self) -> dict[str, str]:
        """``RateLimit-*`` headers (IETF draft-ietf-httpapi-ratelimit-headers), plus ``Retry-After`` when denied."""
        if self.degraded:
            return {}
        headers = {
            "RateLimit-Limit": str(self.limit),
            "RateLimit-Remaining": str(self.remaining),
            "RateLimit-Reset": str(self.reset_after),
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(1, self.retry_after))
        return headers

    def restrictiveness(self) -> tuple[int, int, float]:
        """Sort key: denied first, then the fullest-used bucket (least remaining relative to its limit)."""
        return (0 if not self.allowed else 1, -self.retry_after, self.remaining / self.limit)


def most_restrictive(results: "list[RateLimitResult]") -> "RateLimitResult | None":
    """The result whose headers best describe the request: a denial, else the nearest to exhaustion."""
    real = [r for r in results if not r.degraded]
    return min(real, key=RateLimitResult.restrictiveness) if real else None
