# FastAPI Modular Framework

A Laravel-inspired, modular application framework for [FastAPI](https://fastapi.tiangolo.com/). It gives a FastAPI project a
service-provider architecture, a module system with optional dependencies, a code-generating CLI, PostgreSQL migrations with a safe
runner, and ready-made modules for authentication, caching, events, queues, scheduling, notifications, file storage and rate limiting.

* **Distribution:** `fastapi-modular-framework`  ·  **Import package:** `fastapi_modular_framework`  ·  **CLI:** `fastapi-modular`
* **Version:** 0.1.0, first public release in preparation – not yet published (see [CHANGELOG.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/CHANGELOG.md))  ·  **License:** [Apache-2.0](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/LICENSE)  ·  **Python:** 3.12+
* **Status:** the package is built and verified locally but **has not been published to PyPI yet** (see [Installation](#installation)).

## Table of contents

1. [Vision and objectives](#vision-and-objectives)
2. [Key features](#key-features)
3. [Architecture overview](#architecture-overview)
4. [Supported Python versions and dependencies](#supported-python-versions-and-dependencies)
5. [Installation](#installation)
6. [Quick start](#quick-start)
7. [Creating a project](#creating-a-project)
8. [Project directory structure](#project-directory-structure)
9. [Configuration and environment variables](#configuration-and-environment-variables)
10. [Database setup and migrations](#database-setup-and-migrations)
11. [Authentication and authorization](#authentication-and-authorization)
12. [Module system and optional dependencies](#module-system-and-optional-dependencies)
13. [Cache, events, queues, scheduler and notifications](#cache-events-queues-scheduler-and-notifications)
14. [Storage and rate limiting](#storage-and-rate-limiting)
15. [Testing utilities](#testing-utilities)
16. [CLI command reference](#cli-command-reference)
17. [Deployment and production readiness](#deployment-and-production-readiness)
18. [Security guidelines](#security-guidelines)
19. [Documentation](#documentation)
20. [Contributing](#contributing)
21. [License](#license)

## Vision and objectives

FastAPI is deliberately minimal. Teams that build several services end up re-creating the same scaffolding: configuration, dependency
injection, authentication, migrations, background work and project layout. This framework packages that scaffolding once, as an installable
library, so a new service is a generated project that **imports** the framework instead of copying it.

Objectives:

* **Explicit modules.** You choose which capabilities exist in a project; installing a package never silently enables one.
* **Safe by default.** Production settings are validated at startup, secrets never appear in output, and destructive operations ask first.
* **Reusable.** The framework lives in one package; projects contain only their own code.
* **Testable.** Applications, databases and fakes are created per test, with no global state.

## Key features

* **Application factory and service providers** with a dependency-injection container (singleton / transient / scoped).
* **Module system**: `core`, `database`, `auth`, `cache`, `events`, `queue`, `scheduler`, `notifications`, `storage`, `rate_limiting`, with
  dependency resolution and one pip extra per module.
* **Authentication and RBAC**: registration, login, refresh tokens, logout, current user, users and roles; Argon2id password hashing; JWT.
* **CLI (`fastapi-modular` / `manage.py`)**: 46 commands for project creation, scaffolding (`make:*`), migrations, health and deployment checks,
  queue, scheduler, notification, storage and rate-limit administration.
* **Migrations** for two independent scopes (framework and project) on PostgreSQL, with an advisory lock, rollback protections and
  `migrate:check` validation. Behaviour with PostgreSQL 15/16/18 and PgBouncer is covered by an opt-in Docker test gate.
* **Cache** (memory, Redis), **events and listeners**, **queue** (database, Redis), **scheduler** (cron, overlap locks), **notifications**
  (database, mail, SMS, push), **storage** (local disks, S3-compatible) and **rate limiting** (memory, Redis).
* **Testing utilities** (`fastapi_modular_framework.testing`): isolated test applications, SQLite test databases, auth helpers, fakes.

## Architecture overview

```text
your project (generated)             fastapi_modular_framework (installed package)
────────────────────────             ─────────────────────────────────────────────
<package>/main.py  ─────────────▶   core.application.create_application(settings)
config/settings.py (ProjectSettings) ├─ framework/   container, providers, exceptions, middleware, logging
<package>/modules, models, ...       ├─ providers/   one service provider per enabled module
migrations/ (project scope)          ├─ api/         built-in routes (health, auth, users, roles)
manage.py ─────────────────────────▶ ├─ cli/         command registry + generators + templates
                                     └─ migrations/  bundled framework migrations 0001–0007
```

Request path inside the framework: routes → controllers → services → repositories → models. Dependencies point one way: application code depends on
`framework/`, never the reverse. `FRAMEWORK_MODULES` decides which providers, routes and CLI commands exist. Details:
[docs/architecture/](https://github.com/vengadeshwaran/fastapi-modular-framework/tree/main/docs/architecture) and the [detailed reference](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/framework-reference.md).

## Supported Python versions and dependencies

* **Declared:** Python **3.12 or newer** (`requires-python = ">=3.12"`; classifiers list 3.12, 3.13, 3.14).
* **Actually tested so far:** the test suite and packaging checks have been run on **Python 3.14.4** only; a GitHub Actions workflow (`.github/workflows/ci.yml`, see [docs/development-installation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/development-installation.md#continuous-integration)) is defined for Python 3.12, 3.13 and 3.14, but it has not been executed on GitHub yet, so 3.12 and 3.13 remain unverified.
* **Core runtime dependencies:** FastAPI, Uvicorn, Pydantic, pydantic-settings, Typer, Rich, python-dotenv. Everything else is an extra:

| Extra | Adds |
|---|---|
| `database` | SQLAlchemy, Alembic, psycopg |
| `auth` | `database` + argon2-cffi, PyJWT, email-validator |
| `scheduler` | `database` + `queue` + cronsim |
| `notifications` | `database` + email-validator |
| `rate-limiting` | PyJWT |
| `cache`, `events`, `queue`, `storage` | nothing extra (memory/local/database drivers) |
| `redis`, `s3`, `templates`, `fcm` | optional integrations: redis, boto3, Jinja2, firebase-admin |
| `test`, `dev` | pytest + HTTP test clients; every module extra + build tools |

Version bounds are in [pyproject.toml](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/pyproject.toml); the table of extras is in [docs/module-extras.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/module-extras.md).

## Installation

The distribution is not on PyPI yet. Until the first release, install from a checkout or a built wheel:

```bash
git clone https://github.com/vengadeshwaran/fastapi-modular-framework.git
cd fastapi-modular-framework
python -m venv venv && source venv/bin/activate
pip install -e ".[database,auth]"      # pick the extras you need; "pip install -e ." is core only
fastapi-modular --help
```

Build a wheel instead: `pip install build && python -m build`, then `pip install dist/fastapi_modular_framework-0.1.0-py3-none-any.whl`.
Once published, the command will be `pip install "fastapi-modular-framework[database,auth]"`. More: [docs/installation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/installation.md),
[docs/development-installation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/development-installation.md).

## Quick start

This sequence was executed against the current code (SQLite for zero setup):

```bash
fastapi-modular create:project blog-api --modules database,auth --yes
cd blog-api
# activate the virtual environment in which the framework is installed (see Installation); a generated project
# imports the installed package, and requirements.txt lists it for deployment
cp .env.example .env
printf 'JWT_SECRET_KEY=%s\nDATABASE_URL=sqlite:///./dev.db\n' "$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" >> .env
python manage.py migrate
uvicorn blog_api.main:app --reload
```

In another terminal:

```bash
curl localhost:8000/api/v1/health
curl -X POST localhost:8000/api/v1/auth/register -H 'Content-Type: application/json' \
  -d '{"name":"Grace","email":"grace@example.com","password":"Str0ng-Passw0rd!x","confirm_password":"Str0ng-Passw0rd!x"}'
curl -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"grace@example.com","password":"Str0ng-Passw0rd!x"}'      # returns access_token and refresh_token
curl localhost:8000/api/v1/auth/me -H "Authorization: Bearer <access_token>"
```

Interactive API docs are at `http://127.0.0.1:8000/docs` (enabled outside production). Run the project's tests with `pytest -q`.
For PostgreSQL, set `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER` and `DATABASE_PASSWORD` (or a `DATABASE_URL`) instead of the SQLite URL.

## Creating a project

```bash
fastapi-modular create:project blog-api                          # interactive module selection (needs a terminal)
fastapi-modular create:project blog-api --modules auth,queue --yes
fastapi-modular create:project blog-api --no-interaction         # core only
```

Options: `--modules/-m` (comma-separated), `--yes/-y` (accept automatically added required dependencies, for example `auth` adds `database`),
`--no-interaction/-n`, `--path/-p` (target directory), `--force/-f` (allow an existing *empty* directory; nothing is ever overwritten).
Inside a generated project use `python manage.py <command>`; it is the same command registry with that project's settings and providers.
Scaffolding examples (run from the project root):

```bash
python manage.py make:crud Post          # model, schema, repository, service, controller, route (then register the route as the command prints)
python manage.py make:migration create_posts_table
python manage.py migrate
```

See [docs/project-generation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/project-generation.md).

## Project directory structure

`create:project blog-api --modules database,auth` generates (verified):

```text
blog-api/
├── blog_api/
│   ├── main.py               app = create_app()  (framework factory + this project's routes)
│   ├── api/                  router.py, routes/health.py
│   ├── models/               your SQLAlchemy models
│   └── modules/              per-module files, e.g. modules/auth/dependencies.py (CurrentUser, AdminUser)
├── config/settings.py        ProjectSettings(Settings), FRAMEWORK_MODULES, provider factory
├── migrations/               the project's own migration chain (+ env.py, versions/)
├── tests/                    test_health.py, test_modules.py
├── manage.py                 the framework CLI with this project's settings
├── pyproject.toml  requirements.txt  .env.example  .gitignore  README.md
```

There is no copy of the framework in the project. Generators add files such as `<package>/controllers/`, `<package>/jobs/` or `<package>/events/` as needed.

## Configuration and environment variables

Settings are a validated Pydantic model (`Settings`); a project extends it in `config/settings.py`. Precedence: real environment variables, then
`.env.<ENVIRONMENT>`, then `.env`. The complete, commented list of variables is [`.env.example`](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/.env.example). The most important:

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | `development`, `testing`, `production`, ... (production enables strict validation) |
| `FRAMEWORK_MODULES` | enabled modules, JSON (`["database","auth"]`) or CSV (`database,auth`); `[]` = core only |
| `DATABASE_URL` or `DATABASE_HOST/PORT/NAME/USER/PASSWORD` | database connection (default driver `postgresql+psycopg`) |
| `JWT_SECRET_KEY` | at least 32 characters; placeholders are rejected in production |
| `API_PREFIX`, `ENABLE_DOCS`, `CORS_ORIGINS`, `LOG_LEVEL` | HTTP surface and logging |
| `CACHE_DRIVER`, `QUEUE_DRIVER`, `SCHEDULER_LOCK_DRIVER`, `RATE_LIMIT_ENABLED`, `STORAGE_DEFAULT_DISK` | per-module drivers (see below) |

Never commit `.env`; it is git-ignored. `FRAMEWORK_MODULES` vs the older `*_ENABLED` flags: [docs/architecture/module-activation-system.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/architecture/module-activation-system.md).

## Database setup and migrations

Install the `database` extra and enable the `database` module. For PostgreSQL create a database and user, then set the `DATABASE_*` variables
(example setup commands: [detailed reference](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/framework-reference.md#postgresql-setup-ubuntu)).

Two independent migration scopes exist: **framework** (bundled revisions `0001`–`0007`, table `alembic_version`) and **project** (your
`migrations/`, own version table). One advisory lock per database serialises runners.

```bash
python manage.py db:check                         # connection check
python manage.py migrate                          # framework then project migrations (--scope framework|project|all)
python manage.py migrate:status                   # current vs latest revision (read-only)
python manage.py make:migration "add posts"       # autogenerate a project revision (--empty for a blank one)
python manage.py migrate:check --models           # validate chains, ownership, foreign keys without running anything
python manage.py rollback                         # roll back the last migration of the project scope
```

Rollback and reset ask for confirmation; framework rollback is blocked when `ENVIRONMENT=production`, and irreversible revisions are refused
before any change (framework revision `0003_hash_plaintext_passwords` is irreversible, so a rollback range that includes it is refused). Behaviour behind PgBouncer (transaction pooling) is documented in
[docs/migration-packaging.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/migration-packaging.md) and tested by the opt-in gate in [docs/integration-testing.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/integration-testing.md).

## Authentication and authorization

With the `auth` module the application exposes, under `API_PREFIX` (default `/api/v1`): `POST /auth/register`, `/auth/login`, `/auth/refresh`,
`/auth/logout`, `/auth/logout-all`, `GET /auth/me`, plus `/users` and `/roles` administration routes. Passwords are hashed with Argon2id; access and
refresh tokens are JWTs; refresh tokens can be revoked. Role-based access control uses the roles `user`, `manager`, `admin` and `super_admin`.
Protect your own routes with the generated dependencies:

```python
from blog_api.modules.auth.dependencies import AdminUser, CurrentUser

@router.get("/me")
def me(user: CurrentUser):
    return {"id": user.id, "email": user.email}

@router.get("/reports")
def reports(admin: AdminUser):          # requires the "admin" role
    ...
```

The first registered user is never promoted automatically; create the first administrator with
`python -m fastapi_modular_framework.scripts.bootstrap_super_admin` (credentials interactively or via the `BOOTSTRAP_SUPER_ADMIN_*` variables).

## Module system and optional dependencies

Modules are enabled explicitly through `FRAMEWORK_MODULES`; required dependencies are added automatically (`auth` → `database`; `scheduler` →
`database`, `queue`), optional integrations are never added. A pip extra installs packages only and never activates a module.

```bash
pip install "fastapi-modular-framework[database,auth,cache]"      # packages (after publication; from a checkout: pip install -e ".[database,auth,cache]")
# .env or config/settings.py
FRAMEWORK_MODULES=database,auth,cache
```

Unknown module names fail at startup with a hint. See [docs/module-extras.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/module-extras.md) and
[docs/architecture/module-activation-system.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/architecture/module-activation-system.md).

## Cache, events, queues, scheduler and notifications

| Module | What it provides | Drivers / needs | Commands |
|---|---|---|---|
| `cache` | `CacheManager` with prefix, TTL, JSON values, `remember()` | `memory` (default), `redis` | `cache:check` |
| `events` | per-application dispatcher, listeners, wildcards, optional auto-discovery | none | `make:event`, `make:listener`, `event:list` |
| `queue` | jobs, retries/backoff, failed-job store, worker process | `database` (default), `redis`; run `migrate` for the database driver | `make:job`, `queue:work`, `queue:failed`, `queue:retry`, `queue:forget`, `queue:flush`, `queue:check` |
| `scheduler` | cron tasks with timezones, overlap locks, history | locks: `database`, `redis`, `memory` | `schedule:list`, `schedule:run`, `schedule:work`, `schedule:check`, `schedule:history`, `schedule:clear-cache` |
| `notifications` | database, mail (SMTP), SMS, push (FCM) channels, queued delivery | `database` extra; Jinja2 / firebase-admin optional | `make:notification`, `notification:check`, `notification:channels` |

Workers (`queue:work`, `schedule:work`) run as **separate processes**, never inside the web application. Per-module configuration, code examples and
operational notes are in the [detailed reference](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/framework-reference.md) (sections *Cache*, *Events & Listeners*, *Background Jobs & Queue*,
*Task Scheduler*, *Notifications*).

## Storage and rate limiting

* **Storage** (`storage` module): `StorageManager` with named disks (`local`, `public`, `s3`), validated uploads, public vs private visibility and
  expiring signed URLs. `storage:check [--connect]`, `storage:links --create`. Guide: [docs/storage.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/storage.md).
* **Rate limiting** (`rate_limiting` module, `RATE_LIMIT_ENABLED=true`): token buckets per user or IP, stricter limits on login, `429` with `Retry-After`,
  `memory` (per process) or `redis` driver, trusted-proxy handling. `rate-limit:check`. Guide: [docs/rate_limiting.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/rate_limiting.md).

## Testing utilities

`fastapi_modular_framework.testing` builds isolated applications and databases for your tests (never imported by production code):

```python
from fastapi.testclient import TestClient
from fastapi_modular_framework.testing import close_test_application, create_test_application

app = create_test_application(database_url="sqlite:///:memory:", testing=True)
try:
    assert TestClient(app).get("/api/v1/health").status_code == 200
finally:
    close_test_application(app)
```

It also provides `authenticated_client`, `AuthHelper`, `TestDatabase`, assertions and fakes (`FakeCache`, `FakeQueue`, `FakeStorage`, ...). Guide:
[docs/testing.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/testing.md). Run the framework's own suite with `pip install -e ".[dev]"` then `pytest -q` (SQLite; no Docker or PostgreSQL needed).

## CLI command reference

`fastapi-modular --help` lists the commands of the modules enabled in the current project (46 with every module). `fastapi-modular list` and
`python manage.py list` print them too. Each command supports `--help`.

| Area | Commands |
|---|---|
| General | `list`, `version`, `create:project`, `make` (interactive menu) |
| Scaffolding | `make:controller`, `make:model`, `make:service`, `make:repository`, `make:crud`, `make:resource`, `make:middleware`, `make:provider`, `make:command`, `make:event`, `make:listener`, `make:job`, `make:notification` |
| Database | `db:check`, `make:migration`, `migrate`, `migrate:status`, `migrate:history`, `migrate:check`, `rollback`, `migrate:reset` |
| Health | `health` (read-only framework health check), `check --deploy` (deployment readiness) |
| Cache / events | `cache:check`, `event:list` |
| Queue | `queue:work`, `queue:failed`, `queue:retry`, `queue:forget`, `queue:flush`, `queue:check` |
| Scheduler | `schedule:list`, `schedule:run`, `schedule:work`, `schedule:check`, `schedule:history`, `schedule:clear-cache` |
| Notifications | `notification:check`, `notification:channels` |
| Storage / rate limiting | `storage:check`, `storage:links`, `rate-limit:check` |

Commands marked dangerous in their help (`migrate:reset`, `queue:flush`, `schedule:clear-cache`) ask for confirmation. Exit status is `0` on success and non-zero on failure or refusal
(`2` for invalid options). Naming conventions and how to add your own command: [detailed reference](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/framework-reference.md#command-line-interface-managepy).

## Deployment and production readiness

```bash
ENVIRONMENT=production python manage.py check --deploy     # read-only readiness check; never prints secrets or connection URLs
```

Checklist (all enforced or reported by the framework): `ENVIRONMENT=production`; a random `JWT_SECRET_KEY` of at least 32 characters; API docs are
off by default in production; explicit `CORS_ORIGINS`; rate limiting enabled with the `redis` driver when several workers run; process-local drivers
(memory cache/locks) avoided for multi-worker deployments; migrations applied by a deploy step (`python manage.py migrate`), never at startup;
queue and scheduler workers run as separate supervised processes. Serve the app with Uvicorn, for example `uvicorn blog_api.main:app --host 0.0.0.0 --port 8000`
behind your reverse proxy. Full guide: [DEPLOYMENT_CHECK_GUIDE.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/DEPLOYMENT_CHECK_GUIDE.md).

## Security guidelines

* Keep secrets in the environment or an untracked `.env`; never commit them. The deployment check and the migration commands never print secrets or connection URLs.
* Use a strong `JWT_SECRET_KEY`, enable rate limiting for authentication, and configure trusted proxies explicitly before trusting `X-Forwarded-For`.
* Production settings are validated at startup (placeholder secrets and unsafe values are rejected); run `check --deploy` in CI/CD.
* Never edit a shipped framework migration; add a new revision. Back up before `rollback` or `migrate:reset`.
* Report vulnerabilities **privately**, following [SECURITY.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/SECURITY.md); do not open public issues for them. Past audit notes: [SECURITY_AUDIT.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/SECURITY_AUDIT.md), [SECURITY_FIXES.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/SECURITY_FIXES.md).

## Documentation

| Topic | Document |
|---|---|
| Installation | [docs/installation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/installation.md), [docs/development-installation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/development-installation.md) |
| Project generation | [docs/project-generation.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/project-generation.md) |
| Modules and extras | [docs/module-extras.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/module-extras.md), [docs/architecture/](https://github.com/vengadeshwaran/fastapi-modular-framework/tree/main/docs/architecture) |
| Migrations (scopes, locking, PgBouncer) | [docs/migration-packaging.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/migration-packaging.md) |
| Packaging and versioning | [docs/packaging.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/packaging.md), [docs/versioning.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/versioning.md) |
| Testing | [docs/testing.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/testing.md), [docs/integration-testing.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/integration-testing.md) |
| Storage, rate limiting | [docs/storage.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/storage.md), [docs/rate_limiting.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/rate_limiting.md) |
| Detailed per-module reference | [docs/framework-reference.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/docs/framework-reference.md) |
| Deployment check | [DEPLOYMENT_CHECK_GUIDE.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/DEPLOYMENT_CHECK_GUIDE.md) |
| Development history and verification evidence | `STEP_*.md` at the repository root and `docs/phase-*/` |

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/CODE_OF_CONDUCT.md); use the issue and pull request templates.
Quick setup: `pip install -e ".[dev]"` then `pytest -q`.

## License

Licensed under the [Apache License, Version 2.0](https://github.com/vengadeshwaran/fastapi-modular-framework/blob/main/LICENSE). Copyright 2026 Vengadeshwaran.
