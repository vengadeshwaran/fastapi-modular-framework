# Modular Framework Audit (STEP 8 – Phase 1)

Status: **design / audit only**. No source, migration, test or dependency was changed.
Method: AST import analysis of every file under `app/` (static vs lazy imports,
module-level and area-level cycle detection), plus reading of providers,
settings, CLI registry, Alembic env and requirements files.

## 1. Current architecture

```
app/
  main.py                 -> create_application(get_settings())
  framework/   (11 files) Container, ServiceProvider/Registry, autowire, exceptions,
                          exception_handlers, logging, middleware, sanitize, threads, integration
  core/        (6)        config (Settings), application (factory), middleware (stack),
                          security (JWT + argon2), database (compat shim)
  database/    (3)        Base, engine/session factory
  providers/   (11)       10 providers + PROVIDERS tuple
  api/ controllers/ services/ repositories/ models/ schemas/ dependencies/   (auth/users/roles vertical slice)
  cache/ events/ queue/ scheduler/ notifications/ storage/ rate_limiting/    (feature packages)
  cli/         (61)       Typer app, COMMANDS registry, generators, *_check/admin commands
  testing/     (21)       dev-only utilities (never imported by production code)
  scripts/     (2)        bootstrap_super_admin etc.
alembic/versions/0001-0007
```

Boot sequence (`src/fastapi_modular_framework/core/application.py`):
settings -> logging -> FastAPI + `Container` -> `ProviderRegistry.register_all/boot_all`
(order = `PROVIDERS`) -> exception handlers -> `register_middleware` -> `register_routers`.
Shutdown: `registry.shutdown_all()` (reverse) + `container.close()`.

Already good (keep): per-application container, settings, JWT secret, engine,
queue/cache/storage managers; feature flags that make providers no-ops
(`QUEUE_ENABLED` ...); lazy third-party imports (redis, boto3, firebase_admin,
jinja2, cronsim, phonenumbers - the last one was later found unused and removed from the manifest in the Phase 5 review).

## 2. Findings

| # | Finding | Evidence | Impact |
|---|---|---|---|
| F1 | `fastapi_modular_framework.framework` is a **perfect leaf**: zero imports from other `app.*` packages. | import graph | It *is* the real core. |
| F2 | `fastapi_modular_framework.core` is not purely core. `core.application` imports `fastapi_modular_framework.api.router` and `fastapi_modular_framework.providers`; `core.middleware` lazily imports `fastapi_modular_framework.rate_limiting`; `core.security` (JWT/argon2) is auth-only; `core.config` is one monolithic `Settings` with every module's fields. | `core/application.py:24,31`, `core/middleware.py` | Factory hard-wires the full module set. |
| F3 | `src/fastapi_modular_framework/providers/__init__.py` imports **all 10 providers eagerly**. `authentication` imports repositories/services/models; `database` imports sqlalchemy. Importing `fastapi_modular_framework.providers` therefore imports auth + DB code even if unused. Feature providers (queue, scheduler, notifications, storage, rate_limit) already import their package lazily inside `register()`, but the *provider module* is eager. | `providers/__init__.py` | Disabled modules do trigger imports (of the provider file and, for auth/database, the full stack). |
| F4 | `register_routers` unconditionally includes auth/users/roles routes. | `api/router.py` | Auth cannot be disabled. |
| F5 | `alembic/env.py` unconditionally imports `fastapi_modular_framework.models`, `fastapi_modular_framework.queue.models`, `fastapi_modular_framework.scheduler.models`, `fastapi_modular_framework.notifications.models` and the module-level `settings`. | `alembic/env.py:12-17` | Migrations cannot follow enabled modules; env.py reads global settings. |
| F6 | CLI `registry.py` statically imports ~35 command modules (all generators, cache/database/event/queue admin). Notification/scheduler/storage/rate-limit command modules are lazy inside; `queue_*` and `cache_check`, `event_list`, `database_check`, `migrate*` are static. | `cli/registry.py` | CLI imports cache/events/queue/database even when not in use. |
| F7 | Module-level global `settings = get_settings()` in `fastapi_modular_framework.core.config`, used as a default in `core.security` and `services.auth_service`, plus `alembic/env.py`. All request paths use `app.state.settings`. | grep | Acceptable (documented fallback) but a blocker for multi-app CLI/migrations. |
| F8 | `database` is a hard dependency of queue, scheduler, notifications (models + tables) and of auth. `notifications` additionally imports `repositories` (user lookup). `events` is a leaf. | graph | Defines the real module DAG (see dependency graph doc). |
| F9 | Feature flags (`*_ENABLED`) and the proposed `FRAMEWORK_MODULES` would overlap. | config | Need a precedence rule (see registration design). |
| F10 | `requirements.txt` installs everything required by database + auth (psycopg, argon2, PyJWT, email-validator, alembic, SQLAlchemy) together with core (fastapi, pydantic, typer, rich). | requirements.txt | Core install is not minimal. |

### Import cycles
* **Module level (real import cycles): none** among production modules.
  The only SCCs found are package-internal re-export artefacts:
  `fastapi_modular_framework.storage.validation <-> file_validator` (package `__init__` re-export, resolved by import order),
  `fastapi_modular_framework.models.{user,role,refresh_token}` (SQLAlchemy relationships, TYPE_CHECKING/lazy string refs),
  `fastapi_modular_framework.cli.commands.general <-> cli.registry` (lazy import for `list`).
  All three are intra-module and benign.
* **Area (package) level cycles** exist only because of package placement, not module imports:
  `core -> providers -> core`, `core -> api -> {controllers,services} -> core`,
  `core -> database -> core`, `core -> rate_limiting -> core` (lazy).
  They are all created by `core.application`/`core.middleware` being "the composition root"
  living in the same package as `core.config`/`core.security`. Moving the composition root out of
  `core` (see package design) eliminates them. They become **real** cycles if files are moved naively.

## 3. Core vs optional classification (verified)

| Module | Class | Reason / evidence |
|---|---|---|
| framework (container, provider, exceptions, logging, middleware infra, autowire) | **Core** | no app imports; needed by everything |
| config (`Settings` base: env, app, logging, CORS, API) | **Core** | factory needs it |
| application factory, middleware stack builder, exception handlers | **Core** | composition root |
| CLI foundation (Typer app, registry, `list`, `version`, `make:*` generators) | **Core** | generators need only templates; DB-touching commands are optional |
| database | **Optional** (but foundational) | needs sqlalchemy/psycopg; required by auth/queue/scheduler/notifications |
| auth (models, repos, services, controllers, routes, JWT/argon2) | **Optional**, depends on `database` | |
| cache | **Optional**, no module deps (memory driver; `redis` extra) | |
| events | **Optional**, no module deps; **soft** dependency of `queue` | |
| queue | **Optional**, requires `database` (db driver) *or* redis driver; soft `events` | |
| scheduler | **Optional**, requires `queue`, `database` | |
| notifications | **Optional**, requires `queue` (soft: only if `NOTIFICATION_QUEUE_ENABLED`), `database` (database channel, user lookup) | |
| storage | **Optional**; static import of `queue` only for the upload-cleanup job -> make **soft** | |
| rate_limiting | **Optional**, soft-depends on cache(redis) only via its own driver; has own JWT identifier extraction | |
| testing | **Development-only**, separate distribution extra; may import any module guarded by `has_module()` | |

Splits recommended:
* **database** -> `database` (engine, Base, session, migrate CLI) vs `auth` models. Models for
  users/roles are auth's, not database's (`fastapi_modular_framework.models` is currently a flat package).
* **notifications** -> core notifications + per-channel extras (`mail`, `sms`, `push`/firebase, `database`) – channels already lazy-load drivers.
* **queue drivers** -> `database`, `redis`, `sync` stay inside `queue` (extras only affect redis).
* **cache** drivers: `memory`, `redis` stay in one module.
* **storage** -> `local` (core of module), `s3` extra.
* **cli**: split **generators** (core, no DB) from **runtime commands** (contributed by each module).

## 4. Migration dependencies
Verified from files and `alembic.ini`:

| Rev | Location | Tables | Owner | `down_revision` |
|---|---|---|---|---|
| 0001-0004 | `alembic/versions/` | users, roles, permissions, refresh tokens | auth | chain 0001→…→`0004_rbac_refresh_tokens` |
| 0005 | `src/fastapi_modular_framework/queue/migrations/` | queue jobs / failed jobs | queue | `0004_rbac_refresh_tokens` |
| 0006 | `src/fastapi_modular_framework/scheduler/migrations/` | scheduler tables | scheduler | `0005_create_queue_tables` |
| 0007 | `src/fastapi_modular_framework/notifications/migrations/` | notifications | notifications | `0006_create_scheduler_tables` |

* Optional modules **already own their migrations** (good precedent), discovered through the static
  `version_locations` in `alembic.ini` (all four directories always).
* The chain is strictly linear: 0006 depends on 0005 and 0007 on 0006, although scheduler does not
  need queue *tables* and notifications needs neither. This coupling is purely historical.
* Only 0004 contains foreign keys; 0005-0007 have none, so each module's tables are independent.
* `alembic/env.py` imports every module's models unconditionally and reads the global `settings`.
* Consequence: the revision ids and `down_revision` links are frozen (Phase 1 constraint: do not edit),
  so **all four directories must remain in `version_locations` for any database that was ever migrated**.
  Conditional discovery is only safe for *new* modules/branches; see registration design §7.

## 5. Backward-compat hot spots
`src/fastapi_modular_framework/main.py`, `fastapi_modular_framework.providers.PROVIDERS`, `fastapi_modular_framework.core.config.settings`, `fastapi_modular_framework.core.security.*`,
`fastapi_modular_framework.queue.*` etc. import paths used by tests (1511 tests), CLI command names, `.env`
variables and the Alembic chain. See the package-distribution doc §5.

## 6. Recommended implementation sequence (summary)
1. Phase 2: module contract + per-app registry (additive, nothing moves; `PROVIDERS` derived from it).
2. Phase 3: provider/route/middleware/CLI/migration contributions go through the registry; lazy provider imports.
3. Phase 4: compat-keeping physical move into `framework/` namespace with import shims.
4. Phase 5: extras / `pyproject.toml`, minimal core install.
5. Phase 6: project generator (`create:project`) using the registry.
