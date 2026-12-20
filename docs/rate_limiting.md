# API Rate Limiting

Token-bucket rate limiting for the API: a global limit, stricter per-route limits (login, uploads…),
per-user and per-IP identification, a memory driver and an atomic Redis driver.
Disabled by default (`RATE_LIMIT_ENABLED=false`); when disabled **no rate-limiting code is imported**.

```
src/fastapi_modular_framework/rate_limiting/
  contracts/rate_limiter.py   RateLimiter ABC: consume, get_status, reset, clear, check
  algorithm.py                the token bucket as pure integer maths (shared by every driver)
  drivers/memory.py           per-process driver (thread-safe, bounded, LRU)
  drivers/redis.py            Redis driver: one Lua script = one atomic step (optional dependency)
  policies.py                 RateLimitPolicy / RateLimitRule
  key_resolver.py             who is the client? (verified user id, trusted-proxy aware IP, custom id)
  manager.py                  policy registry, key building, fail-open/closed, per-app instance
  middleware.py               pure-ASGI global/route limits, 429 responses and headers
  dependencies.py             rate_limit("policy") FastAPI dependency
  factory.py                  builds the manager from settings
src/fastapi_modular_framework/providers/rate_limit.py   RateLimitServiceProvider (policies, rules, lifecycle)
```

## Token bucket

A bucket holds up to `limit` tokens (the burst size) and refills continuously at
`refill_amount` tokens per `refill_interval` seconds (default: `limit` per `period`, e.g. 100 per 60 s).
A request costs `cost` tokens (default 1); it passes when enough tokens are available.
Idle clients recover and may burst up to `limit`; sustained traffic is held to the refill rate.

* Arithmetic is integer only (milli-tokens, milliseconds) and the Lua script performs the same steps,
  so memory and Redis give identical results for identical timelines (tested).
* The stored timestamp advances only by the time the added tokens account for, so polling a bucket
  never slows down its refill and `Retry-After` does not drift.
* **Limits of the model:** it bounds the rate, not "N requests in any window" (a full bucket allows
  `limit` requests at once, then `limit/period` per second). Retry/reset values are rounded **up** to whole
  seconds. The Redis driver uses the Redis server clock, the memory driver the local clock.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RATE_LIMIT_ENABLED` | `false` | install the middleware and provider services |
| `RATE_LIMIT_DRIVER` | `memory` | `memory` or `redis` |
| `RATE_LIMIT_PREFIX` | `fastapi_learning` | key namespace (share a Redis between apps safely) |
| `RATE_LIMIT_DEFAULT_LIMIT` / `_PERIOD` | `100` / `60` | the global `api` policy (1..1 000 000, 1..604 800 s) |
| `RATE_LIMIT_FAIL_OPEN` | `true` | what to do when the backend fails (below) |
| `RATE_LIMIT_EXCLUDED_PATHS` | empty | extra paths never limited; health, `/docs`, `/redoc`, `/openapi.json` are always excluded |
| `RATE_LIMIT_TRUSTED_PROXIES` | empty | IPs/CIDRs whose `X-Forwarded-For` is trusted |
| `RATE_LIMIT_HASH_IDENTIFIERS` | `false` | store HMAC digests instead of IPs/user ids in keys |
| `RATE_LIMIT_MEMORY_MAX_KEYS` | `100000` | memory bound (LRU eviction beyond it) |
| `RATE_LIMIT_CLEANUP_INTERVAL` | `60` | seconds between expiry sweeps (memory driver) |
| `REDIS_RATE_LIMIT_TIMEOUT` | `5` | connect/socket timeout for the limiter's own Redis client |

Redis host/port/db/password reuse the existing `REDIS_HOST/PORT/DB/PASSWORD` settings (the password is a
`SecretStr` and never printed). Settings are validated at startup (bad driver, bounds, relative excluded paths,
malformed proxies, and `/0` networks are rejected).

```env
# single process, development
RATE_LIMIT_ENABLED=true

# production behind a load balancer at 10.0.0.0/8, several workers
RATE_LIMIT_ENABLED=true
RATE_LIMIT_DRIVER=redis
RATE_LIMIT_TRUSTED_PROXIES=10.0.0.0/8
RATE_LIMIT_FAIL_OPEN=true
REDIS_RATE_LIMIT_TIMEOUT=1
```

## Memory vs Redis

* **memory** works with no extra packages. It is **process-local**: with N workers or servers each has its own buckets,
  so the effective limit is up to N× higher, and a restart resets them. It is **not** a distributed limiter.
  It is thread-safe (one lock), safe under asyncio, bounded by `RATE_LIMIT_MEMORY_MAX_KEYS` (least-recently-used
  buckets are evicted, counted in `evictions`) and sweeps fully-refilled buckets.
* **redis** shares limits across processes. `pip install -r requirements-redis.txt` (Redis ≥ 5 for script effects
  replication; imported lazily, a missing package fails at startup with a clear message). Each decision is a single Lua
  script (`EVALSHA`, falling back to `EVAL`), so there is no GET→INCR→EXPIRE race; every key gets a `PEXPIRE` equal to
  the time to refill plus one second, so idle keys disappear. `clear()` uses `SCAN` + `UNLINK` on the prefix only.

## Who is the client? (key resolution)

Keys look like `fastapi_learning:rate_limit:api:user:123`, `…:api:ip:192.0.2.10`, `…:login:ip:192.0.2.10`.

* `by="user"`: the id from a **verified** access token (signature, expiry and token type checked with the app's own
  settings). Anything else (missing, forged, expired, refresh token) falls back to the IP bucket, so a request is never unlimited
  and forged tokens cannot mint fresh buckets. Raw tokens never appear in keys, logs or errors.
* `by="ip"`: the socket peer. `X-Forwarded-For` is honoured **only** when the peer is in `RATE_LIMIT_TRUSTED_PROXIES`;
  the chain is then read from the right, skipping trusted hops, so entries an attacker prepends are ignored. Malformed,
  oversized (>1024 bytes) or overlong (>20 hops) headers fall back to the peer. IPv6 clients share a bucket per /64;
  IPv4-mapped IPv6 is normalised.
* `by="custom"` with `identifier=lambda request: ...`: the value is hashed (bounded key length, no raw data).
* `per_route=True` adds the route *template* (not the concrete URL) to the key, so `/users/1` and `/users/2` share a bucket
  and key growth stays bounded.

## Policies, rules and the dependency

```python
from fastapi_modular_framework.providers.rate_limit import RateLimitServiceProvider
from fastapi_modular_framework.rate_limiting import RateLimitPolicy, RateLimitRule

class AppRateLimitProvider(RateLimitServiceProvider):
    POLICIES = (RateLimitPolicy(name="search", limit=30, period=60, by="ip"),)
    RULES = (RateLimitRule("search", "/api/v1/search", methods=("GET",)),)
```

Built-in policies: `api` (global, from settings), `login` (5/60 s per IP) and `upload` (10/300 s per user). Built-in rules apply
`login` to `POST {API_PREFIX}/auth/login` and `/auth/register`. Rules are checked against registered policies at startup (typos fail fast).

Per-route alternative, no rule needed:

```python
from fastapi import Depends
from fastapi_modular_framework.rate_limiting import rate_limit

@router.post("/export", dependencies=[Depends(rate_limit("upload"))])
def export(): ...
```

**Precedence / no double counting.** For one request the global `api` policy and every matching rule are consumed by the
middleware; the dependency skips a policy the middleware already charged. Different policies stack (all must pass); the
response headers describe the most restrictive one. The dependency also works when the middleware is off or the path is excluded.
Paths are normalised (`//`, `.`, `..`, query strings ignored) before exclusion and rule matching, so `/docs/../api/x` cannot hide behind
an exclusion. `OPTIONS` (CORS preflight) is never counted.

## 429 response and headers

```
HTTP/1.1 429 Too Many Requests
Retry-After: 20
RateLimit-Limit: 100
RateLimit-Remaining: 0
RateLimit-Reset: 60
```
```json
{"success": false, "message": "Too many requests. Please retry later.", "error_code": "TOO_MANY_REQUESTS", "details": null, "detail": "Too many requests. Please retry later."}
```

`RateLimit-Limit` = bucket capacity, `RateLimit-Remaining` = whole tokens left, `RateLimit-Reset` = seconds until the bucket is full,
`Retry-After` = seconds until the request would succeed. The response carries `X-Request-ID`, security and CORS headers because
the middleware sits innermost in the stack (request id → logging → security headers → CORS → rate limit).

## Failure handling: fail-open vs fail-closed

If the backend fails (Redis down or slow), `RATE_LIMIT_FAIL_OPEN` decides:

* `true` (default): requests are allowed without rate-limit headers, the failure is logged (at most once per 30 s) and counted in
  `backend_failures`. Availability wins; protection is temporarily lost.
* `false`: requests get **503** `RATE_LIMIT_UNAVAILABLE` with `Retry-After: 5`. Protection wins (e.g. login brute-force); an outage of
  Redis becomes an outage of the API.

Errors are generic and never contain hosts, passwords or keys.

## Production notes

* Use `redis` with more than one worker/server; keep `REDIS_RATE_LIMIT_TIMEOUT` small (1–2 s) so a dead Redis does not stall requests.
* Set `RATE_LIMIT_TRUSTED_PROXIES` to your load balancer, and only to it; otherwise every client behind it shares one bucket.
  Do not trust a proxy that does not overwrite `X-Forwarded-For`.
* Use a Redis without `maxmemory-policy` eviction of these keys, or accept that evicted buckets reset.
* Per-user limits need the caller to send a valid access token; unauthenticated traffic is limited per IP.

## Cache module: evaluated, not reused

The Cache module exposes get/put/increment. A token bucket needs read-modify-write on two values with a computed expiry in one atomic step;
composing that from cache calls would be a non-atomic sequence (the race the requirement forbids). The limiter therefore ships its own Lua driver
with its own client, which also isolates its timeout, `clear`/`flush` operations and key namespace from the cache. It reuses only the shared `REDIS_*` settings.

## CLI

`python manage.py rate-limit:check` is read-only: it prints whether limiting is enabled, the driver, global policy, fail mode, number of trusted
proxies, registered policies/rules, Redis host/port/db (password shown only as `configured`), and checks the driver (Redis: `PING` + a read-only script probe).
It exits non-zero on failure and warns that the memory driver is per process.

## Testing

```bash
pytest tests/test_rate_limiting.py -q
# optional: also run the Lua script against a THROWAWAY Redis (the tests only touch their own prefix, but do not point at production)
RATE_LIMIT_TEST_REDIS_HOST=127.0.0.1 RATE_LIMIT_TEST_REDIS_PORT=6379 pytest tests/test_rate_limiting.py -q
```

To override in tests: `app.state.container.instance(RateLimitManager, my_manager, replace=True)`.
