# Module Dependency Graph

Derived from real imports (AST scan of `app/`, 2026). *hard* = needed to run;
*soft* = feature degrades/skips when absent; *lazy* = imported inside a function only when used.

## 1. Module DAG

```
                        ┌──────── core (framework + config + factory) ────────┐
                        │                                                      │
        ┌───────────────┼───────────────┬───────────────┬──────────────┬───────┴────────┐
     database          cache           events      rate_limiting     storage*          cli
        │                │ (redis)        │   (redis, cache?soft)       │ (s3)
   ┌────┼──────────┐     │                │                             │
 auth  queue*  notifications*              │                        (soft) queue
        │  ▲ soft            │             │
        │  └──── events ◄────┘ (queue→events: ShouldQueue bridge, soft)
   scheduler ──► queue (hard) ──► database or redis
   notifications ──► database (hard for db channel), queue (soft)
```
`*` = see notes below.

## 2. Dependency table

| Module | Hard requires | Soft / optional | Third-party (core of module) | Third-party (lazy/extras) |
|---|---|---|---|---|
| core | – | – | fastapi, starlette, pydantic, pydantic-settings, uvicorn, typer, rich, python-dotenv | – |
| database | core | – | sqlalchemy, alembic | psycopg (postgres) |
| auth | core, database | – | argon2-cffi, PyJWT, email-validator | – |
| cache | core | – | – | redis |
| events | core | queue (listener queueing) | – | – |
| queue | core | database *(driver=database)*, events, redis *(driver=redis)* | – | redis |
| scheduler | core, queue, database | events | – | cronsim, redis (lock) |
| notifications | core | database (db channel, user lookup via repositories→auth models), queue (`NOTIFICATION_QUEUE_ENABLED`) | email-validator | jinja2 (templates), firebase-admin (push) (`phonenumbers` was listed for sms in the Phase 1 audit but is not imported; removed in Phase 5 review) |
| storage | core | queue (soft; imported statically today – must become lazy), | – | boto3 (s3) |
| rate_limiting | core | cache (shared redis config only), auth (JWT identifier – own decoder, no import) | PyJWT | redis |
| testing | core + whichever modules the app enables | – | pytest, httpx/httpx2 | – |

### Notes on real couplings that need action in Phase 2/3
1. `notifications -> repositories` (static): notifications reads users through `fastapi_modular_framework.repositories`
   (an auth artefact). Must go through a small `UserLookup` protocol or become a lazy import guarded
   by the `auth` module being enabled; otherwise `notifications` silently requires `auth`.
2. `storage -> queue` (static): only for a cleanup job. Make it lazy / conditional (soft).
3. `queue -> events` (static): the queue package contains the `QueuedListenerAdapter`
   bridge. Soft: should be loaded only when both modules are enabled.
4. `queue/scheduler/notifications -> database` (static): hard for DB driver/models. Queue with
   the redis driver does not need database tables → "hard if driver=database".
5. `core.application -> api.router/providers` and `core.middleware -> rate_limiting` (lazy):
   composition root hard-wiring; replaced by registry contributions.
6. `cli.registry` statically imports `cache_check`, `event_list`, `queue_*`, `database_check`, `migrate*`.

## 3. Circular dependency findings
* Module-level cycles in production code: **none** (verified by SCC over static+lazy edges).
  Intra-package artefacts only: `storage.validation` re-export, SQLAlchemy model relationships
  (`user/role/refresh_token`, string refs), `cli.commands.general <-> cli.registry` (lazy).
* Area-level cycles (package placement): `core↔providers`, `core↔api(controllers/services)`,
  `core↔database`, `core↔rate_limiting` (lazy), `providers↔{queue,scheduler,notifications,storage,rate_limiting}` (lazy).
  They disappear once the composition root (`create_application`) is separated from
  `core.config`/`core.security` and modules never import the factory.
* **Rule to adopt**: dependency direction is strictly
  `modules → core`; `core` never imports a module; modules import other modules only through
  declared `requires`. A test (Phase 2) enforces it by AST scan.

## 4. Provider registration order
Current: Core, Database, Authentication, Cache, Queue, Scheduler, Notification, Storage, RateLimit, **Events (last)**.

Constraints that fix the order:
* Database before everything that needs `Session`/`Engine` (auth, queue, scheduler, notifications).
* Queue before scheduler / notifications (they resolve `QueueManager` in `boot()`).
* Events **last**: its `boot()` discovers listeners and attaches the queue adapter after all modules registered. (Queue.boot also resolves `EventDispatcher` – works because `register` for all providers runs before any `boot`.)
* Core first (Settings binding).

Proposed: registry computes order by **topological sort** of `requires`, ties broken by the
canonical order above (`CANONICAL_ORDER`), so that enabling all modules reproduces today's exact tuple.
`events` carries `boot_priority = last`.

## 5. Runtime import dependencies (what each disabled module must NOT import)
| Disabled module | Must not import |
|---|---|
| database | sqlalchemy/alembic/psycopg (except Alembic CLI commands themselves) |
| auth | argon2, jwt, `fastapi_modular_framework.models/*`, routes, services |
| cache | cache package; redis |
| queue | queue package, redis |
| scheduler | cronsim |
| notifications | jinja2, firebase_admin |
| storage | boto3 |
| rate_limiting | rate_limiting package, its middleware |
Today the exceptions are F3/F4/F6 in the audit (eager provider module imports, unconditional auth routes, eager CLI commands).

## 6. Migration dependencies
Verified: 0001-0004 in `alembic/versions/`; 0005 (queue), 0006 (scheduler), 0007 (notifications) live in
`<module>/migrations/` and are found via `version_locations` in `alembic.ini`.
Chain: 0001→0002→0003→0004 → 0005 → 0006 → 0007 (linear, `down_revision` links verified).
Only 0004 has foreign keys; 0005-0007 are table-independent of each other and of auth.
So the *schema* dependency graph is flat (every module → `database`), while the *revision* graph is a
line. Because the line cannot be edited, `version_locations` must keep listing all four directories for
existing databases; a disabled module simply leaves its (empty) tables unused.
Strategy details: registration design §7.
