# Package distribution audit (STEP 8, Phase 7)

Written **before** the restructuring, from the repository as it stood after Phase 6 (2000 passed, 14 skipped).

## 1. Current import architecture

* One top-level package, `app`, holds everything: the framework, the optional modules **and** a small reference
  application (users/auth API). There is no `pyproject.toml`; the framework is only usable from a checkout.
* About 1,400 import statements in 291 files use the absolute `app.*` namespace. There are **no relative imports**.
  167 string references name `app.*` objects (manifest providers, model modules, dotted-path factories, templates).
* Entry points: `manage.py` (`from app.cli.main import main`), `main.py` (`from app.main import app`).
* Generated projects (Phases 4-6) import the framework as `app.*` and locate it through `FRAMEWORK_PATH` / a
  `framework.py` helper that edits `sys.path`.
* `app.framework` is a leaf (imports nothing else from `app`; enforced by a test). Optional modules are imported lazily
  by their service providers; the module registry only handles dotted-path strings.

## 2. Package boundaries

| Area | Directories | Role |
|---|---|---|
| Kernel | `framework/`, `core/`, `providers/` | container, providers, module registry/activation, settings, application factory |
| Modules | `database/`, `cache/`, `events/`, `queue/`, `scheduler/`, `notifications/`, `storage/`, `rate_limiting/` | optional features |
| Auth reference layer | `models/`, `schemas/`, `repositories/`, `services/`, `controllers/`, `api/`, `dependencies/`, `main.py`, `scripts/` | users/roles/tokens API, owned by the `auth` module and the `users` migrations |
| Tooling | `cli/`, `testing/` | CLI, generators, templates, test utilities |

The auth reference layer is not separable from the framework today: migrations 0001-0004 create its tables, the `auth`
module manifest points at its models, and `core` imports its exception handlers. It therefore ships inside the package.

## 3. Internal dependencies

`framework` <- `core` <- `providers` <- modules; `cli` depends on everything lazily; `testing` depends on `core`/`framework`.
Module-to-module dependencies are those of the manifest (`auth -> database`, `scheduler -> database, queue`,
`notifications -> database`, `queue/events/storage/rate_limiting` optional integrations).

## 4. Optional module dependencies (from the approved Phase 5 metadata)

| Module | Runtime distributions | Optional integrations (never implicit) |
|---|---|---|
| core | fastapi, uvicorn, pydantic, pydantic-settings, typer, rich, python-dotenv | |
| database | SQLAlchemy, alembic, psycopg | |
| auth | database + argon2-cffi, PyJWT, email-validator | |
| cache | none (memory driver) | redis |
| queue | none (database driver needs `database`) | redis |
| scheduler | database + queue + cronsim | redis lock |
| notifications | database + email-validator | jinja2 (templates), firebase-admin (FCM) |
| storage | none (local disk) | boto3 (S3) |
| rate_limiting | PyJWT | redis |
| events | none | |
| testing | pytest, httpx | |

`typer`, `rich` and `python-dotenv` are imported by the CLI/settings, which every project uses, so they stay in the core.

## 5. CLI entry points

Only `python manage.py` (framework checkout) and the generated project's `manage.py`. Commands are declared once in
`cli/registry.py` and built by `cli/main.py:create_cli()`. Nothing is installed on `PATH`.

## 6. Package resource requirements

| Use | Location (before) | Mechanism (before) |
|---|---|---|
| Generator templates (`*.tpl`, 75 files) | `app/cli/templates/` | `Path(__file__)` in `template_engine.py` |
| Project generator | `generators/project.py` | `FRAMEWORK_ROOT = Path(__file__).parents[3]` (for `FRAMEWORK_PATH`, `framework.py`) |
| Storage default root | `storage/factory.py` | `PROJECT_ROOT = Path(__file__).parents[2]` |
| Alembic | `alembic/` + `alembic.ini` at the repository root | `alembic.ini`, `env.py` with `sys.path.insert` |
| Module migrations | `app/{queue,scheduler,notifications}/migrations/` | listed in `alembic.ini:version_locations` |
| Project root discovery | `cli/utils/paths.py` | `manage.py` + `app/` directory |

Nothing uses `importlib.resources` yet. Everything above that reads framework files must work from site-packages.

## 7. Migration packaging requirements

* Seven revisions: `0001-0004` (`alembic/versions`) and `0005` queue, `0006` scheduler, `0007` notifications (module dirs).
* Revision ids, `down_revision` chains and ordering must not change; no migration may be generated at install time.
* **Migration 0003 imports `app.core.security`.** Removing the `app` namespace forces exactly one changed line in that
  file (the import path). Its revision identity and behaviour are unchanged; this is disclosed in the report and the
  pinned hashes of the migration-integrity test are updated for that file only. All other six files stay byte-identical.
* Installed projects have no `alembic.ini`. The migration service must be able to build an Alembic `Config` from package
  resources (script location + version locations) when the project has none, and prefer the project's own `alembic.ini`
  when present.

## 8. Proposed packaging architecture

* Distribution **`fastapi-modular-framework`** (see "Naming"); import package **`fastapi_modular_framework`** in `src/`.
* `src/fastapi_modular_framework/` is the former `app/` tree, unchanged inside (one canonical namespace, no compatibility package).
* Migrations: `src/fastapi_modular_framework/migrations/{env.py,script.py.mako,versions/0001-0004}`; module migrations stay in their
  module package. All are package data.
* Templates: `src/fastapi_modular_framework/cli/templates/**` as package data, read through `importlib.resources`.
* Version: one source, `fastapi_modular_framework/_version.py` (`__version__`), read by Hatchling dynamically and by `Settings`/CLI.
* Console script: `fastapi-modular = fastapi_modular_framework.cli.main:main`; a generated project's `manage.py` calls the same function.
* Build backend: Hatchling (pure Python, `src/` layout and package data without `MANIFEST.in` rules; no `setup.py`).
* Extras mirror `MODULE_RUNTIME` / `DISTRIBUTIONS`; a test keeps them identical to the manifest metadata.

### Naming

PyPI availability was checked (2026-12-18, `https://pypi.org/pypi/<name>/json`): `fastapi-framework` **is already taken (HTTP 200)**,
so it cannot be used. `fastapi-modular-framework` and `fastapi-module-framework` returned 404 (free). The distribution is named
`fastapi-modular-framework`; the import package is `fastapi_modular_framework` (deliberately different from `fastapi_framework`
so that it can never shadow or be shadowed by the unrelated PyPI project), and the executable is `fastapi-modular`.
Nothing is published in this phase, so the name is reserved by nothing; it must be re-checked before a first upload.

## 9. Migration risks

| Risk | Mitigation |
|---|---|
| String references (`"app.providers.x:Y"`, model module lists) keep the old namespace | rewrite by an anchored pattern limited to the known sub-packages; a test fails on any `app.` reference left in the package |
| Variable named `app` (FastAPI instance) confused with the package | pattern matches only `app.<known subpackage>`; reviewed diff of non-import hits |
| Legacy `make:*` templates mix user-owned and framework imports | framework imports -> `fastapi_modular_framework`, imports of user-owned (templated) modules keep `app.` |
| Hidden `app` dependency in a wheel installed elsewhere | clean-venv tests that run from outside the repository and assert `fastapi_modular_framework.__file__` is in site-packages and that `import app` fails |
| Resources missing from the wheel | tests list the wheel and compare it to the template tree; install-and-generate in a clean venv |
| Pinned migration hashes | one forced change documented (section 7) |
| Test layout assumptions (`ROOT / "app"`) | tests updated for the new location, never weakened |

## 10. Backward compatibility strategy

* No `app` shim package is created. Projects generated before Phase 7 (`FRAMEWORK_PATH`, `from app...`) must be regenerated or
  migrated by replacing `app.` with `fastapi_modular_framework.`; documented in `docs/installation.md` (upgrade section).
* CLI commands, arguments, settings, environment variables, module names, provider contract and database schema are unchanged.
* `manage.py` stays the project interface; the new `fastapi-modular` executable runs the same `create_cli()`.
* `FRAMEWORK_PATH` and `framework.py` are removed from generated projects.
