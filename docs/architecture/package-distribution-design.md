# Package & Distribution Design

## 1. Evaluation of the proposed target layout

```
framework/
  core/                       container, provider, exceptions, logging, middleware infra, config base, application factory, modules registry
  modules/
    database/ auth/ cache/ events/ queue/ scheduler/ notifications/ storage/ rate_limiting/
  testing/
  cli/
```
Assessment: sound and matches the dependency DAG. Adjustments:

1. **Name**: the top-level name must be a distributable, importable, non-clashing package.
   `framework` is too generic and collides with today's `fastapi_modular_framework.framework`. Recommend an importable
   name such as `fastapi_kit` (distribution `fastapi-kit`; final name is the owner's decision — document uses `kit`).
   `app/` stays as the **user application** (skeleton) that depends on `kit`.
2. Keep `kit/core/` strictly free of module imports (enforced by test).
3. `kit/modules/<name>/` bundles: `module.py` (the `ModuleSpec`), `provider.py`, `routes.py`,
   `commands.py`, `models/`, `migrations/`, domain code. Today's `src/fastapi_modular_framework/providers/<x>.py` move into each module.
4. **`auth` owns the vertical slice** (`models/user|role|refresh_token`, repositories, services,
   controllers, schemas, dependencies, routes, `core.security`'s JWT/argon2). The current flat
   `src/fastapi_modular_framework/models|repositories|services|controllers|schemas|dependencies|api` are application-level in
   the skeleton today; the framework should ship auth as a module and the skeleton re-export it.
5. `database/` in the module = engine, session, Base, migration tooling (`migrate*` commands, Alembic env helpers). Auth models are NOT in it.
6. `cli/` splits: **foundation** (Typer app, registry, `list`/`version`, generators `make:*`) stays in `kit/cli/`; runtime commands live in their modules.
7. `testing/` stays a separate subpackage, never imported by production code; extra `[testing]`.
8. Not blindly moved: `src/fastapi_modular_framework/scripts/bootstrap_super_admin` (stays in skeleton), `src/fastapi_modular_framework/main.py` (skeleton).

## 2. What stays / moves / changes

| Current | Target | Import change | Notes |
|---|---|---|---|
| `fastapi_modular_framework.framework.*` | `kit.core.*` | yes | leaf; shim `fastapi_modular_framework.framework` re-exports |
| `fastapi_modular_framework.core.config` | `kit.core.config` (+ per-module settings mixins later) | yes | `settings`/`get_settings` stay importable from `fastapi_modular_framework.core.config` |
| `fastapi_modular_framework.core.application` | `kit.core.application` | yes | factory loses `api`/`providers` hard imports |
| `fastapi_modular_framework.core.middleware` | `kit.core.middleware` | yes | module hook for rate-limit |
| `fastapi_modular_framework.core.security` | `kit.modules.auth.security` | yes | shim in `fastapi_modular_framework.core.security` |
| `fastapi_modular_framework.core.database`, `fastapi_modular_framework.database` | `kit.modules.database` | yes | shim |
| `fastapi_modular_framework.providers.*` | `kit.modules.<x>.provider` | yes | `fastapi_modular_framework.providers.PROVIDERS` kept via lazy shim |
| `fastapi_modular_framework.cache/events/queue/scheduler/notifications/storage/rate_limiting` | `kit.modules.<x>` | yes | shims forward `app.<x>` → `kit.modules.<x>` |
| `fastapi_modular_framework.models/repositories/services/controllers/schemas/dependencies`, auth routes | `kit.modules.auth.*` | yes | skeleton keeps shims; users/roles feature remains |
| `fastapi_modular_framework.cli.*` | `kit.cli.*` + module `commands` | yes | `manage.py` unchanged |
| `fastapi_modular_framework.testing` | `kit.testing` | yes | shim |
| `alembic/`, `.env`, `src/fastapi_modular_framework/main.py` | skeleton | no | stay |

Naming conventions: modules snake_case matching `FRAMEWORK_MODULES` names (`rate_limiting`, user-facing alias `rate-limit` not needed);
provider classes `<Name>ServiceProvider`; manifest constant `MODULE`.

## 3. Optional dependency strategy (extras)

Core install must not pull integrations. Core needs only: `fastapi, uvicorn[standard], pydantic, pydantic-settings, typer, rich, python-dotenv`.
(email-validator is pulled by `pydantic[email]` where used – move to `auth` and `notifications` extras.)

```toml
[project]
dependencies = ["fastapi>=0.115,<1", "uvicorn[standard]>=0.30,<1", "pydantic>=2.7,<3",
                "pydantic-settings>=2.2,<3", "typer>=0.12,<1", "rich>=13,<16", "python-dotenv>=1,<2"]

[project.optional-dependencies]
database      = ["SQLAlchemy>=2.0.30,<2.1", "alembic>=1.13,<2"]
postgres      = ["my-framework[database]", "psycopg[binary]>=3.1,<4"]
auth          = ["my-framework[database]", "argon2-cffi>=23.1,<26", "PyJWT>=2.8,<3", "email-validator>=2.1,<3"]
cache         = []                       # memory driver
redis         = ["redis>=5,<8"]          # cache/queue/scheduler/rate-limit drivers
queue         = ["my-framework[database]"]
scheduler     = ["my-framework[queue]", "cronsim>=2.5,<3"]
notifications = ["my-framework[database]", "email-validator>=2.1,<3", "jinja2>=3.1,<4"]
smtp          = ["my-framework[notifications]"]   # stdlib smtplib -> no extra pkg
sms           = ["my-framework[notifications]"]   # phonenumbers dropped: not imported (Phase 5 review); add it with a real SMS driver
firebase      = ["my-framework[notifications]", "firebase-admin>=6"]
storage       = []                       # local disk
s3            = ["my-framework[storage]", "boto3>=1.34,<2"]
rate-limiting = ["PyJWT>=2.8,<3"]
testing       = ["pytest>=8,<10", "httpx>=0.27,<1", "httpx2>=2.18,<3"]
all           = [ ...every group above... ]
```
(Existing pins are taken from `requirements*.txt`; `phonenumbers`/`firebase-admin` versions to be confirmed in Phase 5.)
Each extras group maps to the lazy imports verified in the audit (redis, boto3, firebase_admin, jinja2, cronsim, phonenumbers).
Missing package → module raises at register/first use with `pip install my-framework[<extra>]` hint.
Existing `requirements*.txt` stay for the skeleton (compat); they will be generated from extras later.

## 4. Distribution layout
* One distribution `my-framework` (src layout `src/kit/...`) with extras – simplest, one version, no cross-package version skew.
  Split into several distributions is rejected for now (modules are tightly versioned together, cross-module imports exist).
* Skeleton (`app/`, `alembic/`, `manage.py`, `.env.example`) is produced by the future `create:project` generator, not packaged as importable code.
* Python ≥ 3.12 target (project runs 3.14) – confirm.

## 5. Backward compatibility plan

| Surface | Requirement | Mechanism |
|---|---|---|
| `src/fastapi_modular_framework/main.py` (`create_application(get_settings())`) | works unchanged | skeleton keeps file; factory signature unchanged |
| `app.*` import paths used by 1511 tests | keep | shim packages with `__getattr__`/re-export (`fastapi_modular_framework.queue` → `kit.modules.queue`); **module identity must be the same object** (re-export, not copy) so `isinstance`, monkeypatch and `sys.modules` behave |
| `fastapi_modular_framework.providers.PROVIDERS` | same order & contents | lazy attribute computed from registry in legacy mode |
| `create_application(settings, provider_classes=...)` | keep | unchanged semantics |
| Config / `.env` | all existing keys, defaults | `Settings` unchanged; `FRAMEWORK_MODULES` additive, unset = legacy mode |
| CLI command names | identical (`manage.py list` output same when all enabled) | registry loads command specs lazily; legacy mode lists all |
| Alembic | revision ids/chain/`alembic.ini` locations unchanged; `migrate` works | frozen chain; env.py conditional only on metadata |
| Test utilities | `fastapi_modular_framework.testing` API stable | shim → `kit.testing` |
| Patches via `monkeypatch.setattr("app.x.y", ...)` | target modules must be same objects | shims re-export module objects (`sys.modules` aliasing), not names |

### Risks
1. **Monkeypatch/identity** – aliasing `sys.modules["fastapi_modular_framework.queue"]` is required; plain re-export of names breaks patching of module globals. Highest risk.
2. **Provider order drift** – guarded by a golden test comparing legacy and registry order.
3. **Alembic autogenerate** dropping tables of disabled modules – `include_object` filter.
4. **Settings split** can break `Settings` field validation order / `.env` loading – defer.
5. **Hidden hard coupling**: notifications→`fastapi_modular_framework.repositories` (auth), storage→queue, queue→events (must be made soft before modules can be enabled independently).
6. **Import-time cost/behaviour changes** (lazy providers) can reorder logging/registration side effects.
7. Python 3.14-only syntax if any – check before publishing for wider versions.
8. Packaging `alembic/` migrations that live in module dirs requires `package-data` and `version_locations` pointing into site-packages.

## 6. Recommended implementation sequence
| Phase | Scope | Moves files? |
|---|---|---|
| 2 | `ModuleSpec`/`ModuleRegistry`/manifest/errors, validation, legacy-mode derivation, unit tests, architecture lint tests (no cycles, core never imports modules, no global mutable state). Wired but behaviour identical. | no |
| 3 | Decouple soft dependencies (notifications→auth, storage→queue, queue→events), lazy provider loading, routes/middleware/CLI contributions via registry, `env.py` + `include_object` | no (in-place) |
| 4 | Physical move to `kit/` with `sys.modules` alias shims, one module at a time (leaf first: events, cache, rate_limiting, storage, queue, scheduler, notifications, database, auth, core, cli, testing) | yes |
| 5 | `pyproject.toml`, extras, minimal-install CI matrix (core only; each extra) | no |
| 6 | `create:project` generator + skeleton template | no |
