# PRODUCTION_READINESS_AUDIT.md — STEP 9, Phase 1

**Audit only. No source, test or configuration file was modified.** Date: 2026-12-18. Subject: `fastapi-modular-framework`
1.0.0 (`src/fastapi_modular_framework`, ~25,300 lines of Python excluding templates, 2,108 passing tests, 14 skipped).
Security findings are in `SECURITY_AUDIT.md` (IDs `SEC-nn`); missing capabilities in `MISSING_FEATURES.md` (`MF-nn`);
the plan in `STEP_9_ROADMAP.md`. This file holds the remaining findings (IDs `ARC-`, `DB-`, `PERF-`, `OBS-`, `DX-`,
`DEP-`).

## 1. Verdict

| Area | Rating | One-line reason |
|---|---|---|
| Architecture | **Good** | Real DI container, two-phase providers, module registry, per-app state; a few global/import-time leftovers |
| Security | **Not ready** | One Critical (SEC-01) and three High findings; fixable without redesign |
| Database | **Partly ready** | Sound engine/session lifecycle; generated projects cannot migrate their own models (DB-01) |
| Performance | **Unverified** | Cheap startup (measured); no load tests, no benchmarks, sync stack with a small fixed pool |
| Observability | **Not ready** | Good logs + request IDs; no metrics, no readiness probe, no error-monitoring hook |
| Developer experience | **Good** | Rich CLI, generators, test utilities; no CI, no lint/type config, no `py.typed` |
| Deployment | **Not ready** | No Docker, no server/proxy guidance, no deployment check |

**Overall: not production-ready as shipped.** It is a well-structured framework whose gaps are concentrated in
(1) authorization/credential lifecycle defaults, (2) operational tooling (health, metrics, container, proxy), and
(3) the project-owned-model migration story. None of them requires redesigning the architecture.

Risk scale: **Critical** = exploitable now with serious impact; **High** = blocks a production launch; **Medium** = should be
fixed before scale/regulated use; **Low** = polish.

## 2. Method and measurements

Source was read directly; claims quote file and line. Numbers below were measured on this machine
(Python 3.14.4, Linux 7.0, in-process, `ENVIRONMENT=testing`, SQLite in memory). They are indicative, not benchmarks.

| Metric | Result | How measured |
|---|---|---|
| `import fastapi_modular_framework.core.config` | 210–221 ms | 3 cold runs, `time.perf_counter` |
| `import …core.application` (adds FastAPI, routing) | ~190 ms more; 387 ms cumulative by `-X importtime` | `python -X importtime` |
| of which `fastapi` itself | 272 ms | same |
| `create_application()` (core+database+auth providers) | 236–271 ms | 3 runs |
| Resident memory after boot | 73–74 MB, 688 modules loaded | `resource.getrusage` |
| `GET /api/v1/health` latency, in-process `TestClient` | p50 1.36 ms, p95 2.96 ms (200 requests) | not a network benchmark |
| One Argon2id hash (library defaults: t=3, m=64 MiB, p=4) | 89.9 ms mean | 5 hashes |
| Failed login, existing vs unknown e-mail | 96.9 ms vs 10.2 ms median | PoC P3 |

Not measured (and therefore **unknown**): throughput under concurrent load, PostgreSQL behaviour, Redis behaviour,
queue throughput, memory growth over time, behaviour with several uvicorn workers.

---

## 3. Architecture

### ARC-01 — Strengths (no gap)
* **DI container** with singleton/transient/scoped lifetimes, circular-dependency detection and thread-safe resolution
  (`framework/container.py:1-50`). Scoped services are closed with the request scope.
* **Two-phase providers**: `register_all()` then `boot_all()`, shutdown in reverse order with per-provider error
  isolation (`framework/provider.py:86-116`). Duplicate providers are rejected (`:69-79`).
* **Module registry and activation plan** resolved before anything is imported (`core/application.py:52-57`); unknown or
  inconsistent modules fail fast. Disabled modules import nothing (verified: `core/middleware.py:65-69`,
  `providers/rate_limit.py:64-65`).
* **Per-application state**: engine, session factory, cache, limiter are built from the app's own settings and live in its
  container, so several apps can coexist in one process (`database/session.py:1-7`, `providers/database.py:1-10`).
  `testing/application.py:42-98` builds isolated apps on this property.
* **Pure-ASGI middleware** (no `BaseHTTPMiddleware`), so context variables propagate (`framework/middleware.py:1-8`).

### ARC-02 — Provider boot is eager; the lifespan has no startup phase
* **Risk:** Medium · **Phase:** 4
* **Current implementation:** `create_application()` runs `register_all()`/`boot_all()` synchronously at construction
  (`core/application.py:85-89`). The lifespan only yields and then shuts down (`:63-67`).
* **Gap:** A provider cannot perform async startup work (warm a pool, verify a connection, load a feature flag) and
  readiness cannot be tied to "all providers started". `registry.shutdown_all(); container.close()` is not wrapped in
  `try/finally`, so an unexpected error in `shutdown_all` would skip `container.close()` (individual provider errors
  are already caught, `framework/provider.py:112-116`).
* **Recommended solution:** Add optional `async def startup()`/`shutdown_async()` hooks driven from the lifespan; record
  per-provider status for the readiness endpoint (OBS-02); wrap shutdown in `try/finally`.
* **Dependencies:** OBS-02. 

### ARC-03 — Import-time globals
* **Risk:** Medium · **Phase:** 4
* **Evidence:** `core/config.py:679` `settings = get_settings()` runs at import (reads `.env`, validates 95 fields — about
  55 ms of the 387 ms import time); `main.py` / `src/.../main.py` builds the app at import; `core/security.py:29-31`
  looks up `settings` through `globals()` at call time to keep the legacy API alive.
* **Gap:** Importing any framework module can fail because of environment state (`.env`, `ENVIRONMENT`), and tests/CLIs
  must monkeypatch module globals. Multi-app support works because every layer also accepts explicit settings — the
  globals are compatibility leftovers, not the main path.
* **Recommended solution:** Deprecate the module-level `settings` (PEP 562 lazy `__getattr__`), keep `get_settings()`;
  have remaining internal call sites take settings explicitly. Do **not** remove the name in 1.x.
* **Dependencies:** none (semver: deprecation only).

### ARC-04 — Built-in routes bypass the container
* **Risk:** Medium · **Phase:** 4
* **Evidence:** `controllers/auth_controller.py:29-36` builds `AuthService(UserRepository(db), …)` by hand;
  `api/routes/roles.py:31, 48` constructs `RoleService(RoleRepository(db), …)` inline; `controllers/user_controller.py:19-21`
  likewise.
* **Gap:** The DI container exists but the shipped auth/users/roles stack ignores it, so a project cannot substitute
  `AuthService`, add a password-policy service or inject a clock without re-writing controllers or monkeypatching. This
  also makes SEC-01-style rules harder to centralise.
* **Recommended solution:** Register `AuthService`, `UserService`, `RoleService` as scoped bindings in
  `AuthenticationServiceProvider` and resolve them with `Depends(inject(...))` (the helper already exists,
  `framework/integration.py`, used by `database/session.py:43`).
* **Dependencies:** SEC-17 (policy layer).

### ARC-05 — Two configuration modes
* **Risk:** Low · **Phase:** 7
* **Evidence:** `core/config.py:49-55` (legacy `*_ENABLED` flags vs `FRAMEWORK_MODULES`), `:531-553`,
  `core/config.py:671-675`.
* **Gap:** Every behaviour has to be reasoned about twice. Fine for 1.0 compatibility; becomes a cost as features grow.
* **Recommended solution:** Announce deprecation of legacy mode in 1.x docs, remove in 2.0.

### ARC-06 — Stale `app` naming
* **Risk:** Low · **Phase:** 7
* **Evidence:** `core/config.py:54, 83` comments cite `app/framework/modules/project.py`, `app/events/dispatcher.py`;
  `framework/middleware.py:24` logger name `"app.request"`; `framework/logging.py:21` marker `_app_framework_handler`;
  README still describes `app/…` paths (a banner at its top says they moved).
* **Gap:** Misleading documentation; the logger name is user-visible in every log line and in log-level configuration.
* **Recommended solution:** Rename the logger to `fastapi_modular_framework.request` (note the config key for anyone who
  filters on `app.request`); fix comments; split the 900-line README.

### ARC-07 — Extensibility limits
* **Risk:** Medium · **Phase:** 3–4
* **Evidence:** `models/user.py:21-65` is the only user model; `dependencies/auth.py:43-45` assumes integer `sub` and the
  `User` class; `core/security.py` JWT claims are fixed.
* **Gap:** Projects cannot swap the user model, add custom claims, or use UUID identifiers without forking. Providers
  *are* replaceable per project (`FRAMEWORK_PROVIDER_FACTORY`, `core/application.py:47-51`), which is the right seam.
* **Recommended solution:** Define a `UserProvider`/`TokenClaims` contract that the auth dependencies use; keep the
  current implementation as the default. See MF-06.

---

## 4. Database

### DB-01 — Generated projects cannot migrate their own models
* **Risk:** **High** · **Phase:** 3
* **Current implementation:** The installed framework ships Alembic with its own `migrations/env.py`; the project template
  tells users to define models on the framework `Base`.
* **Evidence:**
  * `migrations/env.py:7-11` imports only framework models (`models`, `queue.models`, `scheduler.models`,
    `notifications.models`).
  * `cli/services/migrations.py:54-56` points `script_location` at the framework package.
  * `cli/templates/project/modules/database/summary.md.tpl:9` states that tables of the project "are not discovered and
    `make:migration` is refused here".
  * `cli/templates/project/modules/database/models_init.py.tpl:18-20` repeats that `make:migration` cannot see them.
* **Identified gap:** In an installed project (the intended real-world use) a developer can define a model but cannot
  autogenerate, store or run a migration for it through the framework's CLI. The first real project hits this
  immediately; it is the single largest functional gap for "real-world validation".
* **Recommended solution:** Generate a project-owned `migrations/` (own `env.py` that imports `<package>.models`, uses the
  project's settings factory, and lists the framework's bundled version directories in `version_locations` so framework
  tables migrate first). Make `make:migration`/`migrate` use the project's script location when present. Keep the
  bundled migration revision IDs untouched.
* **Dependencies:** project layout detection (exists, `cli/utils/paths.py`); DB-04 rules.

### DB-02 — Connection pool is hard-coded and tiny
* **Risk:** Medium · **Phase:** 3
* **Evidence:** `database/session.py:27-29` — `pool_pre_ping=True`; for PostgreSQL only `pool_size=5, max_overflow=10`;
  no `pool_timeout`, `pool_recycle`, `connect_args`, statement timeout or `application_name`. No `DATABASE_POOL_*`
  setting exists (`core/config.py:65-70`).
* **Gap:** All endpoints are sync `def`, so FastAPI runs them in AnyIO's default thread limiter (40 threads). With a
  15-connection ceiling per process, 25+ concurrent requests wait on the pool (SQLAlchemy default `pool_timeout` 30 s)
  and then fail with a 500 through the generic database handler. Pool size cannot be tuned per deployment, nor
  recycled behind proxies that drop idle connections (`pool_pre_ping` helps only partly).
* **Recommended solution:** `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_POOL_TIMEOUT`, `DATABASE_POOL_RECYCLE`,
  `DATABASE_CONNECT_TIMEOUT`, `DATABASE_STATEMENT_TIMEOUT_MS`; document the "threads ≤ pool + overflow" rule and the
  workers × pool arithmetic against PostgreSQL `max_connections`. (I did not run PostgreSQL; no server is available.)
* **Dependencies:** PERF-01, DEP-03.

### DB-03 — Transaction management is per-repository and ad hoc
* **Risk:** Medium · **Phase:** 4
* **Evidence:** `repositories/user_repository.py:43-48, 77-78, 90-91` — each method commits unless called with
  `commit=False`; `services/auth_service.py:61-98` composes three repositories by passing `commit=False` and committing
  manually; `database/session.py:50-55` rolls back only on `SQLAlchemyError` (other exceptions rely on `Session.close()`).
* **Gap:** There is no unit-of-work or `transaction()` helper, so multi-step business operations written by projects will
  copy the `commit=False` pattern and eventually leave partial commits. `get_db` never commits, so correctness depends
  on every repository remembering to.
* **Recommended solution:** A `Session`-scoped `unit_of_work()` context manager (commit on success, roll back on any
  exception) and a documented rule: services own transactions, repositories never commit. Keep the current `commit`
  parameters as compatibility shims.

### DB-04 — Migration safety
* **Risk:** Medium · **Phase:** 3
* **Evidence:** `migrations/env.py:57-95` — no `compare_type`, no `transaction_per_migration`, no advisory lock, no
  `lock_timeout`; `migrations/versions/0003_hash_existing_plaintext_passwords.py:77-95` — offline (`--sql`) mode
  unsupported, `downgrade()` raises `NotImplementedError`; `cli/commands/migrate_reset.py:41-42` blocks reset in
  production (good); `testing/database.py:177` provides `check_migrations`.
* **Gap:** Two replicas starting `migrate` at once will race (Alembic's version-table update is the only guard).
  Autogenerate will not detect column type changes. A SQL script for DBA review cannot be generated for the full chain
  because of 0003. Downgrades are not exercised against PostgreSQL in tests (no server).
* **Recommended solution:** `pg_advisory_lock` around the upgrade for PostgreSQL; `compare_type=True`; a documented
  "expand → migrate → contract" policy; a CI job that runs `upgrade head` + `downgrade base` + `upgrade head` on real
  PostgreSQL; `migrate --check` (exit non-zero when pending) for deploy gates.
* **Dependencies:** DEP-05 (CI).

### DB-05 — Multiple databases
* **Risk:** Medium (feature gap) · **Phase:** 6
* **Evidence:** `providers/database.py:25-30` binds exactly one `Engine`, one `sessionmaker`, one `Session`; `core/config.py:65-70`
  has one set of `DATABASE_*` settings; Alembic has one target.
* **Gap:** Multiple apps in one process can use different databases (verified by design), but one app cannot talk to two
  databases (read replica, analytics DB, per-tenant DB).
* **Recommended solution:** Named connections (`DATABASES={"default": …, "replica": …}`), `Session` resolved by name,
  optional read/write routing helper. Decide in Phase 6 whether this is wanted at all — see MF-09.

### DB-06 — Query efficiency
* **Risk:** Medium · **Phase:** 3
* **Evidence:**
  * `dependencies/auth.py:47` + `models/user.py:55-60` (`lazy="selectin"`): every authenticated request runs 2 SELECTs
    (user, then roles) before the handler starts.
  * `repositories/user_repository.py:67-70` — `get_all` has **no `ORDER BY`**, so `skip/limit` pagination is
    non-deterministic on PostgreSQL (the roles repository does order, `role_repository.py:24`).
  * `api/routes/users.py:44-51` — offset pagination, no total count.
  * Queue claim: `queue/drivers/database.py:131-139` issues a crash-recovery `UPDATE` on **every** `reserve()` call, even
    when the queue is idle (one write per worker per poll, default every 3 s).
* **Gap:** None is a bug; all are cheap to fix and matter under load or with large user tables.
* **Recommended solution:** Cache the role names in the access token claims or a short-TTL cache; deterministic ordering;
  keyset pagination helper; run crash recovery on an interval, not on every poll.

### DB-07 — Custom model support
* **Risk:** Medium · **Phase:** 3 (see DB-01)
* **Evidence:** `cli/templates/model.py.tpl` generates models on `Base`; `database/base.py` is a plain declarative base.
* **Gap:** Beyond DB-01, there are no model mixins (timestamps, soft delete, UUID keys) and the `User` model cannot be
  extended (ARC-07).
* **Recommended solution:** Provide `TimestampMixin`, `SoftDeleteMixin` as small opt-in classes; lazily — only if a real
  project needs them (see MISSING_FEATURES §3, "reject for now").

---

## 5. Performance

### PERF-01 — Sync endpoints + sync SQLAlchemy
* **Risk:** Medium · **Phase:** 6
* **Evidence:** every route in `api/routes/*.py` is `def`; `database/session.py` uses `create_engine` (sync); no async
  engine anywhere (`grep create_async_engine|AsyncSession src` → 0).
* **Assessment:** This is a legitimate, simple model: FastAPI runs `def` endpoints in a thread pool, so the event loop
  is never blocked by the database. Its costs are thread count and pool size (DB-02) and no cancellation on client
  disconnect. Async compatibility is **partial but safe**: async endpoints and listeners are supported (events
  dispatcher, `events/dispatcher.py:1-45`), sync work is moved to threads (`framework/threads.py`,
  `rate_limiting/manager.py:87` `asyncio.to_thread`).
* **Gap:** Projects that want an async stack get no framework support, and the rate limiter pays a thread hop per request
  even with the in-memory driver.
* **Recommended solution:** Do not add an async ORM layer now. Phase 6: measure; if justified, make the memory limiter
  call inline (it never blocks), keep `to_thread` only for Redis.

### PERF-02 — Password hashing is CPU-bound and unthrottled
* **Risk:** Medium · **Phase:** 2
* **Evidence:** measured 89.9 ms per hash; `api/routes/auth.py:35-56` `def` handlers run it in the thread pool; see
  SEC-03.
* **Gap:** ~11 hashes/s/core; at 64 MiB each, 40 concurrent threads can allocate ~2.5 GiB transiently. Without rate
  limiting this is a cheap resource-exhaustion path.
* **Recommended solution:** Rate limits (SEC-03), a bounded semaphore around hashing, configurable Argon2 parameters.

### PERF-03 — In-process memory drivers are per-worker
* **Risk:** Medium · **Phase:** 5
* **Evidence:** `cache/drivers/memory_driver.py:1-12` ("Not shared across processes/workers"); rate-limit default driver
  `memory` (`core/config.py:153`); scheduler lock driver `memory` allowed (`core/config.py:27`).
* **Gap:** With `workers > 1` caches diverge, rate limits multiply by the worker count, and a `memory` scheduler lock
  allows duplicate runs. The code is honest about it in docstrings; nothing at startup warns.
* **Recommended solution:** Startup warning (and deployment-check failure) when a memory driver is active and the
  process is run with several workers or `ENVIRONMENT=production`.

### PERF-04 — Cache
* **Risk:** Low · **Phase:** 6
* **Evidence:** memory driver is bounded (10,000 items, LRU-ish by write order, lazy expiry —
  `cache/drivers/memory_driver.py:44-60`), uses one `RLock`; docs state remember()/callbacks are **not atomic across
  processes** (README line 562). No stampede protection, no tag invalidation, no cache hit/miss metrics.
* **Recommended solution:** Hit/miss counters (feeds OBS-01); optional single-flight per key inside a process.

### PERF-05 — Background jobs
* **Risk:** Low · **Phase:** 6
* **Assessment (positive):** database queue uses `SELECT … FOR UPDATE SKIP LOCKED` leases with crash recovery
  (`queue/drivers/database.py:128-172`), attempt counting, a max-attempts guard, graceful SIGTERM/SIGINT stop and a Redis
  driver. Sync handlers run in daemon threads and cannot be killed on timeout; the worker restarts instead
  (`queue/worker.py:24-28`, `framework/threads.py:10-37`).
* **Gaps:** no job uniqueness/de-duplication, no batches/chains, no per-queue metrics, no failed-job retention policy,
  no throughput measurement. `SKIP LOCKED` is not supported by SQLite, so the database queue is a PostgreSQL feature in
  practice (SQLite tests exercise a fallback path — not verified here).

### PERF-06 — Memory and startup
* **Risk:** Low
* **Assessment:** 74 MB resident and ~0.6 s from process start to ready (import 0.39 s + `create_application` 0.24 s) for
  core+database+auth is good. Optional modules are imported lazily (`core/middleware.py:66`, `core/config.py:388`). No
  action required; add a regression guard in CI (`python -X importtime` budget) in Phase 7.

### PERF-07 — No performance tests
* **Risk:** Medium · **Phase:** 6
* **Evidence:** `ls tests` shows 40 files; none is a load, soak or benchmark test.
* **Recommended solution:** A reproducible `tools/benchmark.py` (locust/wrk/hey against a Dockerised stack) and published
  baseline numbers.

---

## 6. Observability

### OBS-01 — No metrics
* **Risk:** Medium · **Phase:** 4
* **Evidence:** `grep -rIil "prometheus|opentelemetry|otel|statsd"` over `src`, `docs`, `tests` → 0 files.
* **Gap:** No request rate/latency/error counters, no pool, queue, scheduler or rate-limit metrics. Latency exists only as
  an `X-Process-Time` header and a log line (`framework/middleware.py:57-95`).
* **Recommended solution:** Optional `metrics` module: ASGI middleware + `/metrics` (Prometheus text format, optional
  dependency `prometheus-client`), a small `Metrics` contract so providers (queue, cache, limiter, DB pool) can register
  gauges. Disabled by default; protected by a network allow-list or token.

### OBS-02 — Health is liveness only
* **Risk:** **High** · **Phase:** 4
* **Evidence:** `controllers/health_controller.py:4-10` returns a constant; `api/routes/health.py:10-19`; the rate limiter
  excludes `/health` from limiting (`core/config.py:492`). The richer `fastapi-modular health` CLI exists
  (`cli/services/health.py`) but is not reachable over HTTP.
* **Gap:** An orchestrator (Kubernetes, ECS, a load balancer) cannot distinguish "process is up" from "can serve
  traffic". After a database or Redis outage the pod keeps reporting healthy; a rolling deploy cannot wait for the
  database or pending migrations.
* **Recommended solution:** `/health/live` (static), `/health/ready` (database `SELECT 1` with timeout, Redis ping when
  used, provider startup status, optional "migrations at head"), JSON body without internals, short per-check timeouts,
  cached for ~1–2 s. Keep `/health` as an alias of live for compatibility.
* **Dependencies:** ARC-02.

### OBS-03 — Error monitoring and tracing
* **Risk:** Medium · **Phase:** 4
* **Evidence:** `grep -i sentry|traceparent` → 0; request IDs exist and are generated/validated
  (`framework/middleware.py:27-54`) but are not carried into queued jobs (`grep request_id src/.../queue src/.../scheduler`
  → no match) or outbound calls.
* **Gap:** No hook to forward unhandled exceptions to Sentry/Rollbar; no W3C `traceparent` handling; a request that
  enqueues a job cannot be correlated with the job's logs.
* **Recommended solution:** An `ErrorReporter` contract with a no-op default and a Sentry adapter as an optional extra;
  accept/emit `traceparent`; store the correlation ID in the job envelope and restore it in the worker.

### OBS-04 — Structured logging is good, but narrow
* **Risk:** Low–Medium · **Phase:** 4
* **Evidence:** `framework/logging.py:99-119` — JSON lines with timestamp, level, logger, message, request_id and only four
  extra keys (`_EXTRA_KEYS = method, path, status_code, duration_ms`); any other `extra=` field is dropped silently.
  The access log (`framework/middleware.py:83-95`) lacks client IP, user ID, response size, user agent; it logs every
  request including `/health` at INFO.
* **Gap:** Hard to build dashboards/alerts or investigate abuse (no client IP, SEC-10). No service/environment/version
  fields for multi-service aggregation.
* **Recommended solution:** Static context fields (service, environment, version), pass through `extra` keys by
  allow-list setting, optional client IP, exclude health from the access log, rename the logger (ARC-06).

### OBS-05 — Strengths
Request IDs (validated inbound IDs, response header, error envelope, log field), redaction of secrets in messages and
tracebacks, one error envelope, uvicorn logs routed through the same handler. No action.

---

## 7. Developer experience

### DX-01 — Types and static analysis
* **Risk:** Medium · **Phase:** 7
* **Evidence:** `pyproject.toml` has no `[tool.mypy]`/`[tool.ruff]`; `src/fastapi_modular_framework/py.typed` does not
  exist; 46 `# type: ignore` comments in `src`; no `mypy`/`ruff` in the venv.
* **Gap:** Consumers' type checkers treat the package as untyped; there is no automated lint/type gate.
* **Recommended solution:** Add `py.typed`, a `ruff` + `mypy` config, fix or justify the 46 ignores, run both in CI.

### DX-02 — No CI
* **Risk:** Medium · **Phase:** 7
* **Evidence:** `.github/` contains only `modernize/.runtime/agent-hooks/*` (tooling files, not workflows). No `tox`,
  `noxfile`, pre-commit config.
* **Gap:** The 2,108 tests and the five-scenario `tools/verify_packaging.py` run only by hand, on one interpreter
  (3.14.4). The package declares support for 3.12–3.14; 3.12 and 3.13 were never executed in this audit (the earlier
  phases only syntax-checked 3.12). A full local run takes ~9 minutes.
* **Recommended solution:** GitHub Actions: lint → type → tests (3.12/3.13/3.14, SQLite) → PostgreSQL + Redis integration
  job → build + `twine check` → `verify_packaging.py`. Speed up with `pytest-xdist` after confirming isolation.

### DX-03 — Repository hygiene
* **Risk:** Medium · **Phase:** 7
* **Evidence:** no `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, no code of conduct; `pyproject.toml` has no `license` field.
* **Gap:** Without a license nobody else may legally use the package; without `SECURITY.md` there is no disclosure
  channel. The license choice belongs to the project owner (open question, see roadmap).

### DX-04 — Documentation
* **Risk:** Low–Medium · **Phase:** 7
* **Evidence:** `README.md` is one very long file with stale `app/` paths (ARC-06); `docs/` has ten guides plus an
  `architecture/` folder of design notes; no operations/runbook guide, no upgrade guide, no API reference.
* **Recommended solution:** Split the README into guides; add *Deployment*, *Operations*, *Security hardening*, *Upgrading*;
  generate a settings reference from the `Settings` model (95 fields) so docs cannot drift.

### DX-05 — CLI, generators, scaffolding, testing utilities (strengths)
* 44 CLI commands (verified with `python manage.py list`), generators for model/repository/service/controller/job/event/listener/middleware/
  provider/notification/CRUD, a project generator with module selection, `health`, `migrate*`, `queue:*`, `schedule:*`.
* `src/.../testing/` provides isolated test apps, in-memory database, token/user helpers, fakes for queue, storage,
  notifications and rate limiter. This is a real strength compared with most FastAPI starters.

### DX-06 — Debugging experience
* **Risk:** Low · **Phase:** 4
* **Evidence:** `python manage.py list` shows 44 commands and none of `routes:list`, `config:show`/`about`, `shell`/`tinker`, `module:list`
  (`cli/commands/general.py` lists commands and shows the version only). Errors carry request IDs; 500s are generic by design.
* **Recommended solution:** `routes:list`, `about` (versions, active modules, drivers, environment; no secrets),
  `config:check` (see MF-01), `shell` (preloaded app/session). These are small and match Laravel/Django habits.

---

## 8. Deployment

### DEP-01 — No container or process-manager assets
* **Risk:** **High** · **Phase:** 5
* **Evidence:** no `Dockerfile`, `docker-compose*`, `.dockerignore`, systemd unit, Kubernetes manifest, gunicorn config or
  Procfile in the repository; the project template directory (`cli/templates/project/`) generates none; `grep -rIil
  "dockerfile|docker|gunicorn" src docs tests README.md` → 0 files.
* **Gap:** Every adopter must invent the production recipe (server, workers, user, health check, migration step, queue
  worker and scheduler processes). That is where most mistakes (memory drivers with many workers, root user, no graceful
  stop) are made.
* **Recommended solution:** Generated `Dockerfile` (multi-stage, non-root, `uvicorn`/`gunicorn -k uvicorn_worker`
  according to a documented choice), `docker-compose.yml` (app, worker, scheduler, PostgreSQL, Redis), `.dockerignore`,
  sample systemd units, a Kubernetes example, all optional via `create:project --with-docker`.
* **Dependencies:** OBS-02 (probe endpoints), DEP-04.

### DEP-02 — Reverse-proxy compatibility
* **Risk:** Medium · **Phase:** 5
* **Evidence:** see SEC-10 — no proxy-header, trusted-host or HTTPS-redirect handling outside the limiter;
  `framework/middleware.py:105-115` enables HSTS in production regardless of whether TLS is actually in front.
* **Recommended solution:** Single trusted-proxy middleware, `ALLOWED_HOSTS`, `docs/deployment.md` with nginx/Traefik/ALB
  snippets, and a note that `--proxy-headers --forwarded-allow-ips` must be set on the server.

### DEP-03 — Graceful shutdown
* **Risk:** Low–Medium · **Phase:** 5
* **Evidence (positive):** lifespan shutdown closes providers in reverse order and disposes engines
  (`core/application.py:63-67`, `providers/database.py:31-35`); queue worker and scheduler handle SIGTERM/SIGINT and finish
  the current unit of work (`cli/commands/queue_work.py:19-34`, `queue/worker.py:113-123`).
* **Gaps:** no documented `--timeout-graceful-shutdown`/`terminationGracePeriodSeconds` guidance; in-flight sync threads
  of the web app are not tracked by the framework; no "draining" state to fail readiness before the server stops
  accepting connections.
* **Recommended solution:** Document the shutdown order; add a draining flag read by `/health/ready` (OBS-02).

### DEP-04 — Environment configuration
* **Risk:** Medium · **Phase:** 5
* **Evidence:** `core/config.py:650-656` loads `.env` then `.env.<ENVIRONMENT>` from the **current directory**;
  `core/config.py:172-177`. Secrets come only from environment variables or those files.
* **Gap:** No `*_FILE` convention for Docker/Kubernetes secrets mounted as files; working-directory dependence surprises
  process managers; no single command that prints the *effective* configuration with secrets masked.
* **Recommended solution:** `SECRETS_DIR` (pydantic-settings supports it) or `<NAME>_FILE`; `config:show --masked`;
  document 12-factor precedence.

### DEP-05 — CI/CD compatibility
* **Risk:** Medium · **Phase:** 5/7
* **Evidence (positive):** `health` CLI is read-only with meaningful exit codes (README line 467); `migrate` is scriptable;
  `tools/verify_packaging.py` builds and installs in clean venvs.
* **Gaps:** no `migrate --check`/`--pretend`, no machine-readable (`--json`) output for health, no published CI
  templates, no release automation (and publishing is intentionally out of scope).

---

## 9. Comparative analysis

Features are listed only where they **make sense for a modular FastAPI framework**. "Adopt" = worth building;
"Adapt" = take the idea, not the implementation; "Skip" = deliberately not recommended.

### 9.1 Laravel

| Laravel capability | Our status | Decision |
|---|---|---|
| Service providers, container, facades-free DI | **Have** (providers, scoped container) | — |
| Artisan generators, `make:*` | **Have** | — |
| Queues, scheduler, notifications, storage disks, rate limiting | **Have** | — |
| `artisan route:list`, `about`, `tinker` | Missing | **Adopt** (DX-06) |
| `php artisan down` maintenance mode | Missing | **Adapt** — a draining/maintenance flag for readiness only (DEP-03) |
| Gates & Policies | Missing (SEC-17) | **Adapt** — function-based permission registry, no magic |
| Sanctum/Passport (token mgmt, abilities) | Partial (refresh rotation only) | **Adapt** — session list, revoke-all, token abilities optional |
| Fortify/Breeze (verify e-mail, reset, 2FA) | Missing (SEC-19) | **Adopt** e-mail verification and reset; 2FA later |
| Horizon / Telescope / Pulse dashboards | Missing | **Skip** UI products; **adopt** metrics (OBS-01) instead |
| Eloquent factories & seeders | Missing | **Adapt** — small factory helper in `testing/` (MF-08) |
| Config caching, Octane | N/A | **Skip** |
| Policies via model events / observers | Events exist | **Skip** (use event dispatcher) |

### 9.2 Django

| Django capability | Our status | Decision |
|---|---|---|
| `manage.py check --deploy` (system checks) | Missing | **Adopt** — the highest-value idea to borrow (MF-01) |
| `SECRET_KEY_FALLBACKS` (key rotation) | Missing (SEC-08) | **Adopt** |
| `ALLOWED_HOSTS`, `SECURE_*` settings | Missing (SEC-10, SEC-15) | **Adopt** a minimal subset |
| Password validators + hasher upgrade on login | Missing (SEC-07) | **Adopt** |
| Built-in migrations incl. per-app migrations | Partial (DB-01) | **Adopt** project-owned migrations |
| Admin site, ORM, forms, templates | N/A | **Skip** |
| Session framework | N/A (JWT) | **Skip** |
| `dumpdata/loaddata`, fixtures | Missing | **Skip** (seeders are enough) |
| `django-debug-toolbar` | Missing | **Skip** |
| Signals | Events exist | — |

### 9.3 FastAPI ecosystem best practice

| Practice | Our status | Decision |
|---|---|---|
| `lifespan` instead of `on_event` | Used (`core/application.py:63`) | — |
| `pydantic-settings` | Used | — |
| Dependency injection through `Depends` | Used + container | — |
| Pure-ASGI middleware | Used | — |
| Structured logging with request IDs (structlog-style) | Used (stdlib) | — |
| OpenTelemetry instrumentation | Missing | **Adopt** as optional extra (OBS-03) |
| Prometheus instrumentator | Missing | **Adopt** (OBS-01) |
| Async SQLAlchemy | Not offered | **Defer** (PERF-01) — measure first |
| `slowapi`-style limiter | Own implementation, memory/Redis | — |
| Gunicorn + `UvicornWorker` / uvicorn workers behind proxy | Undocumented | **Adopt** documentation + Docker assets (DEP-01) |
| `pydantic` response models for all routes | Used | — |
| Alembic with async/naming conventions | Naming convention not checked | **Gap, verified:** `database/base.py` is a bare `DeclarativeBase` with no `MetaData(naming_convention=…)`, so constraints get backend-generated names. Add a naming convention before the first project migration (changing it later needs renames); see DB-04 |
| Typed package (`py.typed`) | Missing (DX-01) | **Adopt** |

---

## 10. Findings index

| ID | Title | Risk | Phase |
|---|---|---|---|
| ARC-02 | Eager provider boot, no async startup hook | Medium | 4 |
| ARC-03 | Import-time globals | Medium | 4 |
| ARC-04 | Built-in routes bypass the container | Medium | 4 |
| ARC-05 | Two configuration modes | Low | 7 |
| ARC-06 | Stale `app` naming | Low | 7 |
| ARC-07 | Extensibility limits (user model, claims) | Medium | 3–4 |
| DB-01 | Projects cannot migrate their own models | **High** | 3 |
| DB-02 | Hard-coded tiny pool, no timeouts | Medium | 3 |
| DB-03 | Ad hoc transactions | Medium | 4 |
| DB-04 | Migration safety (lock, offline, downgrade tests) | Medium | 3 |
| DB-05 | Single database per app | Medium | 6 |
| DB-06 | Query efficiency (2 queries/request, unordered pagination, idle UPDATE) | Medium | 3 |
| DB-07 | Custom model support / mixins | Medium | 3 |
| PERF-01 | Sync stack, fixed thread/pool ratio | Medium | 6 |
| PERF-02 | Unthrottled Argon2 | Medium | 2 |
| PERF-03 | Memory drivers per worker | Medium | 5 |
| PERF-04 | Cache has no metrics/stampede control | Low | 6 |
| PERF-05 | Queue: no uniqueness/batches/metrics | Low | 6 |
| PERF-06 | Startup/memory | Low (no action) | 7 |
| PERF-07 | No performance tests | Medium | 6 |
| OBS-01 | No metrics | Medium | 4 |
| OBS-02 | Liveness only — no readiness | **High** | 4 |
| OBS-03 | No error monitoring / tracing / correlation into jobs | Medium | 4 |
| OBS-04 | Narrow JSON logs, no client IP | Low–Medium | 4 |
| DX-01 | No `py.typed`, no lint/type config | Medium | 7 |
| DX-02 | No CI; only Python 3.14 executed | Medium | 7 |
| DX-03 | No LICENSE / SECURITY / CONTRIBUTING | Medium | 7 |
| DX-04 | Documentation structure and drift | Low–Medium | 7 |
| DX-06 | Missing debugging commands | Low | 4 |
| DEP-01 | No Docker / process assets | **High** | 5 |
| DEP-02 | Reverse-proxy handling | Medium | 5 |
| DEP-03 | Graceful-shutdown documentation / draining | Low–Medium | 5 |
| DEP-04 | Environment/secret-file handling | Medium | 5 |
| DEP-05 | CI/CD ergonomics (`--check`, `--json`) | Medium | 5/7 |

## 11. Limits of this audit

* No PostgreSQL or Redis server was available; queue, scheduler-lock, rate-limit and pool behaviour on those backends
  is assessed from code, not observed.
* No load test was run; all latency figures are in-process and single-client.
* Only Python 3.14.4 was executed. 3.12 and 3.13 compatibility is unverified.
* Third-party dependency vulnerabilities were not scanned (no tooling installed).
* Templates were reviewed for security-relevant defaults, not exhaustively.
* Findings reflect the 1.0.0 tree on 2026-12-18; line numbers will drift.
