# Module-aware project scaffolding – STEP 8 Phase 6

`create:project` generates, besides the Phase 4 core project, **project-owned** extension points for exactly the modules in
the final resolved `FRAMEWORK_MODULES` list (Phase 5). This document records the audit that decided what can be generated,
the design, and the gaps that remain.

## 1. Audit (what the framework really exposes to a project)

| Area | Finding |
|---|---|
| Generator | `ProjectGenerator` renders `PROJECT_FILES` (core) with the strict `{{ var }}` `TemplateEngine`, stages and installs atomically. Phase 6 adds files from a `ScaffoldRegistry`; the staging, path-containment and exclusive-create rules are unchanged. |
| Application factory | `create_application(settings, *, provider_classes=None)` resolves the activation plan, builds providers, registers routers. `provider_classes` is the supported seam: a project may pass its own provider list. `app.state.container`, `.providers`, `.modules`, `.active_modules`, `.settings` are public. |
| Provider contract | `ServiceProvider.register()/boot()/shutdown()`. Every optional provider documents its project extension point as a class attribute or method: `QueueServiceProvider.JOBS`, `EventServiceProvider.LISTENERS`, `SchedulerServiceProvider.schedule(scheduler)`, `NotificationServiceProvider.NOTIFICATIONS/CHANNELS/*_DRIVERS`, `RateLimitServiceProvider.POLICIES/RULES/DRIVERS`, `StorageServiceProvider.DISKS`. The cache and database providers have none. |
| Routers | `register_routers(app, prefix, plan)` mounts core routes and the routes of loaded modules (`auth`, `roles`, `users` for `auth`). Project routes are added by the project (`api/router.py`). Nothing else is mounted for modules, so no route is generated. |
| Dependency injection | `fastapi_modular_framework.framework.integration.inject(Token)` builds a FastAPI dependency from the container: used for `CacheManager`, `QueueManager`, `EventDispatcher`, `NotificationManager`, `StorageManager`. Authentication dependencies are `fastapi_modular_framework.dependencies.auth.get_current_user/get_optional_current_user/require_roles`. Rate limiting: `fastapi_modular_framework.rate_limiting.dependencies.rate_limit(policy)`. |
| Database | Engine/session/`Base` in `src/fastapi_modular_framework/database`. Models register on `Base.metadata`. |
| Existing generators | `make:*` generators write into the project's application package (`blog_api/models`, ...); since the Phase 7 corrections they locate it through the project layout (below). Scaffolding itself generates no sample CRUD or entities. |
| Dependencies / resolution | Phase 2/5: `ModuleRegistry.resolve(..., include_dependencies=True)`; the scaffolds use that list unchanged. |

### Project providers in CLI processes (resolved)

Two framework seams make a generated project's configuration reach independent CLI processes, with no hardcoded project name:

* `FRAMEWORK_SETTINGS_FACTORY` (environment variable, `package.module:callable`): when set, `fastapi_modular_framework.core.config.get_settings()`
  calls the factory instead of reading the framework's own environment files. The result must be a `Settings` instance and is
  returned with the effective `*_ENABLED` flags of the resolved `FRAMEWORK_MODULES` (what CLI `open_runtime` checks). The
  generated `manage.py` sets it with `os.environ.setdefault`, so a real environment variable wins.
* `Settings.FRAMEWORK_PROVIDER_FACTORY` (`package.module:callable`): when `create_application()` is called without explicit
  `provider_classes`, it loads the factory and calls it with the settings. The generated `<pkg>.providers:provider_classes`
  resolves the activation plan and substitutes the `Project*ServiceProvider` subclasses (dotted-path strings, imported lazily)
  only for modules in the plan. An explicit `provider_classes` argument still wins.

The web application, `queue:work`, `schedule:run`, `schedule:work` and `event:list` all go through `create_application`, so
there is one path. Nothing is monkey-patched, no Settings object is mutated (the application runs on an effective copy) and no
registry is global. Projects without the variables behave exactly as before. Import failures raise `ModuleLoadError`
(`InvalidModuleConfigurationError` for a non-callable or wrong return type); the CLI prints `Configuration error: ...`, exits
with 2 and never includes the exception text of the failing provider. Both variables import code named by trusted
configuration, like any other dotted path in settings.

### Gaps (documented, not worked around)

1. **Alembic / model discovery.** `alembic/env.py` is the framework's and imports only the framework's models
   (`fastapi_modular_framework.models`, `fastapi_modular_framework.queue.models`, ...); a generated project has no `alembic.ini`, and `manage.py migrate`/`make:migration`
   look for the framework layout. Project models defined on `fastapi_modular_framework.database.base.Base` therefore **cannot be discovered by the
   migration system yet**. The `database` scaffold generates only `models/__init__.py` (a documented package, no fake models or
   migrations) and the README states the limitation. Closing it needs a framework-side change (e.g. a configured list of
   model modules for the Alembic environment).
2. **Event auto-discovery** scans only the framework's `fastapi_modular_framework.events.listeners` package (`DEFAULT_PACKAGE`, no setting), so the
   events scaffold registers listeners explicitly through `LISTENERS`.
3. `NOTIFICATION_TEMPLATE_DIR` and `STORAGE_*_ROOT` are relative to the working directory. The notifications scaffold presets
   an absolute template directory in `config/settings.py` (from `PROJECT_ROOT`); storage roots stay relative (run from the
   project root) and are git-ignored.

These are reported for a later phase; no framework behavior was changed for them.

## 2. Design

```
src/fastapi_modular_framework/cli/scaffolding/
├── base.py       ScaffoldFile, ProviderOverride, ModuleScaffold   (frozen dataclasses, data only)
├── context.py    ScaffoldContext(package, title, modules)         (per generation)
├── registry.py   ScaffoldRegistry: for_modules(resolved list), check_paths (unsafe / duplicate paths)
└── catalog.py    SCAFFOLDS: an immutable tuple, one ModuleScaffold per module
src/fastapi_modular_framework/cli/templates/project/modules/<module>/*.tpl    templates (+ providers_init, modules_init, test_modules)
```

* **Registry/strategy by data.** A module's scaffold lists files, an optional provider override, settings lines, git-ignore
  lines and a README summary. `ProjectGenerator.scaffold_files` selects the scaffolds of the resolved list, in the registry's
  dependency order; a module not in the list contributes nothing, and a module without a scaffold (`core`, `testing`)
  contributes nothing. Adding a module = adding a `ModuleScaffold` entry and its templates.
* **No global mutable state.** `SCAFFOLDS` is an immutable tuple; each generation builds its own `ScaffoldRegistry` and
  context. Output is deterministic (same list, same bytes).
* **Safety.** All scaffold paths (and the core files) pass `check_paths` before anything is written (no `..`, no absolute
  path, no backslash, no duplicates); files are written by the exclusive-create `FileGenerator` into the staging directory;
  generated `.py` files are compiled before they are written; the install is the single rename of Phase 4.
* **Raw templates.** `raw=True` copies a template verbatim (the Jinja2 mail templates contain `{{ }}` of their own).
* **Provider overrides.** The framework documents extension by editing/overriding provider class attributes. The project
  does that with subclasses in `<package>/providers/<module>.py` and `<package>/providers/__init__.py::provider_classes(settings)`,
  which takes the framework's own plan (`resolve_activation(settings, ModuleRegistry(MANIFEST))`) and substitutes the
  subclasses; `main.py` passes the result to the unchanged `create_application(settings, provider_classes=...)`. The
  framework providers are imported only for selected modules (the files do not exist otherwise).

## 3. What is generated (`<pkg>` = the project package, e.g. `blog_api`)

| Module | Project-owned files | Reuses (not copied) |
|---|---|---|
| core | nothing extra | – |
| database | `<pkg>/models/__init__.py` (documented; models go on the framework `Base`) | engine, sessions, `Base` |
| auth | `modules/auth/{__init__,dependencies}.py`, `README.md` | JWT, hashing, RBAC, `/auth` `/users` `/roles` routes, `fastapi_modular_framework.dependencies.auth` |
| cache | `modules/cache/{__init__.py,README.md}` (`Cache` dependency alias) | `CacheManager` and drivers |
| events | `modules/events/{__init__.py,events/__init__.py,listeners/__init__.py,README.md}`, `providers/events.py` | dispatcher, registry |
| queue | `modules/queue/{__init__.py,jobs/__init__.py,README.md}`, `providers/queue.py` | `Job`, registry, manager, worker |
| scheduler | `modules/scheduler/{__init__.py,tasks/__init__.py,README.md}`, `providers/scheduler.py` | `Scheduler`, cron, locks, runner |
| notifications | `modules/notifications/{__init__.py,README.md,templates/welcome.txt,templates/welcome.html}`, `providers/notifications.py`; `NOTIFICATION_TEMPLATE_DIR` preset | manager, channels, sandboxed Jinja2 renderer |
| storage | `modules/storage/{__init__.py,README.md}` (`Storage` alias); `storage/app/` git-ignored | manager, disks, validation |
| rate_limiting | `modules/rate_limiting/{__init__.py,README.md}` (`POLICIES`, `RULES`, `rate_limit`), `providers/rate_limiting.py` | token bucket, middleware, drivers |

Plus, whenever any module is selected: `modules/__init__.py` (only if a `modules/` file exists), `providers/__init__.py` (only if
a provider override exists), `tests/test_modules.py` (the modules are active, the project providers are used), the module
sections of the generated `README.md`, and per-module hints in `.env.example`. A core-only project has none of these and
no empty directory. No sample entity, CRUD resource or route is generated.

Dependency-aware examples: `--modules database,auth` → core + database + auth scaffolds; `--modules scheduler` → database +
queue + scheduler scaffolds (and `queue`'s optional `events` is not scaffolded); `--modules storage` → storage only.

## 4. Framework implementation vs project code

* **Framework implementation** (never copied): managers, providers, drivers, middleware, registry/resolver, repositories,
  migrations, the CLI.
* **Project-owned application code** (generated, yours to edit): `modules/*`, `providers/*`, `models/`, routes, settings.
* **Module configuration**: environment settings (`.env`, `config/settings.py`): `FRAMEWORK_MODULES` and each module's
  settings (drivers, limits, paths). Defaults are the framework's.
* **Optional external integrations** (Redis, S3, Firebase, SMTP, Jinja2): never installed or configured implicitly;
  `requirements.txt` lists them in a comment and the module READMEs say when they are needed. No credential is generated.


## Project root and package discovery (Phase 7 corrections)

`cli/utils/paths.py` resolves a `ProjectLayout(root, package, package_dir, kind)` with one deterministic strategy:

1. **Configured:** `[tool.fastapi-modular] package = "blog_api"` in `pyproject.toml` (written by `create:project`). The name must be a
   valid lower-case identifier, the directory must be a real package inside the root (symlinks leaving the root are refused).
2. **Framework checkout:** `src/fastapi_modular_framework/` next to this distribution's `pyproject.toml` (`kind=checkout`).
3. **Legacy:** an `app/` directory (`kind=legacy`; projects and checkouts that predate the package).
4. **Discovery** (projects generated before the table existed): the single top-level package with `main.py` and `api/`; several
   candidates are an error that asks for the configuration table.

The search walks up from the working directory and stops at the **first** `manage.py`; if that directory has no layout the
command fails there instead of using an unrelated parent project. `make:*` generators take directories relative to the package
(`controllers`, `models`, `api/routes`, ...) and the package import name for the generated imports, so nothing is ever written
to an `app/` directory of a project that has none.

`health` is module-aware: the packages of the *active* modules (`MODULE_RUNTIME`) and of the selected drivers (`PACKAGE_RULES`)
are checked in the **Dependencies** check (missing packages give `pip install "fastapi-modular-framework[<extra>]"`), the database
and migration checks are skipped when the `database` module is not enabled, and notification templates only warn about a
missing `jinja2` when template files exist. Nothing is imported beyond a `find_spec` lookup and no connection is made except the
database check of an enabled database module.
