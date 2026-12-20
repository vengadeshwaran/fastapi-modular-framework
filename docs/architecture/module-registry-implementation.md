# Module Registry Implementation (STEP 8 – Phase 2)

Scope: registry **infrastructure only**, built next to the existing provider system.
Nothing is enabled, disabled or loaded differently; `PROVIDERS` still drives registration.
Source of truth: the Phase 1 documents (this doc does not contradict them).

Code: `src/fastapi_modular_framework/framework/modules/` (`spec.py`, `errors.py`, `manifest.py`, `registry.py`, `legacy.py`).
It lives in `fastapi_modular_framework.framework`, so it keeps the "framework imports nothing from `app`" rule (enforced by a test).

## 1. ModuleSpec
Frozen, slotted dataclass; data only; every code reference is a dotted-path **string**.

| Field | Meaning |
|---|---|
| `name` | `^[a-z][a-z0-9_]*$` |
| `provider` | `"package.module:ClassName"` or `None` |
| `requires` | hard dependencies (tuple of names) |
| `optional_requires` | integrations used only if also enabled; never mandatory, never affect order |
| `routes`, `commands` | tuples of `"package.module:attr"` |
| `models` | tuple of module paths imported for Alembic metadata |
| `migrations` | tuple of project-relative directories |
| `extra_dependencies` | third-party distributions the module may import lazily (feeds the Phase 5 extras) |
| `enabled_by_default` | matches the existing flag default |
| `development_only` | not a runtime module (`testing`) |
| `order` | deterministic tie-break priority = legacy provider order |

Deviations from the suggested structure (reasons): `routes`/`commands` are tuples because auth has three
routers and most modules several commands; added `order` and `development_only`. Validation in
`__post_init__`: name format, tuples of non-empty strings, valid dependency names, no self-dependency,
no name both required and optional, path formats, duplicate dependencies collapsed (order kept).

## 2. Manifest (`MANIFEST`, immutable tuple)
| Module | requires | optional_requires | order |
|---|---|---|---|
| core | – | – | 0 |
| database | core | – | 10 |
| auth | core, database | – | 20 |
| cache | core | – | 30 |
| queue | core | events, database | 40 |
| scheduler | core, database, queue | events | 50 |
| notifications | core, database | queue, auth | 60 |
| storage | core | queue | 70 |
| rate_limiting | core | cache | 80 |
| events | core | queue | 90 |
| testing (dev only) | core | – | 1000 |

Notes versus the audit: `queue` lists `database` as *optional* because the redis driver does not need it;
the database-driver requirement is checked separately (§5). `notifications` requires `database`
(its models/migration, database channel) and treats `auth` as an optional integration (its default
recipient loader uses the User repository, finding F8). Importing the manifest imports only `spec.py`.
A test verifies every provider/route/command path, model package and migration directory actually exists.

## 3. ModuleRegistry
Per-application (`app.state.modules = ModuleRegistry(MANIFEST)`); holds a private dict of specs.
API: `register`, `get`, `has`/`in`, `len`, `list_modules`, `names`, `metadata`, `validate`, `resolve`,
`optional_integrations`. It never imports a provider; no module-level mutable state.

## 4. Resolution algorithm
`resolve(names, include_dependencies=False, include_development=False) -> tuple[str, ...]`
1. Normalise: reject a bare string / non-strings; unknown name -> `UnknownModuleError` (with "did you mean" and the available list); de-duplicate; `core` is always added.
2. Development-only modules are rejected unless `include_development=True`.
3. Cycle check (DFS over `requires`) -> `CircularModuleDependencyError` showing the path `a -> b -> a`.
4. Dependencies: unregistered dependency -> `UnknownModuleError`; each missing required module -> `MissingModuleDependencyError("auth requires 'database' ...")`. With `include_dependencies=True` required modules are added transitively instead (optional ones never are).
5. Kahn topological sort; among ready modules the lowest `(order, name)` goes first -> fully deterministic and independent of input order.

Decision: the default `resolve(["auth"])` is strict (raises), matching the requirement that missing
dependencies raise; the closure from the task example is `resolve(["auth"], include_dependencies=True)` -> `core, database, auth`.
Results are tuples. Exceptions: `ModuleError` base, `UnknownModuleError`, `DuplicateModuleError`,
`MissingModuleDependencyError`, `CircularModuleDependencyError`, `InvalidModuleConfigurationError`.

## 5. Driver-specific dependencies
`validate_driver_requirements(enabled, settings)` (separate from the static graph):
`queue` + `QUEUE_DRIVER=database` and `scheduler` + `SCHEDULER_LOCK_DRIVER=database` require `database`.

## 6. Provider order compatibility
Legacy `PROVIDERS`: Core, Database, Authentication, Cache, Queue, Scheduler, Notification, Storage, RateLimit, Events.
Resolving every runtime module gives exactly that order (golden test, compared by provider class name and
also checking the manifest provider set equals `PROVIDERS`). No conflict between the audited graph and the legacy order was found.
Optional edges are deliberately excluded from ordering: `queue` boots before `events` although it can integrate it.

## 7. Legacy configuration derivation
`resolve_legacy_modules(settings)` returns names only. `core`, `database`, `auth`, `cache` always (their
providers always register); `queue/scheduler/notifications/storage/rate_limiting/events` follow
`QUEUE_ENABLED`, `SCHEDULER_ENABLED`, `NOTIFICATIONS_ENABLED`, `STORAGE_ENABLED`, `RATE_LIMIT_ENABLED`, `EVENTS_ENABLED`
(a missing attribute falls back to `enabled_by_default`; a test checks the defaults equal the `Settings` defaults).
Settings are not mutated; no new variable is required. `LEGACY_FLAGS` is a constant lookup table.

## 8. Factory integration
`create_application` stores `app.state.modules = ModuleRegistry(MANIFEST)` and nothing else.
It is not validated or consulted at startup; provider registration is unchanged
(`provider_classes or PROVIDERS`). Two applications get two registries.

## 9. Tests
`tests/test_module_registry.py` (69 tests): spec validation/immutability, registry CRUD and independence,
resolver cases (simple, nested, optional, unknown, missing, circular, deterministic, duplicates), manifest
vs audited graph and real code paths, golden provider order, legacy flags/defaults/no mutation, application
isolation, and subprocess `sys.modules` checks (manifest/registry import loads no provider, optional module
or third-party package; `fastapi_modular_framework.framework` is a leaf; `fastapi_modular_framework.core` has no static optional-module imports).

## 10. How Phase 3 will use this
1. Add optional `FRAMEWORK_MODULES`; unset = `resolve_legacy_modules(settings)`; set = authoritative, with the legacy-flag precedence rules of the registration design §6.
2. `registry.resolve(...)` + `validate_driver_requirements` at startup, failing early with the errors above.
3. Import provider classes from `spec.provider` only for enabled modules; keep `fastapi_modular_framework.providers.PROVIDERS` as a compatibility view.
4. Routes/middleware/commands/Alembic models contributed from the specs; `include_object` for disabled modules' tables.
5. Decouple the soft couplings listed in the audit (`notifications`→auth, `storage`→queue, `queue`→events).

## 11. Known limitations
The registry is not consulted for runtime behaviour; provider modules are still imported eagerly by
`fastapi_modular_framework.providers`; `core` and `testing` have no resolved provider handling; the manifest is not extensible by
third parties yet (use `registry.register`); no `FRAMEWORK_MODULES` setting yet.
