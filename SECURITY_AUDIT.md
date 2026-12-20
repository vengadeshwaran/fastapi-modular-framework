# SECURITY_AUDIT.md — STEP 9, Phase 1

Scope: authentication, authorization, JWT, RBAC, password hashing, SQL injection, input validation, CORS, trusted
proxies, secrets, error handling. **Audit only — no code was changed.** Date: 2026-12-18. Version audited: 1.0.0
(`src/fastapi_modular_framework`, Python 3.14.4, FastAPI 0.168, Starlette 1.10, SQLAlchemy 2.0).

## How this audit was done

* Every finding below comes from reading the source. Paths are relative to the project root.
* Findings marked **[PoC]** were reproduced with a throw-away script (`/tmp/audit_poc/poc.py`, in-memory SQLite,
  `create_test_application(FRAMEWORK_MODULES=["core","database","auth"])`). The script lives outside the repository and
  nothing in the repository was modified. Output is quoted verbatim.
* Documentation was not treated as evidence. Where a document and the code disagree, the code wins.
* Not done: no network penetration test, no dependency CVE scan (`pip-audit` is not installed — see SEC-18), no
  PostgreSQL run (no server available), no fuzzing.

## Summary

| ID | Title | Risk | Phase |
|---|---|---|---|
| SEC-01 | An `admin` can reset the password/e-mail of a `super_admin` and take over the account **[PoC]** | **Critical** | 2 |
| SEC-02 | Known default JWT secret is accepted outside `production` (default `ENVIRONMENT` is `development`) **[PoC]** | **High** | 2 |
| SEC-03 | Brute-force protection is off by default and is per-IP only | **High** | 2 |
| SEC-04 | Password change / deactivation does not revoke existing sessions **[PoC]** | **High** | 2 |
| SEC-05 | E-mail addresses are case-sensitive: duplicate accounts **[PoC]** | Medium | 2 |
| SEC-06 | User enumeration through registration and login timing **[PoC]** | Medium | 2 |
| SEC-07 | Password policy is inconsistent between endpoints; no rehash-on-login | Medium | 2 |
| SEC-08 | JWT: no issuer/audience, no key rotation, one secret reused for three purposes | Medium | 3 |
| SEC-09 | API docs stay enabled in production **[PoC]** | Medium | 2 |
| SEC-10 | Trusted-proxy logic exists only inside the rate limiter | Medium | 5 |
| SEC-11 | No request-body size limit or request timeout at application level | Medium | 5 |
| SEC-12 | No TLS options for Redis; database TLS only through a hand-written URL | Medium | 3 |
| SEC-13 | Expired/revoked refresh tokens are never purged | Medium | 3 |
| SEC-14 | CORS `allow_methods` / `allow_headers` are hard-coded to `*` | Low | 3 |
| SEC-15 | Security headers: no CSP / Permissions-Policy; none on unhandled-500 responses | Low | 3 |
| SEC-16 | Unauthenticated sample health route discloses app name, version, environment | Low | 4 |
| SEC-17 | Authorization is role-name strings only (no permissions/policies) | Medium | 3 |
| SEC-18 | Supply chain: wide version ranges, no lock file, no vulnerability scan, unfamiliar test dependency | Medium | 7 |
| SEC-19 | No account lifecycle: no e-mail verification, password reset, MFA | Medium | 3 |

Verified as sound (no finding): see "What is done well" at the end.

---

## SEC-01 — Admin can take over a `super_admin` account

* **Risk level:** **Critical**
* **Current implementation:** `PUT /users/{user_id}` lets the caller update a user when they own the profile *or* hold
  `admin`/`super_admin`. `UserUpdate` accepts `name`, `email`, `password`, `is_active`.
* **Evidence:**
  * `src/fastapi_modular_framework/controllers/user_controller.py:16` — `ADMIN_ROLES = {"admin", "super_admin"}`
  * `controllers/user_controller.py:78-98` — the only checks are "own profile or admin" and "only admins may set
    `is_active`". The target user's role is never compared with the caller's.
  * `schemas/user.py:145-150` — `UserUpdate` contains `email` and `password`.
  * `services/user_service.py:53-72` — hashes and stores whatever password is supplied.
  * `api/routes/users.py:70-84` — route depends only on `get_current_user`.
* **Reproduction [PoC]:**
  ```
  P4 admin PUT super_admin password -> 200
  P4 login as super_admin with the new password -> 200
  ```
* **Identified gap:** There is no role hierarchy. Any `admin` can change the password (or e-mail, or `is_active`) of any
  `super_admin`, then log in as them. `super_admin` is the only role allowed to delete users and assign roles
  (`api/routes/users.py:87-96`, `api/routes/roles.py:35-60`), so this is a full privilege escalation. The same applies
  to an admin disabling a `super_admin` (`is_active=false`).
* **Recommended solution:** Add a rank check in the controller/service: a caller may modify another user only if the
  caller's highest rank is **strictly greater** than the target's, or the target is the caller. Only `super_admin`
  may change another user's password, e-mail or roles. Cover it with regression tests (admin→admin, admin→super_admin,
  super_admin→admin, self-update). Keep the role-name constants in one place.
* **Dependencies:** SEC-17 (a real policy layer would make this rule declarative); SEC-04 (revoke sessions when an
  admin changes someone's credentials).
* **Suggested phase:** **Phase 2** (first item).

## SEC-02 — Default JWT secret accepted outside `production`

* **Risk level:** **High**
* **Current implementation:** `JWT_SECRET_KEY` has a published default. Placeholder markers are rejected only when
  `ENVIRONMENT == "production"`, and only if the auth module is active.
* **Evidence:**
  * `core/config.py:165-167` — default `dev-only-change-this-secret-key-at-least-32-chars`.
  * `core/config.py:42` — `ENVIRONMENT` defaults to `development`.
  * `core/config.py:562-571` — `if self.ENVIRONMENT != "production": return self`, then the marker check.
  * `core/config.py:30-36` — the marker list.
* **Reproduction [PoC]:** `P6 ENVIRONMENT=staging accepted with default JWT secret: True`
* **Identified gap:** A deployment that forgets `ENVIRONMENT=production`, or uses `staging` for an internet-facing
  environment, signs tokens with a secret that is public in the package. Anyone can then mint a valid `super_admin`
  token for any `sub`. The README states that production refuses a placeholder (`README.md:163`); that is true only when
  the operator sets `ENVIRONMENT` correctly. The failure mode is silent.
* **Recommended solution:** (1) Reject the placeholder in every environment except `development`/`testing`, i.e. also
  `staging`. (2) Better: remove the usable default — generate a random per-process secret in development with a log
  warning that tokens will not survive a restart. (3) Add a `check --deploy` style command (see MISSING_FEATURES MF-01)
  that fails on this condition.
* **Dependencies:** MF-01 (deployment check command).
* **Suggested phase:** **Phase 2**.

## SEC-03 — Brute-force protection is off by default and IP-only

* **Risk level:** **High**
* **Current implementation:** A rate-limiting module exists with a strict `login` policy (5 requests / 60 s per IP)
  applied to `/auth/login` and `/auth/register`. It is only active when `RATE_LIMIT_ENABLED=true`, and the default
  driver is in-process memory.
* **Evidence:**
  * `core/config.py:152-153` — `RATE_LIMIT_ENABLED = False`, `RATE_LIMIT_DRIVER = "memory"`.
  * `providers/rate_limit.py:48` and `:58-59` — the `login` policy and its two rules.
  * `providers/rate_limit.py:64-65` — `register()` returns immediately when disabled.
  * `core/middleware.py:65-69` — middleware only added when enabled.
  * There is no per-account counter, lockout or back-off anywhere (`grep` for `lockout|failed_login|login_attempt` finds
    nothing in `src/`).
* **Measured cost:** one Argon2id hash = **89.9 ms** (mean of 5, default `time_cost=3, memory_cost=64 MiB,
  parallelism=4`). Without rate limiting an unauthenticated client can force that CPU/memory cost per request.
* **Identified gap:** Out of the box, `/auth/login` is brute-forceable and `/auth/register` can be used to burn CPU and
  fill the table. When enabled with the memory driver, each worker keeps its own counters, so the effective limit is
  `5 × workers`. A distributed attacker (many IPs) is never limited per account.
* **Recommended solution:** (1) Enable rate limiting by default for the `auth` module (or fail `check --deploy` when
  it is off). (2) Require the Redis driver when more than one worker is configured, or warn loudly. (3) Add a second
  `login` bucket keyed by the normalised e-mail so a botnet cannot hammer one account. (4) Optional progressive delay.
* **Dependencies:** SEC-05 (normalise the e-mail first), SEC-10 (client IP behind a proxy), PERF-03.
* **Suggested phase:** **Phase 2**.

## SEC-04 — Sessions survive credential changes

* **Risk level:** **High**
* **Current implementation:** Refresh tokens are stored hashed with a revocation timestamp. Access tokens are
  stateless (15 min). Revocation happens on logout, on refresh rotation, and on detected reuse.
* **Evidence:**
  * `services/user_service.py:53-72` — `update_user` hashes a new password but never touches refresh tokens.
  * `services/auth_service.py:135-182` — rotation/reuse handling; nothing calls `revoke_all_for_user` on a password
    change.
  * `dependencies/auth.py:47-51` — access tokens are accepted until `exp` as long as the user is active.
* **Reproduction [PoC]:**
  ```
  P5 refresh token after password change -> 200 (200 = old session survives)
  P5 old access token after password change -> 200
  ```
* **Identified gap:** If an account is compromised and the owner (or an admin) changes the password, the attacker's
  refresh token keeps working for up to 7 days (`REFRESH_TOKEN_EXPIRE_DAYS`, `core/config.py:170`) and it can keep
  rotating itself. There is also no "log out everywhere" endpoint and no way for a user to list their sessions.
* **Recommended solution:** Call `RefreshTokenRepository.revoke_all_for_user` whenever the password hash, e-mail or
  `is_active` flag changes (same transaction). Add `POST /auth/logout-all`. Add a `token_version`/`password_changed_at`
  claim check if immediate access-token invalidation is required.
* **Dependencies:** SEC-01, SEC-13.
* **Suggested phase:** **Phase 2**.

## SEC-05 — E-mail comparison is case-sensitive

* **Risk level:** Medium
* **Current implementation:** `EmailStr` lower-cases only the domain; lookups use exact equality.
* **Evidence:**
  * `schemas/auth.py:22`, `schemas/user.py:134` — `EmailStr`.
  * `repositories/user_repository.py:62-65` — `select(User).where(User.email == email)`.
  * `models/user.py:28-33` — plain `UNIQUE` on `email`, no case-insensitive index.
* **Reproduction [PoC]:**
  ```
  P1 register 'Alice@' then 'alice@' -> 201 201 (201,201 = duplicate accounts by case)
  ```
* **Identified gap:** Two accounts can exist for one mailbox. It enables confusing look-alike registrations,
  defeats per-account throttling (SEC-03), and will break any future password-reset flow.
* **Recommended solution:** Normalise (`strip().lower()`) at the schema boundary and on every lookup; add a unique index
  on `lower(email)` through a **new** migration (existing migrations must stay untouched); provide a data-check step
  that reports existing case-collisions before the index is created.
* **Dependencies:** a new migration (see DB-04 for safe-migration rules).
* **Suggested phase:** **Phase 2** (code) / **Phase 3** (migration).

## SEC-06 — User enumeration

* **Risk level:** Medium
* **Current implementation:** Registration answers `409` with the address in the message; login computes the Argon2
  verification only when the user exists.
* **Evidence:**
  * `services/auth_service.py:63-66` and `:94` — `A user with email '…' already exists.`
  * `services/auth_service.py:124-130` (condition at `:127`) — `if user is None or not verify_password(...)`: short-circuits, so an unknown
    address skips the hash.
* **Reproduction [PoC]:**
  ```
  P2 duplicate register discloses: 409 A user with email 'alice@example.com' already exists.
  P3 failed-login median ms: existing=96.9 unknown=10.2
  ```
  A ~10× timing difference makes enumeration trivial even if the message were unified.
* **Recommended solution:** On unknown user run a verification against a fixed dummy Argon2 hash so both paths cost the
  same. For registration, either accept the enumeration (common, document it) or switch to "check your inbox" once
  e-mail verification exists (MF-04). Keep the 409 only for authenticated admin creation.
* **Dependencies:** MF-04 (e-mail verification) for a complete fix.
* **Suggested phase:** **Phase 2** (timing) / **Phase 3** (registration flow).

## SEC-07 — Password policy inconsistent; no rehash

* **Risk level:** Medium
* **Current implementation:** Self-registration requires 8–255 chars with upper/lower/digit. Admin creation and any
  update accept 6–255 characters with no complexity rule. Hashing uses `argon2-cffi` defaults.
* **Evidence:**
  * `schemas/auth.py:23, 32-45` — 8 chars + complexity (register only).
  * `schemas/user.py:135` — `UserCreate.password` `min_length=6`; `:150` — `UserUpdate.password` `min_length=6`.
  * `core/security.py:22-26` — `PasswordHasher(type=Type.ID)` with library defaults.
  * `grep check_needs_rehash` over `src/` → no match.
* **Identified gap:** A user can register with a strong password and later change it to `abcdef`. Hash parameters can
  never be raised for existing users because logins never rehash. The complexity rule (upper+lower+digit) is the kind
  NIST SP 800-63B recommends against; length and a breached-password check matter more.
* **Recommended solution:** One shared password validator used by register, create, update, reset and bootstrap; minimum
  length 10–12; optional deny-list; make the Argon2 parameters configurable and call `check_needs_rehash` after a
  successful verification.
* **Dependencies:** none.
* **Suggested phase:** **Phase 2**.

## SEC-08 — JWT design limits

* **Risk level:** Medium
* **Current implementation:** HS256/384/512 with one shared secret; claims `sub`, `type`, `iat`, `exp` (+`jti` on
  refresh tokens).
* **Evidence:**
  * `core/security.py:101-109, 133-141` — payloads; no `iss`, `aud`, `nbf` or access-token `jti`.
  * `core/config.py:29` — only HMAC algorithms allowed; `:520-529` validator.
  * `core/config.py:420-421` — storage signing key is derived from `JWT_SECRET_KEY` when unset.
  * `rate_limiting/key_resolver.py:63` — the rate-limit hashing key is also derived from `jwt_secret`.
* **Identified gap:** (a) No key id, so rotating the secret invalidates every token at once and there is no overlap
  window. (b) One secret serves JWT signing, signed storage URLs and rate-limit key hashing; a leak of one compromises
  all (the derivations are purpose-bound for the rate limiter, which is good, but the root secret is shared).
  (c) Without `iss`/`aud`, a token minted by one service sharing the secret is valid in another.
  (d) A second code path decodes tokens: `rate_limiting/key_resolver.py:128-131` re-implements decoding; it must stay in
  lock-step with `core/security.py:decode_token` (both currently require `sub,type,iat,exp`).
* **Recommended solution:** Accept a list of secrets (`JWT_SECRET_KEY` + `JWT_SECRET_KEY_FALLBACKS`, the Django
  approach) with a `kid` header; add `iss`/`aud` settings and validate them; derive purpose-bound sub-keys (HKDF) for
  storage and rate limiting; make `KeyResolver` call the one decoder. Consider RS256/EdDSA for multi-service setups.
* **Dependencies:** SEC-02.
* **Suggested phase:** **Phase 3**.

## SEC-09 — Interactive docs enabled in production

* **Risk level:** Medium
* **Current implementation:** `ENABLE_DOCS` defaults to `true`; production validation does not look at it.
* **Evidence:** `core/config.py:47`; `core/config.py:555-584` (no `ENABLE_DOCS` check); `core/application.py:75-77`.
* **Reproduction [PoC]:** `P7 production + ENABLE_DOCS default: True`
* **Identified gap:** A correctly-configured production instance publishes its full schema, including `/roles` and
  admin routes, to anonymous clients; Swagger UI also loads assets from a CDN.
* **Recommended solution:** Default `ENABLE_DOCS` to `false` when `ENVIRONMENT=production` (explicit opt-in), and report
  it in the deployment check.
* **Dependencies:** MF-01.
* **Suggested phase:** **Phase 2**.

## SEC-10 — Trusted-proxy handling is local to the rate limiter

* **Risk level:** Medium
* **Current implementation:** `RATE_LIMIT_TRUSTED_PROXIES` controls how `X-Forwarded-For` is read, right-to-left, by the
  rate limiter only. `/0` networks are rejected.
* **Evidence:** `core/config.py:159, 468-483`; `rate_limiting/key_resolver.py:91-108`. `grep -rn
  "proxy_headers|ProxyHeaders|forwarded-allow|TrustedHost|HTTPSRedirect" src docs README.md` → **no matches**.
* **Identified gap:** The logic itself is careful (right-to-left walk, hop and length caps, IPv6 /64 bucketing). But
  nothing else knows the client IP: the access log (`framework/middleware.py:83-95`) omits it, `request.client` is the
  proxy for every handler, `request.url.scheme` is `http` behind a TLS proxy (wrong redirects and OpenAPI server URLs),
  there is no `Host` header allow-list (host-header poisoning), and no documentation tells operators to run
  `uvicorn --proxy-headers --forwarded-allow-ips`.
* **Recommended solution:** One `TRUSTED_PROXIES` setting that drives a single ASGI middleware (client IP, scheme, host)
  used by logging, rate limiting and handlers; `ALLOWED_HOSTS`; deployment docs (see DEP-02).
* **Dependencies:** DEP-02, OBS-04.
* **Suggested phase:** **Phase 5**.

## SEC-11 — No request size limit or timeout

* **Risk level:** Medium
* **Current implementation:** Pydantic validates field lengths *after* the body is read. Storage has a file-size cap
  (`STORAGE_MAX_FILE_SIZE`, `core/config.py:140`).
* **Evidence:** `grep -rni "max_body|body_size|MAX_REQUEST" src` → only `notifications/messages.py` (unrelated). No
  middleware limits `Content-Length` or streams.
* **Identified gap:** A client can send an arbitrarily large JSON body to any endpoint; memory is bounded only by the
  ASGI server. No per-request time budget exists.
* **Recommended solution:** `MAX_REQUEST_BODY_BYTES` ASGI middleware (reject on `Content-Length`, count streamed bytes);
  document server-level limits (`uvicorn --limit-max-requests`, proxy `client_max_body_size`).
* **Dependencies:** none.
* **Suggested phase:** **Phase 5**.

## SEC-12 — Transport security for backing services

* **Risk level:** Medium
* **Current implementation:** Redis settings are host/port/db/password/timeout only. SMTP defaults to STARTTLS. The
  database URL is passed straight to SQLAlchemy.
* **Evidence:** `core/config.py:77-81` (no `REDIS_SSL`); `cache/drivers/redis_driver.py:99-101` (no `ssl` argument);
  `core/config.py:123-124` (`MAIL_USE_TLS=True`); `database/session.py:24-30` (no `sslmode`/`connect_args`);
  `core/config.py:630-633` (the generated URL has no `sslmode`).
* **Identified gap:** Redis traffic (queue payloads, cache, rate-limit counters, scheduler locks) cannot be encrypted
  through configuration; a managed Redis that requires TLS is unreachable. A database URL built from the individual
  `DATABASE_*` settings cannot request TLS at all.
* **Recommended solution:** `REDIS_SSL`, `REDIS_SSL_CA_CERTS`, `DATABASE_SSLMODE` (or document "use `DATABASE_URL`"); a
  production check that warns when the database host is not loopback and TLS is not requested.
* **Dependencies:** MF-01.
* **Suggested phase:** **Phase 3**.

## SEC-13 — Refresh tokens are never purged

* **Risk level:** Medium
* **Current implementation:** Rotation inserts a row per refresh; rows are revoked, not deleted.
* **Evidence:** `services/auth_service.py:100-122, 166-176`; `grep -rn "purge\|delete_expired\|prune" src` finds only
  scheduler history and queue code; nothing for `refresh_tokens`.
* **Identified gap:** One row per login and per refresh, forever. At 15-minute access lifetimes a single active user
  adds ~100 rows/day. Lookups stay indexed (`models/refresh_token.py:29-40`) but the table grows without bound.
* **Recommended solution:** `auth:prune-tokens` CLI command plus a scheduler task (the scheduler module exists) that
  deletes rows expired for more than N days; cap active sessions per user.
* **Dependencies:** scheduler module (optional).
* **Suggested phase:** **Phase 3**.

## SEC-14 — CORS verbs and headers are fixed to `*`

* **Risk level:** Low
* **Evidence:** `core/middleware.py:56-61` — `allow_methods=["*"]`, `allow_headers=["*"]`; no `max_age`.
* **Gap:** Origins are validated well (wildcard rejected in production, wildcard+credentials rejected —
  `core/config.py:582-593`), but the allowed verbs/headers cannot be narrowed and preflight results are not cached.
* **Recommended solution:** `CORS_ALLOW_METHODS`, `CORS_ALLOW_HEADERS`, `CORS_MAX_AGE` with the current values as defaults.
* **Dependencies:** none. **Phase:** 3.

## SEC-15 — Security headers

* **Risk level:** Low
* **Evidence:** `framework/middleware.py:98-129` sets `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy:
  no-referrer`, HSTS in production. `core/middleware.py:12-14` documents that unhandled 500 responses (Starlette's
  outermost `ServerErrorMiddleware`) carry neither security nor CORS headers.
* **Gap:** No `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`; no CSP (deliberately,
  because `/docs` uses a CDN). No `preload` option for HSTS. For a JSON API most of these are optional; the 500 case is
  the real inconsistency.
* **Recommended solution:** Optional `SECURITY_HEADERS_*` overrides; a strict default CSP for API responses, relaxed
  only on docs paths.
* **Dependencies:** SEC-09. **Phase:** 3.

## SEC-16 — Sample health route discloses build metadata

* **Risk level:** Low
* **Evidence:** `cli/templates/project/health.py.tpl` — `GET /health/app` returns `app`, `version`, `environment` without
  authentication (the template says "no secrets", and that is correct, but it aids fingerprinting).
* **Recommended solution:** Return only `status` publicly; put details behind an internal-only path or a token.
* **Dependencies:** OBS-02. **Phase:** 4.

## SEC-17 — Authorization is role names only

* **Risk level:** Medium
* **Evidence:** `dependencies/auth.py:87-100` (`require_roles` compares names); `controllers/user_controller.py:24-26`
  (`_is_admin`); there is no permission table (`migrations/versions/0004_add_rbac_and_refresh_tokens.py` creates roles and
  `user_roles` only).
* **Gap:** Every authorization rule is a hard-coded role list in route decorators or controllers. Projects cannot grant
  a capability (`users.delete`) without inventing a role, and ownership rules are re-implemented per controller
  (`get_user_controller`, `update_user_controller`) — which is exactly how SEC-01 slipped in.
* **Recommended solution:** A small policy layer: `Policy` classes with `can(user, action, resource)`, a
  `Depends(authorize("users.update", resource_loader))` helper, role→permission mapping in config or table.
  Do **not** import Laravel's full Gate/Policy machinery; a function-based registry is enough.
* **Dependencies:** SEC-01.
* **Suggested phase:** **Phase 3**.

## SEC-18 — Supply chain and dependency hygiene

* **Risk level:** Medium
* **Evidence:** `pyproject.toml:21-29` ranges such as `fastapi>=0.115.0,<1.0.0`; no lock file in the repository; `venv`
  has no `pip-audit`, `bandit`, `mypy`, `ruff` or coverage plugin; `pyproject.toml:61` lists `httpx2` in the `test`
  extra, which is an unfamiliar distribution name (the installed copy works, but its provenance should be confirmed
  before it ships in a published extra).
* **Gap:** A fresh install pulls whatever is newest within very wide ranges (FastAPI 0.115 → 1.0). There is no
  automated vulnerability check and no reproducible lock for CI.
* **Recommended solution:** Constraints/lock file for CI, `pip-audit` in CI, Dependabot/Renovate, a documented minimum
  tested matrix, confirm or replace `httpx2`.
* **Dependencies:** DX-02 (CI). **Phase:** 7.

## SEC-19 — Missing account lifecycle features

* **Risk level:** Medium
* **Evidence:** `grep -rIil "email_verif|verify_email|password_reset|reset_password" src docs tests` → 0 files.
* **Gap:** No e-mail verification, no forgotten-password flow, no MFA, no account-lock/disable notification. Every real
  deployment needs at least the first two; each team will otherwise write them differently (and often insecurely).
  The notification module (mail channel) already exists, so the building blocks are present.
* **Recommended solution:** Optional `auth` sub-features built on the existing notification and queue modules: signed
  one-time tokens (hashed in DB, single use, 30-minute lifetime), generic responses, rate limited. See MF-04.
* **Dependencies:** SEC-05, SEC-06, notifications module. **Phase:** 3.

---

## What is done well (verified in code)

* **SQL injection:** every query uses the SQLAlchemy expression API with bound parameters. The only `text()` call is the
  constant `SELECT 1` (`core/database.py:15`). Dynamic identifiers (queue names, table names) never come from request
  input. No finding.
* **Refresh-token rotation with reuse detection:** tokens are stored as SHA-256 digests (`core/security.py:78-80`),
  looked up `FOR UPDATE`, revoked atomically with the issue of the new pair, and presenting a revoked token revokes all
  of the user's tokens (`services/auth_service.py:150-153, 166-173`).
* **JWT validation:** algorithm allow-list, required claims, token-type check (`core/security.py:149-176`), HMAC-only,
  secret ≥ 32 characters (`core/config.py:509-518`).
* **Password hashing:** Argon2id with random salts, constant-time verification inside the library, plaintext never
  logged; a bundled migration upgrades legacy plaintext.
* **Error handling:** one envelope; 5xx details never returned; validation errors drop echoed input
  (`framework/exception_handlers.py:110-119`); header values with CR/LF dropped (`:205-209`); SQLAlchemy errors mapped to
  a generic message (`:212-224`).
* **Log hygiene:** redaction of passwords, bearer tokens, JWTs and DB URL credentials in messages **and** tracebacks on
  a copy of the record (`framework/logging.py:27-83`); query strings never logged
  (`framework/middleware.py:1-8`).
* **Secrets in settings:** `SecretStr` for every credential; `safe_summary()` excludes them; the DB URL is a plain
  property so it never appears in `repr()` (`core/config.py:617-633`).
* **Signed URLs:** `hmac.compare_digest` (`storage/signing.py:50`).
* **Request IDs:** inbound IDs accepted only if they match `^[A-Za-z0-9._-]{1,64}$` (`framework/middleware.py:22, 38-40`).
* **Production config guard:** rejects debug, wildcard CORS and missing DB credentials (`core/config.py:555-584`) — see
  SEC-02 for its limits.
