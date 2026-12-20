# MISSING_FEATURES.md — STEP 9, Phase 1

Capabilities that are **absent** from the code today (checked by reading the source and by `grep` over `src/`, `tests/`,
`docs/`; a feature mentioned only in documentation was not counted as present). Each item says whether it *makes sense* for
this framework. Companion files: `PRODUCTION_READINESS_AUDIT.md` (IDs `ARC/DB/PERF/OBS/DX/DEP`), `SECURITY_AUDIT.md`
(`SEC`), `STEP_9_ROADMAP.md`. Risk = what happens in production if the feature stays missing.

Selection rule: a feature is listed as **Build** only if (a) a real deployment needs it, (b) it fits the provider/module
design, and (c) it can be optional and off by default. Everything else is in §3 with the reason it was left out.

## 1. Summary

| ID | Feature | Risk if missing | Verdict | Phase |
|---|---|---|---|---|
| MF-01 | Deployment/system check command (`check --deploy`) | High | Build | 2 → 5 |
| MF-02 | Readiness & liveness endpoints | High | Build | 4 |
| MF-03 | Metrics | Medium | Build (optional extra) | 4 |
| MF-04 | E-mail verification and password reset | Medium | Build (optional) | 3 |
| MF-05 | Project-owned migrations | High | Build | 3 |
| MF-06 | User-model / token-claims provider contract | Medium | Build (small) | 4 |
| MF-07 | Permission / policy layer | Medium | Build (small) | 3 |
| MF-08 | Test factories and seeders | Low | Build (small) | 6 |
| MF-09 | Named database connections / read replica | Medium | Decide first | 6 |
| MF-10 | Docker and process-manager assets | High | Build | 5 |
| MF-11 | Session management and token pruning | Medium | Build | 3 |
| MF-12 | JWT key rotation, `iss`/`aud` | Medium | Build | 3 |
| MF-13 | Trusted-proxy, allowed-host and body-limit middleware | Medium | Build | 5 |
| MF-14 | Debug commands (`routes:list`, `about`, `shell`) | Low | Build | 4 |
| MF-15 | Unit of work / transaction helper | Medium | Build (small) | 4 |
| MF-16 | Secret files and generated settings reference | Medium | Build | 5/7 |
| MF-17 | Error-reporting and tracing hooks | Medium | Build (optional extra) | 4 |
| MF-18 | CI pipeline, typing, lint | Medium | Build | 7 |
| MF-19 | Multi-factor authentication | Low–Medium | Later (post-1.1) | — |
| MF-20 | Pagination helpers | Low | Build (small) | 6 |

---

## 2. Features to build

### MF-01 — Deployment / system check command
* **Current implementation:** `fastapi-modular health` is a read-only runtime check (`cli/services/health.py`); settings
  validate themselves at construction (`core/config.py:555-584`). Nothing evaluates *deployment quality*.
* **Evidence:** `python manage.py list` (44 commands) has no `check`; SEC-02, SEC-03, SEC-09, PERF-03, SEC-12 all describe
  conditions that are valid configuration but unsafe in production.
* **Identified gap:** No single place says "this configuration will run, but should not face the internet".
* **Risk level:** High (it is the cheapest control for half the findings).
* **Recommended solution:** `fastapi-modular check [--deploy] [--json]`; each check has an ID, severity and fix hint:
  default or weak JWT secret, `ENVIRONMENT` not production, docs enabled, memory drivers with >1 worker, rate limiting
  disabled with auth enabled, DB without TLS on a non-local host, CORS wildcard, `DEBUG`, missing Redis TLS, pending
  migrations. Exit code non-zero on `error`. Reuse `HealthChecker`.
* **Dependencies:** none; richer once SEC-12 / MF-16 add settings.
* **Suggested phase:** Phase 2 (first checks, alongside the Critical fixes) → extended in Phase 5.

### MF-02 — Liveness and readiness endpoints
* **Current implementation:** `GET /health` returns a constant (`controllers/health_controller.py:4-10`).
* **Identified gap:** See OBS-02: no readiness, no dependency checks, no draining state.
* **Risk level:** High.
* **Recommended solution:** `/health/live`, `/health/ready` with per-check timeout, provider status, database/Redis ping,
  optional "migrations at head" check; no internals in the body; `/health` kept as an alias.
* **Dependencies:** ARC-02 (provider startup status), DEP-03 (draining).
* **Suggested phase:** Phase 4.

### MF-03 — Metrics
* **Current implementation:** none (`grep prometheus|otel|statsd` → 0).
* **Recommended solution:** optional module `metrics` (extra `[metrics]` → `prometheus-client`), request counter/histogram
  by route template and status, pool size/in-use gauge, queue depth, scheduler lag, rate-limit rejections, cache hits.
  `/metrics` off by default, protected by allow-list/token. A tiny `MetricsRegistry` contract so providers can publish
  without importing the library.
* **Risk level:** Medium. **Dependencies:** MF-02, PERF-04/05. **Phase:** 4.

### MF-04 — E-mail verification and password reset
* **Current implementation:** none (`grep email_verif|password_reset` → 0 files). Mail channel, queue and templates
  exist (`notifications/`, `queue/`).
* **Gap:** Accounts can be registered with any address; a forgotten password has no recovery path (the only reset is an
  admin overwriting it — and see SEC-01).
* **Recommended solution:** optional `auth` sub-features: single-use token table (hashed, 30-minute expiry), generic
  responses, rate limited, queued notification, session revocation on reset (SEC-04). Off by default so existing
  projects are unaffected.
* **Risk level:** Medium. **Dependencies:** SEC-04, SEC-05, SEC-06, notifications + queue modules. **Phase:** 3.

### MF-05 — Project-owned migrations
* **Current implementation:** bundled migrations only; projects cannot migrate their own models (DB-01).
* **Recommended solution:** generate `<project>/migrations/` (own `env.py`, `script.py.mako`, `versions/`), configured
  from `[tool.fastapi-modular]` in the project's `pyproject.toml`; `version_locations` = bundled dirs + project dir;
  `make:migration`, `migrate`, `migrate:status`, `rollback` pick it up. Add a `MetaData(naming_convention=…)` default.
* **Risk level:** High. **Dependencies:** project layout detection (exists). **Phase:** 3.

### MF-06 — User model and claims provider
* **Current implementation:** fixed `User`, integer `sub`, fixed claims (ARC-07).
* **Recommended solution:** a small `AuthUserProvider` protocol (`get_by_id`, `get_by_email`, `claims_for(user)`) bound in
  the container; the default is today's implementation. No behavioural change for existing projects.
* **Risk level:** Medium. **Dependencies:** ARC-04. **Phase:** 4.

### MF-07 — Permission / policy layer
* **Current implementation:** role-name checks only (SEC-17).
* **Recommended solution:** `permissions` registry (`"users.update"` → allowed roles or a callable `(user, resource) → bool`),
  `Depends(authorize("users.update", loader))`, ranking helper (`outranks(a, b)`) used to fix SEC-01. Keep it
  function-based — no Gate/Policy class hierarchy.
* **Risk level:** Medium. **Dependencies:** SEC-01. **Phase:** 3.

### MF-08 — Factories and seeders
* **Current implementation:** `testing/authentication.py:88-117` `create_user` helper; roles seeded by migration 0004.
* **Recommended solution:** `make:factory` / `make:seeder`, `db:seed` command, a `Factory` base (about 60 lines) in
  `testing/`.
* **Risk level:** Low. **Dependencies:** MF-05. **Phase:** 6.

### MF-09 — Named database connections
* **Current implementation:** one engine/session per app (DB-05).
* **Recommendation:** **decide before building.** Real-world validation (Phase 8) should show whether any target
  application needs replicas or a second database. If yes: `DATABASES` mapping, `Session` by name, Alembic target
  selection. If no, document the limitation instead — this is the most expensive item on the list.
* **Risk level:** Medium. **Dependencies:** MF-05. **Phase:** 6 (decision gate).

### MF-10 — Docker and process-manager assets
* **Current implementation:** none (DEP-01).
* **Recommended solution:** `Dockerfile` (multi-stage, non-root, `HEALTHCHECK` on `/health/live`), `docker-compose.yml`
  (web, queue worker, scheduler, PostgreSQL, Redis), `.dockerignore`, systemd units, Kubernetes example; generated by
  `create:project --with-docker`, and shipped as docs for the framework itself. Choose **one** documented server
  command (uvicorn with workers, or gunicorn + uvicorn worker) after the Phase 6 measurements.
* **Risk level:** High. **Dependencies:** MF-02, MF-13. **Phase:** 5.

### MF-11 — Session management and token pruning
* **Current implementation:** per-token revocation only (SEC-04, SEC-13).
* **Recommended solution:** `POST /auth/logout-all`, `GET /auth/sessions`, revoke-all on credential change,
  `auth:prune-tokens` command + optional scheduler task, per-user session cap.
* **Risk level:** Medium. **Dependencies:** SEC-04. **Phase:** 3.

### MF-12 — JWT key rotation and audience
* **Current implementation:** single secret, no `kid`/`iss`/`aud` (SEC-08).
* **Recommended solution:** `JWT_SECRET_KEY_FALLBACKS`, `kid` header, `JWT_ISSUER`, `JWT_AUDIENCE`; HKDF sub-keys for
  storage signing and rate-limit hashing; `KeyResolver` uses the one decoder.
* **Risk level:** Medium. **Dependencies:** SEC-02. **Phase:** 3.

### MF-13 — Trusted-proxy, allowed-host and body-limit middleware
* **Current implementation:** limiter-local proxy logic only (SEC-10, SEC-11).
* **Recommended solution:** `TRUSTED_PROXIES`, `ALLOWED_HOSTS`, `MAX_REQUEST_BODY_BYTES`; one ASGI middleware sets
  client IP and scheme in `scope`; log and limiter read from there.
* **Risk level:** Medium. **Dependencies:** DEP-02, OBS-04. **Phase:** 5.

### MF-14 — Debug commands
* **Current implementation:** none of `routes:list`, `about`, `config:show`, `shell` exists.
* **Recommended solution:** four small commands, all secret-free; `shell` preloads app, settings and a session.
* **Risk level:** Low. **Dependencies:** none. **Phase:** 4.

### MF-15 — Unit of work
* **Current implementation:** repositories commit themselves (DB-03).
* **Recommended solution:** `with unit_of_work(session): …` helper and a documented "services own transactions" rule;
  keep `commit=` parameters working.
* **Risk level:** Medium. **Dependencies:** none. **Phase:** 4.

### MF-16 — Secret files and generated settings reference
* **Current implementation:** `.env` and environment only (DEP-04); settings documented by hand (95 fields).
* **Recommended solution:** `SECRETS_DIR` support, `config:show --masked`, a generated `docs/settings.md` produced from
  `Settings` and verified by a test so it cannot drift.
* **Risk level:** Medium. **Dependencies:** none. **Phase:** 5 (secrets) / 7 (reference).

### MF-17 — Error reporting and tracing hooks
* **Current implementation:** none (OBS-03).
* **Recommended solution:** `ErrorReporter` contract (no-op default), Sentry adapter as optional extra, `traceparent`
  parse/emit, correlation ID stored in job envelopes and restored by the worker.
* **Risk level:** Medium. **Dependencies:** MF-03. **Phase:** 4.

### MF-18 — CI pipeline, typing and lint
* **Current implementation:** none (DX-01, DX-02).
* **Recommended solution:** `py.typed`, ruff + mypy configuration, GitHub Actions matrix (3.12/3.13/3.14), PostgreSQL +
  Redis service containers, `pip-audit`, build + `twine check` + `verify_packaging.py`. No publishing job.
* **Risk level:** Medium. **Dependencies:** none. **Phase:** 7.

### MF-19 — Multi-factor authentication
* **Verdict:** valuable, but a large surface (secret storage, recovery codes, rate limiting of the second factor). Build
  only after MF-04 and MF-11 are stable and after Phase 8 shows demand. **Phase:** post-Step 9.

### MF-20 — Pagination helpers
* **Current implementation:** `skip/limit` query parameters per route (`api/routes/users.py:44-51`), no total count, no
  stable ordering (DB-06).
* **Recommended solution:** a `Page[T]` response model and `paginate(select, session, params)` with deterministic ordering
  and optional keyset mode.
* **Risk level:** Low. **Dependencies:** none. **Phase:** 6.

---

## 3. Considered and deliberately **not** recommended

| Feature | From | Why not (for this framework) |
|---|---|---|
| Admin panel / CRUD UI | Django | A UI product, not a framework concern; out of scope for an API framework |
| Horizon / Telescope / Pulse dashboards | Laravel | Same; metrics (MF-03) cover the operational need with standard tooling |
| Server-side sessions / cookies framework | Django | The framework is token-based; adding a second session model doubles the security surface |
| Async SQLAlchemy layer | FastAPI ecosystem | Not justified until Phase 6 measurements show the sync thread-pool model failing a real workload |
| Model mixins (soft delete, UUID, timestamps) | Django/Laravel | Easy to write per project; add only if two or more Phase 8 apps ask for the same one |
| Full Gate/Policy class system | Laravel | A permission registry (MF-07) gives the benefit without the ceremony |
| Config caching / Octane-style app servers | Laravel | Python start-up is already 0.6 s (measured); no benefit |
| Plugin marketplace / package discovery | — | The module registry and `FRAMEWORK_PROVIDER_FACTORY` already provide the extension seam |
| GraphQL, WebSocket framework | — | Orthogonal; FastAPI/Starlette already provide them |
| Built-in feature flags | — | Use an external service; provide the hook point only (provider startup, ARC-02) |

## 4. Documentation drift found while checking for missing features

* README claims "production startup fails if the JWT secret is a placeholder" (`README.md:163`) — true only when
  `ENVIRONMENT=production` (SEC-02).
* `core/config.py:54, 83` and `framework/middleware.py:24` still refer to the removed `app/…` namespace (ARC-06).
* `CHANGELOG.md` and `docs/architecture/*` were not compared line by line with the code in this phase; drift there is unknown.
