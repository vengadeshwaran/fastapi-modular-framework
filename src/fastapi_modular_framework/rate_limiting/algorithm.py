"""The token bucket, as pure integer arithmetic shared by every driver.

A bucket holds up to ``capacity`` tokens and is refilled continuously at
``refill_amount`` tokens per ``interval`` seconds. A request of cost *c* is allowed when at least
*c* tokens are present, and then removes them. Idle clients therefore recover and may burst up to
``capacity``; sustained traffic is limited to the refill rate.

Exactness: tokens are stored as integer *milli-tokens* and time as integer milliseconds, so there is
no floating point. The Redis Lua script implements the same steps with the same integer operations,
which is what makes both drivers return identical results for identical timelines (and why the
tests can compare them).

Known limits: refill is computed on each request; the stored timestamp advances only by the time
that the added milli-tokens account for, so polling a bucket never slows its refill (rounding is under 1 ms); the Redis driver uses the Redis server clock, the memory driver
the local monotonic clock; a bucket is a *rate* limit, not a quota counter - it does not guarantee
"at most N requests in any window", only at most ``capacity + rate * t`` in any span of ``t`` seconds.
"""

from dataclasses import dataclass

SCALE = 1000  # milli-tokens per token


@dataclass(frozen=True)
class BucketParams:
    capacity: int
    refill_amount: int
    interval: int  # seconds


@dataclass(frozen=True)
class Outcome:
    allowed: bool
    tokens: int      # milli-tokens after the step
    stamp: int       # ms timestamp the stored state refers to
    retry_ms: int    # wait until a request of this cost would pass (0 if allowed)
    full_ms: int     # wait until the bucket is full


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def step(tokens: int | None, stamp: int | None, now_ms: int, params: BucketParams, cost: int, consume: bool) -> Outcome:
    """Advance a bucket to ``now_ms`` and (if ``consume``) try to take ``cost`` tokens."""
    capacity = params.capacity * SCALE
    if tokens is None or stamp is None:
        tokens, stamp = capacity, now_ms
    elapsed = max(0, now_ms - stamp)  # a clock that stepped backwards adds nothing
    elapsed = min(elapsed, _ceil_div(capacity * params.interval, params.refill_amount))  # time to fill from empty
    added = elapsed * params.refill_amount // params.interval
    if added > 0:
        tokens = min(capacity, tokens + added)
        stamp += _ceil_div(added * params.interval, params.refill_amount)  # keep the fractional remainder of elapsed time
    if tokens >= capacity:
        stamp = now_ms
    need = cost * SCALE
    allowed = tokens >= need
    if allowed and consume:
        tokens -= need
    since = now_ms - stamp
    retry_ms = 0 if allowed else max(0, _ceil_div((need - tokens) * params.interval, params.refill_amount) - since)
    full_ms = 0 if tokens >= capacity else max(0, _ceil_div((capacity - tokens) * params.interval, params.refill_amount) - since)
    return Outcome(allowed, tokens, stamp, retry_ms, full_ms)


def seconds(ms: int) -> int:
    """Whole seconds, rounded up (a header must never promise an earlier time than the truth)."""
    return _ceil_div(ms, 1000)
