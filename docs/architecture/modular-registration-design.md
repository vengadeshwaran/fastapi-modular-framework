# Modular Registration Design (design only – nothing implemented)

## 1. Goals
`FRAMEWORK_MODULES = ["database", "auth", "cache"]` selects optional modules per application.
Core is always present. Disabled modules: no provider registered, no resource created, **no import of
the module's code or third-party libraries**. Missing dependencies fail fast with a clear message.
No global mutable state: the registry is created inside `create_application` and stored on `app.state.modules`.

## 2. Module contract

```python
# framework/core/modules.py   (new, additive)
@dataclass(frozen=True, slots=True)
class ModuleSpec:
    name: str                              # "queue"
    requires: tuple[str, ...] = ()         # hard deps: ("database",)
    optional_requires: tuple[str, ...] = ()# soft: ("events",) -> wiring only if also enabled
    provider: str = ""                     # dotted path "pkg.providers:QueueServiceProvider" (string! lazy)
    routes: str = ""                       # "pkg.routes:register"      (optional)
    middleware: str = ""                   # "pkg.middleware:contribute"(optional)
    commands: str = ""                     # "pkg.cli:COMMANDS"         (optional)
    models: tuple[str, ...] = ()           # modules to import for Alembic metadata
    migrations: str = ""                   # directory (relative to package)
    settings_flag: str = ""                # legacy flag, e.g. "QUEUE_ENABLED"
    boot_last: bool = False                # events
```
Specs are **plain data with strings** – a manifest module (`framework/modules/_manifest.py`) lists all
built-in specs and imports nothing heavy. Entry-point group `fastapi_framework.modules` lets third-party
packages add specs (also by string).

## 3. Per-application registry

```python
class ModuleRegistry:               # one instance per application
    def __init__(self, enabled: Sequence[str], catalog: Mapping[str, ModuleSpec]): ...
    def resolve(self) -> tuple[ModuleSpec, ...]   # validates + topologically sorts
    def has(self, name) -> bool
    def provider_classes(self) -> tuple[type[ServiceProvider], ...]  # imports ONLY enabled providers
```
* Stored at `app.state.modules`, bound in the container (`ModuleRegistry`), injected where needed.
* `catalog` is a read-only mapping built per call (no module-level dict that is mutated).
* Provider classes are imported via `importlib.import_module` **after** validation, only for enabled modules.

### Validation (all errors raised before anything is imported/created)
| Condition | Error |
|---|---|
| unknown name | `ModuleConfigurationError: unknown module 'qeue' (did you mean 'queue'?). Available: ...` |
| missing hard dep | `module 'scheduler' requires 'queue', 'database'; missing: queue. Add them to FRAMEWORK_MODULES.` |
| cycle in `requires` | `circular module dependency: a -> b -> a` |
| duplicate | de-duplicated silently, order preserved |
| missing third-party extra | raised at **provider register time** by the module: `queue (driver=redis) needs the 'redis' package: pip install my-framework[redis]` |
| driver-dependent requires | e.g. `queue.driver=database` needs `database`; evaluated by an optional `ModuleSpec.validate(settings)` hook |

Core never needs listing. Default for `FRAMEWORK_MODULES` when absent: see §6 (compat).

## 4. Provider registration strategy
1. `order = toposort(enabled, requires)`; ties resolved by canonical order
   `core, database, auth, cache, queue, scheduler, notifications, storage, rate_limiting, events`
   → enabling everything yields exactly today's `PROVIDERS` tuple (compat test).
2. `boot_last` modules (events) are moved to the end.
3. `ProviderRegistry` is unchanged (`register_all` then `boot_all`, shutdown in reverse).
4. Soft dependencies: a provider asks `self.container.resolve(ModuleRegistry).has("events")` before
   wiring the queue↔events bridge (replaces today's `EVENTS_ENABLED` check inside `QueueServiceProvider.boot`).
5. `create_application(settings, provider_classes=None)` keeps its signature: explicit
   `provider_classes` still wins (tests/`testing` utilities rely on it). New optional kwarg `modules=None`.

## 5. Other extension points (contributed by modules, not hard-wired)
| Concern | Today | Design |
|---|---|---|
| Routes | `api.router.register_routers` imports auth/users/roles | `auth.routes:register(app, prefix)` called only for enabled modules; health/root routes stay core |
| Middleware | `core.middleware` lazily imports rate limiting | module `middleware` hook returns specs; core builder merges them at the right slot (rate-limit between cors and inner) |
| CLI | `cli.registry` statically imports all command modules | core commands static; each module exposes `commands` lazily; `create_cli(settings)` loads only enabled ones (disabled → `list` omits them; invoking gives "module 'queue' is not enabled") |
| Settings | one `Settings` class with all fields | keep one class in Phase 2-4 (fields have defaults, harmless); later split into mixins per module (`QueueSettings` ...) composed by `Settings` for back-compat |
| Models/Alembic | `env.py` imports every models package | `env.py` asks registry (built from `Settings`) for `models` of enabled modules |

## 6. Interaction with existing feature flags (compat)
Rules (precedence):
1. `FRAMEWORK_MODULES` **unset** → *legacy mode*: modules are derived exactly like today:
   `database, auth, cache, events(if EVENTS_ENABLED)` always; `queue/scheduler/notifications/storage/rate_limiting` iff their `*_ENABLED` flag is true.
   Existing `.env` files and 1511 tests behave identically; `PROVIDERS` order unchanged.
   Legacy mode registers every provider class as today (the providers no-op themselves), so behaviour is bit-identical.
2. `FRAMEWORK_MODULES` **set** → authoritative. A module listed but its `*_ENABLED=false` → listed wins
   for registration/imports; the legacy flag is kept as a runtime kill-switch (module registered but inert),
   with a startup warning if they disagree.
3. A `*_ENABLED=true` for a module not listed → configuration error (clear message), never silent.

## 7. Migration strategy
* Revision chain 0001→0007 is frozen (hashes pinned). `alembic.ini` keeps listing all four version dirs.
* Phase 3: `env.py` builds metadata from enabled modules' `models` (tables of disabled modules simply
  aren't in autogenerate's target metadata → autogenerate would propose dropping them; therefore
  `include_object` must ignore tables owned by *known-but-disabled* modules).
* New modules (post-Phase 2) ship `migrations/` with their own `branch_labels` and
  `depends_on`; `version_locations` is assembled from enabled modules + the frozen four.
* `migrate` / `rollback` CLI keep working unchanged on existing DBs.
* Do not require the queue *tables* to exist for scheduler: documented as historical linear chain.

## 8. Error-handling & lifecycle
* Registry validation happens in `create_application` before logging of "booted".
* Failure to import an enabled module's provider → wrapped in `ModuleLoadError(name, cause)`.
* Shutdown: reverse provider order (unchanged).

## 9. Testing impact
`fastapi_modular_framework.testing.create_test_application(modules=[...])` gets an optional arg; default keeps current behaviour.
New tests (Phase 2): validation errors, ordering equals legacy tuple, "disabled module not imported"
(`sys.modules` assertion in a subprocess), two apps with different module sets in one process,
no module-level mutable state (AST check), no cycles (AST check core never imports modules).

## 10. Recommended implementation sequence
1. `ModuleSpec`, `ModuleRegistry`, manifest, errors; unit tests; **not wired**.
2. Wire into `create_application` in legacy mode; assert identical provider order.
3. Provider modules loaded lazily by dotted path (drop eager `providers/__init__` imports behind a compat `PROVIDERS` lazy attribute via module `__getattr__`).
4. Routes/middleware/CLI contributions.
5. `env.py` + `include_object`.
6. Introduce `FRAMEWORK_MODULES` in `.env.example` and docs.
