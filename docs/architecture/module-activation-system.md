# Module Activation System (STEP 8 – Phase 3)

Builds on the Phase 2 `ModuleRegistry`/manifest (unchanged except for metadata updates listed in §12).
New code: `src/fastapi_modular_framework/framework/modules/activation.py`, `drivers.py`; changed: `src/fastapi_modular_framework/core/application.py`,
`src/fastapi_modular_framework/api/router.py`, `src/fastapi_modular_framework/providers/__init__.py`, `src/fastapi_modular_framework/cli/{main,registry}.py`, `src/fastapi_modular_framework/core/config.py`.

## 1. `FRAMEWORK_MODULES`
`Settings.FRAMEWORK_MODULES: list[str] | None = None`

| Value | Meaning |
|---|---|
| unset / `None` / blank env value | **legacy mode** (the `*_ENABLED` flags decide) |
| `[]` (env: `[]`) | **explicit**, core only |
| `["database","auth","cache"]` | **explicit**: core + these + their *required* dependencies |

Environment forms: JSON (`FRAMEWORK_MODULES=["database","auth"]`) or CSV (`FRAMEWORK_MODULES=database,auth`).
A blank value is "not configured" (legacy), never "core only" – write `[]` for core only. Names must look
like module names; unknown names fail at startup with a hint. `core` is automatic and may be listed.
Settings are never mutated.

```env
# legacy (default): nothing to configure, *_ENABLED flags as before
# explicit, API with users/roles and a cache
FRAMEWORK_MODULES=database,auth,cache
# explicit, background processing on Redis (no database needed for the queue)
FRAMEWORK_MODULES=["queue"]
QUEUE_DRIVER=redis
```

## 2. Explicit vs legacy – precedence rule
Never merged. **If `FRAMEWORK_MODULES` is set, the `*_ENABLED` flags do not decide anything.**
* Flags left at their defaults are ignored (`EVENTS_ENABLED` defaults to true but `["cache"]` does not start events).
* A flag **explicitly set** (env, `.env` or code) that contradicts the list is a startup error
  (`QUEUE_ENABLED=true conflicts with FRAMEWORK_MODULES, which does not enable 'queue'`; the reverse as well,
  including a module that is only required by another listed one). Agreeing flags are accepted.
* The application runs on an *effective* copy of the settings (`app.state.settings`) whose flags mirror the
  module set, so providers, middleware (`RATE_LIMIT_ENABLED`) and routes see one consistent truth. The caller's
  object is untouched; in legacy mode the very same object is used.

## 3. Dependency resolution (explicit mode)
`registry.resolve(list, include_dependencies=True, include_development=not production)`:
required dependencies are added transitively (`["auth"]` → `core, database, auth`; `["scheduler"]` →
`core, database, queue, scheduler`); **optional integrations are never added** (`["queue","database"]` does not
start events; `["storage"]` does not start the queue). Order is the deterministic Phase 2 order, independent of list order.
Errors: `UnknownModuleError`, `CircularModuleDependencyError`, `InvalidModuleConfigurationError`
(development-only module in production), all with actionable messages.

## 4. Driver-specific requirements (separate step, explicit mode only)
Module level (also legacy): `QUEUE_DRIVER=database` and `SCHEDULER_LOCK_DRIVER=database` need `database`.
Package level (`drivers.py`, explicit mode; `importlib.util.find_spec`, nothing is imported or contacted):

| Module | Selected driver | Needs |
|---|---|---|
| cache | `CACHE_DRIVER=redis` | `redis` |
| queue | `QUEUE_DRIVER=redis` | `redis` (no database module) |
| scheduler | `SCHEDULER_LOCK_DRIVER=redis` | `redis`; `memory` needs nothing |
| rate_limiting | `RATE_LIMIT_DRIVER=redis` | `redis`; `memory` needs nothing |
| storage | `STORAGE_DEFAULT_DISK=s3` | `boto3`; local needs nothing |
| notifications | `PUSH_DRIVER=fcm` | `firebase-admin`; database channel needs the `database` module (required); SMTP needs `MAIL_HOST`/`MAIL_FROM_ADDRESS` (existing `Settings` validation); SMS names no provider |
| notifications | `NOTIFICATION_QUEUE_ENABLED=true` | module `queue` |

Missing package → `Module 'cache' with CACHE_DRIVER=redis needs the optional package 'redis' ... pip install redis`.
Legacy mode deliberately does **not** run the package checks (failures keep surfacing on first use, as before).

## 5. Lazy provider loading
`ActivationPlan.provider_classes()` imports `ModuleSpec.provider` only for *loaded* modules, in registry order,
and verifies the `ServiceProvider` type (`ModuleLoadError` otherwise). `create_application` passes them to the
unchanged `ProviderRegistry` lifecycle. An explicit `provider_classes=` argument still wins (testing utilities).
`fastapi_modular_framework.providers` no longer imports anything: `PROVIDERS` and every `XxxServiceProvider` name are resolved lazily
(PEP 562 adapter; computed per access, nothing cached globally).
**Loaded vs active.** Explicit mode: loaded = active. Legacy mode: active = flag-derived set, but *loaded* is every
runtime module, because the old behaviour (all ten providers registered, inert ones no-op, e.g. the existing
`len(providers) == len(PROVIDERS)` test) must not change. Disabled optional modules in legacy mode therefore still
have their provider *files* imported (not their features, third-party packages or connections).

## 6. Conditional routers
`register_routers(app, prefix, plan)`: root and health always; routers listed in a loaded module's `ModuleSpec.routes`
(auth → auth, roles, users, same order and prefixes as before) are imported only then. Direct callers without a plan
get legacy behaviour. Core-only: `/`, `/api/v1/health`, `/docs`, `/openapi.json`; `/api/v1/users` is 404.

## 7. Conditional CLI
Commands are manifest metadata: `core` owns the CLI foundation and generators (`list`, `version`, `make:controller|model|
service|repository|crud|resource|middleware|provider|command`, `make`, `health`); `database` owns `make:migration`,
`migrate*`, `rollback`, `db:check`; `cache`: `cache:check`; `queue`: `make:job`, `queue:*`; `scheduler`: `schedule:*`;
`notifications`: `make:notification`, `notification:*`; `storage`: `storage:*`; `rate_limiting`: `rate-limit:check`;
`events`: `make:event`, `make:listener`, `event:list`. Their command modules are imported only for loaded modules.
`create_cli(settings=None)` uses the process settings; legacy mode registers all 43 commands in the historic order
(`COMMAND_ORDER`), so `--help` is unchanged. If settings cannot be loaded at all, every command is registered
(the CLI stays usable); a *module* configuration error is raised, and `manage.py` prints
`Configuration error: …` with exit code 2. `fastapi_modular_framework.cli.main.cli` is now built on first access instead of at import,
and `COMMANDS` (all commands) is still available lazily. `list` shows exactly the registered commands.
`create:project` does not exist yet and was not added.

## 8. Startup lifecycle (`create_application`)
1. settings → 2. `ModuleRegistry(MANIFEST)` (per app) → 3. `resolve_activation` (dependencies, flag conflicts,
drivers, packages; pure, no imports of providers, no connections; fail fast) → 4. effective settings → 5. logging,
`FastAPI`, container → 6. import + register + boot the loaded providers → 7. exception handlers (the SQLAlchemy
handler only if `database` is loaded, so core-only does not import SQLAlchemy) → 8. middleware (rate limiting only
when enabled, lazily, as before) → 9. routers of loaded modules. Shutdown is unchanged. The plan is stored at
`app.state.active_modules`, the registry at `app.state.modules`.

## 9. Isolation
Every application owns its registry, plan, container, providers and effective settings. No module-level mutable
registry, provider list or settings are used (`PROVIDERS` is computed per access). Tests build different module sets
concurrently from threads.

## 10. Errors (examples)
```
Unknown module 'qeue'. Did you mean 'queue'? Available modules: core, database, ...
Module 'queue' with QUEUE_DRIVER=database requires module 'database', which is not enabled.
QUEUE_ENABLED=true conflicts with FRAMEWORK_MODULES, which does not enable 'queue'. Add 'queue' ... or remove QUEUE_ENABLED ...
Module 'cache' with CACHE_DRIVER=redis needs the optional package 'redis', which is not installed. ... pip install redis
Module 'testing' is development-only and cannot be enabled as a runtime module.   (production)
Circular module dependency: a -> b -> a.
```

## 11. Migration compatibility
No migration file or revision was touched; `alembic.ini` still lists all four version directories and
`alembic/env.py` still imports every model package, so `migrate`/`rollback` work for any database regardless of
`FRAMEWORK_MODULES` (a database used by an application with fewer modules simply has unused tables).
Conditional model imports and `include_object` for disabled modules remain future work (Phase 4+), because the
revision chain 0001→0007 is linear and frozen.

## 12. Metadata changes since Phase 2
Manifest: auth routes ordered `auth, roles, users` (the historic registration order); core owns the generators and
CLI foundation; `make:event|listener` → `events`, `make:job` → `queue`, `make:notification` → `notifications`,
`make:migration` → `database` (in legacy mode all still exist). `src/fastapi_modular_framework/cli/generators/events.py` imports the events
naming helpers lazily so the core CLI does not import the events package.

## 13. Known limitations
* Legacy mode keeps loading every provider module (compatibility, §5).
* `alembic/env.py` is not module-aware; `fastapi_modular_framework.core.application` still imports `fastapi_modular_framework.core.config`, `email_validator`
  is imported by `Settings` when a mail address is configured.
* Soft couplings from the audit remain in code (notifications → auth for queued recipient loading, queue ↔ events
  wiring via flags); they are controlled through the effective flags, not removed.
* Explicit mode does not auto-add `database` for the database queue driver – it asks you to list it.
* Phase 4 (package restructuring) has not started.
