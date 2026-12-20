# FastAPI Modular Framework: detailed reference

> **Detailed reference (kept from the 1.0 development documentation).** The project overview, installation and quick start are in the
> [README](../README.md). This page keeps the long per-module reference. Path conventions used below: `src/fastapi_modular_framework/...` is the
> framework package; **`<package>/...` is the Python package of a generated project** (for example `blog_api/` for
> `fastapi-modular create:project blog-api`). Older text that said `app/...` has been updated accordingly. Installed projects use the
> `fastapi-modular` command or their own `manage.py`; `pip install -r requirements*.txt` below applies to a checkout of this repository.
> See also `docs/installation.md`, `docs/development-installation.md`, `docs/module-extras.md`, `docs/project-generation.md`,
> `docs/packaging.md`, `docs/versioning.md` and `docs/migration-packaging.md`.


A modular, production-conscious Python backend built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **Argon2id**, and **PostgreSQL**, following a Laravel-inspired layered architecture.

## Technology Stack

- **Python**: 3.12+
- **FastAPI**: Web framework
- **Uvicorn**: ASGI server
- **Pydantic v2 / pydantic-settings**: Validation and environment configuration
- **PostgreSQL**: Relational database
- **SQLAlchemy 2.0 + psycopg (3.x)**: ORM and database driver
- **Alembic**: Database schema migrations
- **argon2-cffi**: Argon2id password hashing
- **Pytest**: Automated testing

## PostgreSQL Setup (Ubuntu)

### 1. Install PostgreSQL

```bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
```

### 2. Start PostgreSQL Service

```bash
sudo systemctl start postgresql
sudo systemctl enable postgresql
```

*(If running without systemd, use `sudo pg_ctlcluster 18 main start` or `sudo service postgresql start`.)*

### 3. Configure Database User and Create Database

```bash
sudo -u postgres psql
```

```sql
ALTER USER postgres WITH PASSWORD 'your_password';
CREATE DATABASE fastapi_learning;
\q
```

## Installation & Configuration

### 1. Create and Activate Virtual Environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 2. Install Dependencies

Runtime dependencies:

```bash
pip install -r requirements.txt
```

Development & test dependencies:

```bash
pip install -r requirements-dev.txt
```

### 3. Environment Configuration

```bash
cp .env.example .env
```

Update `.env` with your PostgreSQL credentials (`DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`).

## Framework Architecture

The project is a small Laravel-inspired framework: **reusable core** in `src/fastapi_modular_framework/framework/`, **application wiring** in `src/fastapi_modular_framework/core/` and `src/fastapi_modular_framework/providers/`, and **business code** in the existing layers (routes → controllers → services → repositories → models).

```text
src/fastapi_modular_framework/
├── main.py                 # canonical entry point: app = create_application()
├── core/
│   ├── application.py      # create_application(): the single bootstrap function
│   ├── config.py           # Pydantic Settings (typed, validated, env-aware)
│   ├── middleware.py       # centralized middleware registration + documented order
│   ├── security.py         # password hashing / JWT
│   └── database.py
├── framework/              # reusable, app-agnostic building blocks
│   ├── container.py        # DI container (singleton / transient / scoped)
│   ├── integration.py      # inject(Token) -> FastAPI Depends
│   ├── provider.py         # ServiceProvider + ProviderRegistry
│   ├── exceptions.py       # AppException hierarchy
│   ├── exception_handlers.py
│   ├── middleware.py       # RequestID, RequestLogging(+timing), SecurityHeaders
│   └── logging.py          # console/JSON formatters, request-ID, redaction
├── providers/              # Core, Database, Authentication service providers
├── api/                    # router.py (central registration), routes/
├── database/               # base.py (Base), session.py (engine/session factories, get_db)
├── controllers/ services/ repositories/ models/ schemas/ dependencies/
```

Dependencies point one way: application code depends on `framework/`; `framework/` never depends on business code.

### Application bootstrap

`create_application(settings=None)` performs, in order: load settings → configure logging → create FastAPI + container → register & boot providers → register exception handlers → register middleware → register routers. `src/fastapi_modular_framework/main.py` is the **only** entry point (`uvicorn fastapi_modular_framework.main:app`) and is just `app = create_application()`; do not define other `FastAPI(...)` apps. Tests can build isolated apps:

```python
app = create_application(make_settings(ENVIRONMENT="testing"))
```

### Dependency Injection

Bind with explicit factories; resolve with a container or FastAPI's `Depends`.

```python
container.singleton(Clock, lambda r: SystemClock())             # one per container
container.transient(Token, lambda r: Token())                   # new every time
container.scoped(UserService, lambda r: UserService(r.resolve(UserRepository)))  # one per request
```

```python
@router.get("/users/count")
def count(service: UserService = Depends(inject(UserService))):
    ...
```

- Circular chains raise `CircularDependencyError: A -> B -> A`; missing bindings name the requiring service.
- Singletons cannot depend on scoped services (`ScopeRequiredError`).
- Generator factories get cleanup when the scope closes (the `Session` binding works this way).
- Tests: `container.override(UserService, instance=fake)` or `with container.overriding(...)`. FastAPI's `app.dependency_overrides` keeps working for `get_db`.

**Database lifecycle.** There is no global engine. `DatabaseServiceProvider` builds an `Engine` and `sessionmaker` from *that application's* `Settings` (lazily, on first use — importing or bootstrapping opens no connection) and binds a request-scoped `Session`. `get_db` resolves the session from the current app's container, so two apps in one process can use different databases. On shutdown (FastAPI lifespan) providers' `shutdown()` hooks run in reverse order and the engine is disposed; `Container.close()` releases singleton generator resources. Scripts build their own engine: `create_db_engine(get_settings())`.

Scopes are thread-safe: each `Scope` has its own lock, so a scoped service is built exactly once per scope even under concurrent resolution, cleanup runs exactly once, and resolving from a closed scope raises `ScopeClosedError`.

Existing routes still use `Depends(get_db)` and build services by hand; migrating them to `inject()` is optional and incremental.

### Service Providers

```python
class BillingServiceProvider(ServiceProvider):
    def register(self) -> None:          # bind only; never resolve here
        self.container.scoped(InvoiceService, lambda r: InvoiceService(r.resolve(Session)))
    def boot(self) -> None:              # all providers registered; safe to resolve
        ...
```

Lifecycle: every provider's `register()` runs in order, then every `boot()`; on shutdown every `shutdown()` runs in reverse order (a failing one never blocks the others). A provider class can only be registered once. Add new providers to `PROVIDERS` in `src/fastapi_modular_framework/providers/__init__.py`.

### Configuration

All settings live in `src/fastapi_modular_framework/core/config.py` (Pydantic Settings). Load order: `.env`, then `.env.<ENVIRONMENT>` (e.g. `.env.production`), then real environment variables. `ENVIRONMENT` is one of `development`, `testing`, `staging`, `production`. In **production** startup fails if the JWT secret is a placeholder, `DEBUG` is on, no DB password/URL is set, or CORS is `*`. Secrets are `SecretStr`; `repr(settings)` and `settings.safe_summary()` never include them. New variables: `LOG_LEVEL`, `LOG_FORMAT` (`auto|console|json`), `ENABLE_DOCS`, `CORS_ORIGINS` (comma-separated), `CORS_ALLOW_CREDENTIALS`.

### Exception handling

Raise `ResourceNotFoundException`, `AuthenticationException`, `AuthorizationException`, `ConflictException`, `ValidationException`, `DatabaseException` (or subclass `AppException`) anywhere. Every error returns:

```json
{"success": false, "message": "Resource not found", "error_code": "RESOURCE_NOT_FOUND", "details": null, "detail": "Resource not found"}
```

`detail` is kept for backward compatibility with the previous `{"detail": ...}` contract. Existing `HTTPException`s are mapped into the same envelope: 4xx string details are kept (redacted); **5xx details are never echoed** (generic message, original logged); dict/list details are sanitized into JSON-safe `details` (sensitive keys masked, arbitrary objects replaced by `<TypeName>`). For safe, intentional 5xx messages raise `DatabaseException` or another `AppException`. Validation errors keep `loc`/`msg`/`type` per field but drop the submitted `input`. Database and unexpected errors return a generic message; the traceback goes to the logs only.

### Middleware

Execution order (outermost first): **RequestID → RequestLogging (+ `X-Process-Time`) → SecurityHeaders → CORS (only if `CORS_ORIGINS` set)**. Registered once, in `src/fastapi_modular_framework/core/middleware.py`; registering the same name twice raises. Request logs contain method, path, status and duration only — never query strings, headers or bodies. Unhandled 500s are answered by Starlette's outermost layer, so they carry `X-Request-ID` but not the security headers.

### Logging

`configure_logging()` uses the standard library. `LOG_FORMAT=auto` gives readable console logs in development/testing and JSON lines otherwise. Every record includes the request ID (`X-Request-ID`, accepted from the client only if it is a safe token). Both formatters redact messages **and exception tracebacks** (passwords, tokens, `Authorization` values, API keys, JWTs, DB URL credentials) on a copy of the record, so shared `LogRecord`s and other handlers are never mutated. Uvicorn's access log is replaced by the request logger (which omits query strings).

### Testing the framework

```bash
pip install -r requirements-dev.txt
pytest                      # full suite (SQLite in memory; no PostgreSQL needed)
pytest tests/test_container.py tests/test_providers.py tests/test_config.py
pytest tests/test_bootstrap.py tests/test_exception_handling.py tests/test_middleware.py tests/test_logging.py
pytest tests/test_database_lifecycle.py tests/test_entrypoint.py
```

Framework tests build apps with `tests/helpers.make_settings()`, which ignores `.env` files.

## Command Line Interface (`manage.py`)

An Artisan-inspired CLI built on **Typer** (already installed with FastAPI's tooling; declared in `requirements.txt`). Run it from the project root (subdirectories also work — the root is found by locating `manage.py`):

```bash
python manage.py --help
python manage.py list
python manage.py version
```

### Commands

| Command | Creates |
|---|---|
| `make:controller ProductController` | `src/fastapi_modular_framework/controllers/product_controller.py` |
| `make:model Product` | `src/fastapi_modular_framework/models/product.py` |
| `make:service ProductService` | `src/fastapi_modular_framework/services/product_service.py` |
| `make:repository ProductRepository` | `src/fastapi_modular_framework/repositories/product_repository.py` |

Database and migration commands are documented in [Database & Migration Commands](#database--migration-commands).

```bash
python manage.py make:controller ProductController
```

```text
✔ Controller created successfully!

File:
src/fastapi_modular_framework/controllers/product_controller.py
```

What gets generated (all follow the existing code in the project):

- **Controller** – function-based module like `user_controller.py` (`list_products_controller`, `get_product_controller`, `create_…`, `update_…`, `delete_…`) with `NotImplementedError` stubs.
- **Model** – SQLAlchemy 2.0 `Mapped[...]` class on the existing `fastapi_modular_framework.database.base.Base`, with `id`, `created_at`, `updated_at` (like `User`). Add it to `src/fastapi_modular_framework/models/__init__.py` so Alembic autogenerate sees it (the command prints this hint). It never writes migrations.
- **Repository** – takes a `Session`, full CRUD with `DatabaseOperationError` handling when `src/fastapi_modular_framework/models/<name>.py` exists; otherwise a minimal skeleton plus a note.
- **Service** – business-logic stubs; constructor-injected with `<Name>Repository` when that repository exists, standalone otherwise.

### Naming conventions

Input may be `Product`, `product`, `ProductService`, `product_service` or `product-service`; the suffix is optional and case-insensitive. Classes are PascalCase, files snake_case (`ProductCategory` → `product_category_service.py`), tables are the pluralized snake name (`product_categories`). Names containing `/`, `\`, `.`, spaces-only/empty, digits first, or Python keywords are rejected (exit code 2).

### Safety and exit codes

- Existing files are **never overwritten silently**: the command stops with a warning (exit 1). Use `--force` / `-f` to overwrite:

  ```bash
  python manage.py make:service ProductService --force
  ```

- Output paths are resolved and must stay inside the project (symlink escapes are refused); only the one requested file is written.
- Exit codes: `0` success, `1` operation failed (file exists, not in a project), `2` invalid input / unknown command.

### Adding a new command

1. Create `src/fastapi_modular_framework/cli/commands/hello.py`:

   ```python
   import typer
   from fastapi_modular_framework.cli.commands.spec import CommandSpec

   def hello(name: str = typer.Argument(...)) -> None:
       """Greet someone."""
       typer.echo(f"Hello {name}")

   SPEC = CommandSpec(name="hello", callback=hello, help="Greet someone.")
   ```

2. Add `hello.SPEC` to `COMMANDS` in `src/fastapi_modular_framework/cli/registry.py`. It now shows up in `--help` and `list`. Use `group="demo"` to nest it as `python manage.py demo hello`.

New file generators subclass `BaseGenerator` (`src/fastapi_modular_framework/cli/generators/`): set `directory`, `suffix`, `template_name()` and add a `*.py.tpl` template using `{{ variable }}` placeholders (`name`, `class_name`, `snake`, `plural`, `human`, `table_name`).

### Project settings and providers in the CLI

A generated project's `manage.py` sets `FRAMEWORK_SETTINGS_FACTORY=config.settings:get_project_settings` (a real environment
variable wins) so every command (`queue:work`, `schedule:run`, `schedule:work`, `event:list`, ...) loads the project's settings,
its resolved `FRAMEWORK_MODULES` and, through `FRAMEWORK_PROVIDER_FACTORY`, its project providers. Without these variables the
CLI behaves exactly as before. See `docs/architecture/module-scaffolding.md`.

### CLI layout

```text
manage.py
src/fastapi_modular_framework/cli/
├── main.py            # create_cli() / main()
├── registry.py        # single place commands are registered
├── commands/          # one module per command (+ spec.py, make_common.py)
├── generators/        # base.py, components.py, file_generator.py, template_engine.py
├── templates/         # *.py.tpl
└── utils/             # naming.py, paths.py, console.py, errors.py
```

Tests: `pytest tests/test_cli.py tests/test_cli_generators.py` (generation tests run in temporary directories only).

## Database & Migration Commands

The CLI is a thin, friendly wrapper around **Alembic, which remains the migration engine**. The framework's own migrations are bundled in the package (seven revisions, `0001`–`0007`, in the `alembic_version` table) and are never edited; a project may add its own chain in `migrations/` with its own version table (no `alembic.ini` is needed). Commands use the application's database settings (`DATABASE_URL` / `DATABASE_*` via Pydantic Settings); nothing re-implements migrations or executes custom SQL. Revision `0003` (password hashing) is **irreversible**: a rollback cannot go below it.

| Command | What it does | Alembic API |
|---|---|---|
| `make:migration MESSAGE` | Create a revision (autogenerates from models; `--empty` for a blank one) | `command.revision` |
| `migrate` | Apply pending migrations | `command.upgrade(…, "head")` |
| `migrate:status` | Current vs. latest revision, applied/pending lists, branches (read-only) | `MigrationContext`, `ScriptDirectory` |
| `migrate:history` | Order, revision, parent(s), message (no DB needed) | `ScriptDirectory.walk_revisions` |
| `migrate:check [--scope] [--models] [--offline] [--json]` | Validate configuration, revision chains, table ownership, foreign keys and database state without running anything (exit 1 on any error) | static `ast` analysis, read-only `SELECT` |
| `rollback [--steps N] [--yes]` | Roll back one migration (default) after confirmation | `command.downgrade(…, "-N")` |
| `migrate:reset [--yes]` | **Dangerous**: downgrade everything to base | `command.downgrade(…, "base")` |
| `db:check` | Connect and run `SELECT 1` | SQLAlchemy |

### Typical workflow

```bash
python manage.py make:model Product                 # 1. generate the model
#    add it to src/fastapi_modular_framework/models/__init__.py so Alembic sees it, then add columns
python manage.py make:migration create_products_table   # 2. autogenerate a revision
#    review the generated file in migrations/versions/ before running it!
python manage.py migrate:status                     # 3. see what is pending
python manage.py migrate                            # 4. apply
python manage.py db:check                           # sanity-check connectivity
```

```text
$ python manage.py migrate:status
Database Migration Status
Current Revision: 0003_hash_plaintext_passwords
Latest Revision: 0004_rbac_refresh_tokens
Applied Migrations: 3
Pending Migrations: 1
Pending:
  → 0004_rbac_refresh_tokens  add rbac roles, user_roles, and refresh_tokens tables
Status: Pending migrations available.
```

- **Message rules**: letters, digits, spaces, `_`, `-` (max 100 chars), e.g. `create_products_table`. Anything else exits with code 2 and writes nothing.
- **Project migrations**: in a project with a database module, `make:migration` writes into the project's own `migrations/` directory (initialised by `create:project`, or by the first `make:migration` of an older project) and `migrate`, `migrate:status` and `migrate:history` accept `--scope framework|project|all`. See `docs/migration-packaging.md`.
- **Autogenerate** compares models with the live database, so the database must be reachable and up to date (`migrate` first). Use `--empty` to write a blank revision offline. Always review autogenerated migrations.
- **`migrate` refuses** to run when history has multiple heads (merge with `alembic merge heads`) or the database points at a revision this project doesn't have.
- **`migrate --sql` is not offered**: migration `0003` hashes existing plaintext passwords and deliberately rejects Alembic's offline mode.
- **History**: `python manage.py migrate:history` prints `order. revision <- parent  message [head]` and flags merge points and multiple heads.

### Rolling back

With project migrations configured, `rollback` and `migrate:reset` act on the **project** scope by default (`--scope framework` for the framework; `--to REVISION` for an explicit earlier revision). Framework rollback is blocked in production, and a production project rollback needs `--yes --confirm-revision <target>` (or the typed target). See `docs/migration-packaging.md`.

PostgreSQL and PgBouncer behaviour is tested by an opt-in Docker gate (`python tools/run_integration_tests.py`; plain `pytest tests` never needs Docker). See `docs/integration-testing.md`.

```bash
python manage.py rollback            # asks for confirmation, undoes exactly one migration
python manage.py rollback --yes      # non-interactive
python manage.py rollback --steps 2
```

It prints the target revision first. Declining, or running without a terminal and without `--yes`, changes nothing (exit 1). Rolling back may drop tables/columns **and their data**, and some migrations are irreversible — `0003_hash_plaintext_passwords` (password hashing) cannot be undone, so rolling back past `0004` stops there with an error. On PostgreSQL a failed migration run is rolled back as a whole transaction; SQLite does not support transactional DDL, so failures there can leave partial changes.

### ⚠ `migrate:reset` — dangerous

```bash
python manage.py migrate:reset            # prints a warning, asks y/N, then you must type "reset"
python manage.py migrate:reset --yes      # explicit non-interactive confirmation
```

This **downgrades every migration to an empty schema**, dropping every migrated table and all its data. It is *not* `rollback` (one step) and *not* a database drop: it never drops the database or schema itself, never deletes migration files, and never runs automatically. It only runs each migration's own `downgrade()` through Alembic, so irreversible migrations (here `0003`) stop it part-way. It is **disabled when `ENVIRONMENT=production`**. Back up first.

### Safety notes

- No command prints connection URLs or driver error text; failures show a generic, credential-free message and a non-zero exit code (`1` operation failed, `2` invalid input).
- `migrate:status`, `migrate:history`, `migrate:check` and `db:check` never modify the database; `migrate:check` never imports revision files or runs `upgrade()`/`downgrade()` (see `docs/migration-packaging.md`).
- Tests (`tests/test_migration_cli.py`) run against throw-away SQLite projects and never touch your real database or your `migrations/versions/`.

## Scaffolding, Interactive Generator & Health Check

### Full command reference

| Command | What it does |
|---|---|
| `make:controller` / `make:model` / `make:service` / `make:repository` `Name` | Single-component generators (see above) |
| `make:crud Name` | Model, schema, repository, service, controller and API route in one go |
| `make:resource Name` | Pydantic v2 schemas only (`Create`, `Update`, `Response`, `ListResponse`) |
| `make:middleware Name` | Pure-ASGI middleware class in `<package>/middleware/` |
| `make:provider Name` | Service provider with `register` / `boot` / `shutdown` in `src/fastapi_modular_framework/providers/` |
| `make:command Name` | New CLI command module in `src/fastapi_modular_framework/cli/commands/` |
| `make [TYPE] [NAME]` | Interactive menu (or scriptable `make crud Product`) |
| `health` | Read-only project/framework health check |
| `make:migration`, `migrate`, `migrate:status`, `migrate:history`, `migrate:check`, `rollback`, `migrate:reset`, `db:check` | Migration commands (see above) |

Every generator accepts `--force` / `-f`. Without it, an existing file is never touched (exit code `1`). Nothing generated here is registered automatically — you stay in control of what is wired into the app.

### CRUD module

```bash
python manage.py make:crud Product
```

```text
Creating CRUD module: Product

[OK] Model created
     src/fastapi_modular_framework/models/product.py
[OK] Schema created
     src/fastapi_modular_framework/schemas/product.py
[OK] Repository created
     src/fastapi_modular_framework/repositories/product_repository.py
[OK] Service created
     src/fastapi_modular_framework/services/product_service.py
[OK] Controller created
     src/fastapi_modular_framework/controllers/product_controller.py
[OK] API route created
     src/fastapi_modular_framework/api/routes/products.py

✔ CRUD module generated successfully.
```

It follows the existing user-CRUD conventions: function-based controller → service → repository, `DatabaseOperationError` mapped to `DatabaseException`, missing rows mapped to 404, and the route uses `Depends(get_db)`. Default fields are `name` and `description` plus the timestamps — edit the model and schemas afterwards.

All-or-nothing: if **any** target file already exists (and `--force` is not given) the command lists them all and writes nothing.

**Route authorization defaults:** list and get require a logged-in user; create and update require `admin` or `super_admin`; delete requires `super_admin`. Change these in the generated route file.

**Wiring it up** (the command prints these notes; none of it is automatic):

1. Import the model in `src/fastapi_modular_framework/models/__init__.py` so Alembic autogenerate sees it, then `python manage.py make:migration create_products_table`, review the file and `python manage.py migrate`.
2. Register the router in `src/fastapi_modular_framework/api/router.py`: import it (`from fastapi_modular_framework.api.routes.products import router as products_router`) and add `products_router` to the tuple in `register_routers`.

The list endpoint returns a plain list (like the user routes). `ProductListResponse` (`items`, `total`) is provided for when you add pagination.

### Resource schemas

```bash
python manage.py make:resource Product
```

Creates `src/fastapi_modular_framework/schemas/product.py` with `ProductCreate`, `ProductUpdate` (rejects an empty body and explicit `null` for required fields), `ProductResponse` (`from_attributes`) and `ProductListResponse`. `Response` uses an explicit allow-list of fields, so adding a sensitive column (e.g. `password_hash`) to the model never leaks it.

### Middleware, provider and command generators

```bash
python manage.py make:middleware RequestLogger   # <package>/middleware/request_logger.py -> RequestLoggerMiddleware
python manage.py make:provider PaymentProvider   # src/fastapi_modular_framework/providers/payment.py -> PaymentServiceProvider
python manage.py make:command SendReport         # src/fastapi_modular_framework/cli/commands/send_report.py -> send:report
```

`Payment`, `PaymentProvider` and `PaymentServiceProvider` all produce the same provider, so you cannot create it twice by accident. To enable each one:

- **Middleware** – add a `MiddlewareSpec` for it in `src/fastapi_modular_framework/core/middleware.py`.
- **Provider** – add the class to `PROVIDERS` in `src/fastapi_modular_framework/providers/__init__.py`.
- **Command** – add `send_report.SPEC` to `COMMANDS` in `src/fastapi_modular_framework/cli/registry.py`, then `python manage.py send:report --help`.

### Interactive generator

```bash
python manage.py make
```

Shows a numbered menu — 1 Controller, 2 Model, 3 Service, 4 Repository, 5 CRUD Module, 6 Resource, 7 Middleware, 8 Service Provider, 9 Custom Command — and asks for the name. Enter the number or the name (`crud`). Invalid input is reported and asked again (three attempts, then exit `2`). `Ctrl+C` prints `Cancelled. Nothing was generated.` and exits `130`.

It never hangs in scripts or CI: with no terminal it prints the menu and exits `2`. The non-interactive form always works: `python manage.py make crud Product --force`.

### Health check

```bash
python manage.py health
```

```text
Framework Health Check

[OK] Python Environment
[OK] Configuration
[OK] Project Structure
[OK] Framework Components
[OK] Database Connection
[OK] Alembic Configuration
[OK] Migration Status

Overall Status: HEALTHY
```

Each check is `[OK]`, `[WARN]`, `[FAIL]` or `[SKIP]` (skipped because a prerequisite failed). Pending migrations or a missing `.env` are warnings (`DEGRADED`, exit `0`); any failure is `UNHEALTHY` and exits `1`, so it is usable in CI and deploy scripts. It is strictly read-only — it never runs migrations or creates tables — and output never contains passwords, database URLs, setting values or stack traces (invalid settings are reported by field name only).

### Generated folder structure

```text
<package>/                           # e.g. blog_api/
├── api/routes/products.py            # make:crud
├── controllers/product_controller.py # make:crud / make:controller
├── models/product.py                 # make:crud / make:model
├── schemas/product.py                # make:crud / make:resource
├── repositories/product_repository.py
├── services/product_service.py
├── middleware/request_logger.py      # make:middleware (+ __init__.py if missing)
├── providers/payment.py              # make:provider
└── cli/commands/send_report.py       # make:command
```

### Customization

- Templates live in `src/fastapi_modular_framework/cli/templates/` (`scaffold/` holds the CRUD, schema, middleware, provider and command templates). They use `{{ variable }}` placeholders (`name`, `class_name`, `snake`, `plural`, `human`, `table_name`, `title`, `plural_title`, `route_prefix`, `command_name`); an unknown placeholder is an error, never silently blank.
- Change the default CRUD fields by editing `scaffold/model_crud.py.tpl` and `scaffold/schema.py.tpl`.
- Tests: `pytest tests/test_cli_phase3.py` (temporary directories only).

## Cache

A driver-based cache with one public API. Application code depends on `CacheManager`; the driver (memory or Redis) is chosen by configuration and can be swapped without touching callers.

```text
src/fastapi_modular_framework/cache/
├── contracts.py       # CacheDriver - the byte-level driver interface
├── manager.py         # CacheManager - the public API (prefix, TTL, JSON, remember)
├── serialization.py   # JSON (never pickle)
├── exceptions.py      # CacheException hierarchy (safe, secret-free messages)
├── factory.py         # settings -> driver -> manager
└── drivers/
    ├── memory_driver.py   # default; thread-safe, bounded, per-application store
    └── redis_driver.py    # optional; lazy connection, prefix-scoped clear
src/fastapi_modular_framework/providers/cache.py     # CacheServiceProvider (DI + shutdown)
```

### Supported drivers and installation

| Driver | Needs | Use for |
|---|---|---|
| `memory` (default) | nothing | development, tests, single-process apps. Not shared between workers; lost on restart. |
| `redis` | `pip install redis` (or `pip install -r requirements-redis.txt`) and a Redis server | multiple workers/servers, persistence across restarts |

Redis is **optional**: the `redis` package is imported only when the Redis driver is first used, so the memory driver works with neither the package nor a server. Nothing connects at startup; the Redis connection is opened on the first cache operation.

### Configuration (`.env`)

```env
CACHE_DRIVER=memory          # memory | redis
CACHE_PREFIX=my_framework    # prepended to every key: "my_framework:<key>"
CACHE_DEFAULT_TTL=300        # seconds, used when set()/remember() get no ttl
CACHE_MEMORY_MAX_ITEMS=10000 # memory driver capacity (oldest entries are evicted)
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0
REDIS_PASSWORD=              # kept as a secret; never logged or shown
REDIS_SOCKET_TIMEOUT=5       # seconds, applies to connecting and to each command
```

Invalid values (unknown driver, prefix with spaces or `:`, TTL `0`, port `0`, …) fail validation at startup like every other setting.

### Usage

```python
from fastapi_modular_framework.cache import CacheManager

cache.set("user:42", {"name": "Ada"})            # default TTL
cache.set("token", "abc", ttl=60)                # 60 seconds
cache.set("config", {...}, ttl=None)             # never expires
cache.get("user:42")                             # {"name": "Ada"} (None if missing)
cache.get("missing", "fallback")                 # "fallback"
cache.has("user:42")                             # True (a cached None counts)
cache.delete("user:42")                          # True if it existed
cache.clear()                                    # removes this prefix only
cache.increment("page:hits")                     # 1, 2, 3 ... (atomic)
cache.decrement("stock:7", 2)

report = cache.remember("report:2024", lambda: build_report(), ttl=600)
```

- **Keys**: letters, digits and `_ - . : / @`, up to 200 characters. Anything else (spaces, wildcards, control characters) raises `InvalidCacheArgumentError`.
- **TTL**: positive seconds (fractions allowed), `None` = no expiry, omitted = `CACHE_DEFAULT_TTL`. `0`, negatives, `NaN`, booleans and strings are rejected.
- **Values**: JSON-compatible only (`None`, `bool`, `int`, `float`, `str`, `list`, `dict` with string keys). Tuples come back as lists. Anything else raises `CacheSerializationError`; convert models first (`model.model_dump(mode="json")`). JSON is used instead of pickle so a shared Redis can never feed your app executable data.
- **Counters**: `increment`/`decrement` are atomic on both drivers (a lock in memory, a Lua script in Redis). `ttl` is applied only when the counter has no expiry yet, so a counter's window is never extended by later increments. Incrementing a non-integer value raises `InvalidCacheArgumentError`.
- The API is **synchronous**. Use it from `def` endpoints/services; from `async def` code wrap calls in `run_in_threadpool`.

### `remember()` and concurrency

`remember(key, callback, ttl)` returns the cached value or runs `callback`, stores its result and returns it.

- Concurrent callers **in the same process** asking for the same missing key are serialized by a per-key lock: the callback runs once and the others reuse the result (stampede protection). Different keys never block each other.
- It is **not atomic across processes or servers**, not even with Redis. Two workers that miss at the same moment can both run the callback; the last write wins. Keep callbacks idempotent.
- If the callback raises, nothing is cached and the exception propagates. A cached `None` is a hit.
- The callback runs while the key's lock is held: do not call `remember()` for the same key inside it.

### Dependency injection

`CacheServiceProvider` (in `PROVIDERS`) binds `CacheManager` as a lazily created singleton **per application**. Each application builds its own driver, so two apps in one process never share cache entries, and shutting one down does not affect the other.

```python
from fastapi import Depends
from fastapi_modular_framework.cache import CacheManager
from fastapi_modular_framework.framework.integration import inject

@router.get("/stats")
def stats(cache: CacheManager = Depends(inject(CacheManager))):
    return {"hits": cache.increment("stats:hits")}

# In a provider / service:
container.singleton(ReportService, lambda r: ReportService(r.resolve(CacheManager)))
```

In tests swap it with `app.state.container.override(CacheManager, lambda _: CacheManager(MemoryDriver(), prefix="test"))`. On application shutdown the driver is closed (Redis connections released, memory entries dropped).

### Errors

All cache errors derive from `CacheException` (an `AppException`, so they use the standard error envelope) and carry fixed messages that never contain values, passwords or server text; the original error is chained as `__cause__`.

| Exception | When | HTTP |
|---|---|---|
| `CacheConnectionError` | Redis unreachable / timed out | 503 |
| `CacheOperationError` | Redis rejected a command | 500 |
| `CacheDriverUnavailableError` | `redis` package not installed | 500 |
| `CacheSerializationError` | value not JSON-compatible, or a stored entry is corrupt | 500 |
| `InvalidCacheArgumentError` | bad key, TTL, amount, or incrementing a non-integer | 500 (it is a `ValueError`) |

The cache never hides failures: a Redis outage raises instead of silently behaving like a miss. If your feature can work without the cache, catch `CacheConnectionError` where you call it.

### CLI

```bash
python manage.py cache:check
```

```text
Cache Check

Driver: redis
Prefix: my_framework
Default TTL: 300s
Redis: localhost:6379 (db 0)
Connection: OK

Overall Status: HEALTHY
```

Read-only (a Redis `PING`; nothing is stored), exits `1` with a safe message on failure, and never prints the password.

### Redis setup

```bash
sudo apt install redis-server && sudo systemctl enable --now redis-server   # Ubuntu
redis-cli ping                                                               # PONG
pip install -r requirements-redis.txt
# .env: CACHE_DRIVER=redis  (+ REDIS_PASSWORD if requirepass is set)
python manage.py cache:check
```

For production set a password and bind Redis to a private interface. Several applications can share one Redis safely when each uses a different `CACHE_PREFIX`; `clear()` only deletes keys under its own prefix (it never runs `FLUSHDB`).

### Testing

```bash
pytest tests/test_cache.py                       # no Redis needed (uses a fake client)
CACHE_TEST_REDIS_HOST=127.0.0.1 CACHE_TEST_REDIS_PORT=6379 pytest -m integration tests/test_cache.py
```

The integration tests need `pip install redis` and a reachable server (they use database 15 and a throw-away prefix, and are skipped otherwise).

### Known limitations

- `remember()` is not atomic across processes (see above); the memory driver is per process.
- No tagging, no pipelines/bulk operations and no async API yet.
- The memory driver evicts the oldest *written* entry when full (not least-recently-read).
- Values must be JSON-compatible; there is no automatic model/datetime serialization.
- Redis Cluster/Sentinel and TLS URLs are not configured by these settings.
- A corrupt stored entry raises `CacheSerializationError` until it is deleted or overwritten.

## Events & Listeners

A small, per-application event system: something happens (`UserRegistered`), any number of decoupled listeners react. Events and listeners know nothing about each other or about your business modules.

```text
src/fastapi_modular_framework/events/
├── base.py         # Event (optional base class)
├── contracts.py    # Listener protocol, ShouldQueue marker, ListenerQueue protocol
├── dispatcher.py   # EventDispatcher + dispatch policy (read its docstring)
├── registry.py     # ListenerRegistry (ordering, wildcard + duplicate handling)
├── naming.py       # event-name convention + wildcard matching
├── discovery.py    # opt-in listener discovery
├── exceptions.py   # EventException hierarchy
├── <your events>.py        # make:event
└── listeners/<name>_listener.py   # make:listener
src/fastapi_modular_framework/providers/events.py     # EventServiceProvider (DI, boot, shutdown)
```

There is deliberately **no global `Event.listen(...)` facade**: that would be module-level mutable state shared by every application in the process. Each application owns one `EventDispatcher` (resolved from its container), so `dispatcher.listen(...)` / `await dispatcher.dispatch(...)` is the equivalent.

### Creating events

Any object can be an event. The optional `Event` base class adds a stable name and a `repr` that never prints payload values. A frozen dataclass is the recommended shape:

```python
from dataclasses import dataclass
from fastapi_modular_framework.events import Event

@dataclass(frozen=True)
class UserRegistered(Event):
    user_id: int
    email: str
```

Carry plain data only (ids, strings, numbers) - never a database session or request. A dataclass generates its own `repr`; use `@dataclass(frozen=True, repr=False)` if the payload is sensitive. The dispatcher never logs payloads or `repr(event)`.

**Naming convention** - events have dot-separated lowercase names, `domain.action`. They are derived from the class name (first word = domain, the rest = action): `UserRegistered` → `user.registered`, `OrderPaymentFailed` → `order.payment_failed`. Override with `event_name = "billing.invoice_paid"`.

### Creating listeners

```python
class SendWelcomeEmailListener:
    listen_to = UserRegistered            # used by discovery (optional)
    priority = 0                           # higher runs first (optional)

    def __init__(self, cache: CacheManager) -> None:   # injected from the container
        self.cache = cache

    async def handle(self, event: UserRegistered) -> None:   # async OR plain def
        ...
```

A listener can also be an instance with `handle`, or a plain function `fn(event)` (sync or `async`).

### Registering listeners

```python
# 1. Explicit - src/fastapi_modular_framework/providers/events.py
class EventServiceProvider(ServiceProvider):
    LISTENERS = (
        (UserRegistered, SendWelcomeEmailListener),
        ("user.*", AuditUserActivityListener),          # wildcard, by name
    )

# 2. Explicit - from any provider's boot() or a service
dispatcher = container.resolve(EventDispatcher)
dispatcher.listen(UserRegistered, SendWelcomeEmailListener, priority=10)
dispatcher.forget(UserRegistered, SendWelcomeEmailListener)   # remove (listener optional)

# 3. Automatic discovery - see below (opt-in)
```

Registering the same listener for the same event twice raises `DuplicateListenerError`. A listener runs **once per dispatch** even if several of its subscriptions match.

### Dispatching

```python
@router.post("/register")
async def register(payload: RegisterIn, events: EventDispatcher = Depends(inject(EventDispatcher))):
    user = create_user(payload)
    result = await events.dispatch(UserRegistered(user_id=user.id, email=user.email))
    return user

@router.post("/sync-endpoint")                       # plain def endpoint / CLI / script
def sync_register(events: EventDispatcher = Depends(inject(EventDispatcher))):
    events.dispatch_sync(UserRegistered(user_id=1, email="a@b.c"))
```

`dispatch` returns a `DispatchResult` (`event_name`, `handled`, `failures`, `queued`, `ok`). Dispatching an event with no listeners is a quiet no-op. Inspect with `has_listeners(...)`, `listeners_for(...)`, `registered()`.

### Dispatch policy

- **Sequential, never concurrent.** Listeners run one after another: higher `priority` first, ties in registration order (exact-class, name and wildcard subscriptions share one ordering). Subclass events also reach listeners of their base class.
- **Async** listeners are awaited on the running loop. **Sync** listeners run in a worker thread by default (`run_in_thread=True`), so blocking I/O does not stall the loop; pass `run_in_thread=False` for trivial non-blocking ones. Mixed sync/async listeners are fine.
- **`dispatch_sync`** is for code with no running loop (`def` endpoints run in FastAPI's thread pool, CLI commands). Inside a running loop it raises `EventContextError` telling you to `await dispatch(...)`; it never calls `asyncio.run()` on a live loop.
- **Failures** - `EVENT_LISTENER_FAILURE_POLICY`:
  - `continue` (default): the failure is logged with traceback and recorded in `result.failures`; the remaining listeners still run and `dispatch` returns normally. Check `result.ok`.
  - `fail_fast`: the first failure stops the dispatch and the **original exception is re-raised unchanged** (use it when a listener may veto an operation). Override per call: `await events.dispatch(e, failure_policy="fail_fast")`.
  - `KeyboardInterrupt`/`CancelledError` are never swallowed. Nothing fails silently: failures are always logged with event name, listener name and exception type (never the payload).
- Unhandled exceptions in an endpoint use the framework's standard error response; no stack trace reaches the client.
- **Scope** - each dispatch opens one container scope, so a listener may depend on scoped services such as a database `Session`; it gets its own, closed after the dispatch (not the request's session).

### Wildcards

`*` matches exactly one segment, a trailing `**` matches one or more, and nothing else is a pattern (matching is a short per-segment walk, not regex):

| Pattern | Matches | Does not match |
|---|---|---|
| `user.*` | `user.registered`, `user.deleted` | `order.created`, `user`, `user.profile.updated` |
| `user.**` | `user.registered`, `user.profile.updated` | `user` |
| `*.registered` | `user.registered` | `user.deleted` |
| `**` | every event | |

### Dependency injection and lifecycle

Class listeners are built from the application's container: if the class is bound there, the container decides its lifetime; otherwise typed constructor parameters are resolved from the container (a parameter with no binding and no default raises `ListenerResolutionError`, naming the parameter). Default is a **new instance per dispatch**; `listen(..., shared=True)` builds it once and reuses it (don't keep per-event state in it).

`EventServiceProvider` binds the dispatcher as a per-application singleton, registers `LISTENERS` at boot, and on shutdown closes the dispatcher (registrations dropped; later `dispatch`/`listen` raise `EventDispatcherClosedError`). Two applications never share listeners. In tests: `container.override(EventDispatcher, instance=...)`.

### Configuration

```env
EVENTS_ENABLED=true                    # false: dispatch() is a no-op (still injectable)
EVENT_AUTO_DISCOVERY=false             # true: discover listeners at boot
EVENT_LISTENER_FAILURE_POLICY=continue # continue | fail_fast
```

### Automatic discovery (opt-in)

Set `EVENT_AUTO_DISCOVERY=true`. Only files named `*_listener.py` directly inside `src/fastapi_modular_framework/events/listeners/` are considered, in sorted order; symlinks are ignored. Each file is **parsed first and imported only if it declares a class with `listen_to`**, so unrelated modules (and their module-level code) are never imported. `listen_to` may be an event class, a name/pattern, or a tuple of them; `listen_to = None` (or none) means explicit registration only. Already-registered listeners are skipped, so discovery is idempotent. An invalid listener (no `handle`, bad name, syntax or import error) fails startup with a `ListenerDiscoveryError` rather than being silently ignored.

### CLI

```bash
python manage.py make:event UserRegistered                       # src/fastapi_modular_framework/events/user_registered.py
python manage.py make:listener SendWelcomeEmail --event UserRegistered
python manage.py make:listener AuditUser                          # explicit registration only
python manage.py event:list                                       # config + listeners in execution order
```

Both generators refuse to overwrite (`--force`/`-f` overrides), reject path traversal and invalid names, block symlink escapes, and never modify other files (nothing is registered for you; the command prints what to do). Event names that would collide with framework modules (`dispatcher`, `registry`, ...) are rejected. `event:list` is read-only; it builds the application without starting it.

### Queue compatibility

A listener opts in to background execution explicitly - nothing is queued automatically:

- `class SendReport: queue = True` (default queue) or `queue = "emails"`, or subclass the `ShouldQueue` marker.
- With `QUEUE_ENABLED=true` the dispatcher stores such a listener as a job (see [Queued listeners](#queued-listeners)); otherwise it runs in-line with a one-time warning, so it is never silently dropped.
- `ListenerQueue` is the protocol (`async enqueue(listener_cls, event, *, queue)`) the queue implements and attaches with `dispatcher.use_queue(...)`.

### Testing

```bash
pytest tests/test_events.py          # no external services needed
```

Test a listener by instantiating it and calling `handle(event)`; test dispatch with `EventDispatcher(Container())` and `dispatcher.dispatch_sync(...)`.

### Known limitations

- Dispatch is sequential and in-process; only listeners that opt in (`queue = True` / `ShouldQueue`) cross processes, through the queue.
- Discovery is non-recursive and only handles `*_listener.py` files in one package.
- `event:list` shows what the Event provider registers (explicit `LISTENERS` + discovery); listeners added at runtime by other code are not visible to it.
- A listener bound as a scoped service cannot be shared; scoped *dependencies* are fine.

## Background Jobs & Queue

Optional and **off by default** (`QUEUE_ENABLED=false`): when disabled no queue module, driver, table or provider code is loaded. Workers run as a separate process (`queue:work`) and never block the FastAPI event loop.

```
src/fastapi_modular_framework/queue/
├── job.py          # Job base class + options          ├── worker.py     # the worker loop
├── manager.py      # QueueManager (dispatch, inspect)  ├── failed.py     # FailedJobManager, message sanitizing
├── contracts.py    # QueueDriver ABC, records          ├── retry.py      # RetryPolicy / backoff
├── registry.py     # trusted job classes               ├── events.py     # queued listeners
├── serializers.py  # JSON payload rules                ├── drivers/{database,redis}.py (lazy)
└── models/, migrations/0005_create_queue_tables.py
```

### Setup

```env
QUEUE_ENABLED=true
QUEUE_DRIVER=database        # or redis
QUEUE_DEFAULT=default        # default queue name
QUEUE_RETRY_AFTER=90         # default seconds before a failed job is retried
QUEUE_MAX_ATTEMPTS=3         # default attempts per job
QUEUE_WORKER_SLEEP=3         # seconds a worker waits when no job is ready
QUEUE_JOB_TIMEOUT=60         # default per-job timeout (seconds)
```

```bash
python manage.py migrate          # database driver only: creates queued_jobs / failed_jobs
python manage.py queue:check
```

The queue tables' migration (`0005_create_queue_tables`) is bundled with the framework (`src/fastapi_modular_framework/queue/migrations/`) and is applied by `migrate` (framework scope); your own revisions are created by `make:migration` in your project's `migrations/versions/`. Migrations are never run at startup.

### Writing a job

```bash
python manage.py make:job SendWelcome      # -> <package>/jobs/send_welcome.py (class SendWelcomeJob)
```

```python
from fastapi_modular_framework.queue.job import Job

class SendWelcomeJob(Job):
    queue = "emails"          # optional: queue, priority (0-9, higher first), max_attempts,
    max_attempts = 5          #           timeout, retry_after, backoff ("exponential" or (10, 60, 300))
    backoff = "exponential"

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id            # constructor params MUST be stored as same-named attributes

    async def handle(self, mailer: Mailer) -> None:    # sync or async; typed params come from the container
        ...

    def failed(self, exception: BaseException) -> None:  # optional: called once after the last attempt
        ...
```

Register it (only registered classes can ever run - the payload names a job, it never imports one):

```python
# src/fastapi_modular_framework/providers/queue.py
class QueueServiceProvider(ServiceProvider):
    JOBS = (SendWelcomeJob,)
```

**Payload rules.** The payload is JSON: `str`, `int`, `float`, `bool`, `None`, lists and string-keyed dicts (max depth 10, 256 KB). Sessions, connections, services, bytes, arbitrary objects and credential-looking keys (`password`, `token`, `secret`, `api_key`, ...) are rejected at dispatch. Pass an id and load the object inside `handle`. Handler dependencies are injected from the application container in a **fresh scope per job** (request-scoped objects are never shared).

### Dispatching

```python
queue = container.resolve(QueueManager)            # or inject() it
job_id = await queue.dispatch(SendWelcomeJob(7))
await queue.dispatch(SendWelcomeJob(7), delay=300, queue="emails", priority=5)
await queue.dispatch_many([SendWelcomeJob(1), SendWelcomeJob(2)])   # validated first, one transaction (database)
queue.stats("emails"); queue.size(); queue.pending(); queue.cancel(job_id)   # cancel works only before a worker takes it
```

`dispatch_sync` / `dispatch_many_sync` exist for non-async code. Delays are whole seconds (0 to one year), stored in UTC.

### Running workers

```bash
python manage.py queue:work                              # forever, QUEUE_DEFAULT
python manage.py queue:work --queue emails,default --sleep 1 --tries 5 --timeout 120
python manage.py queue:work --once | --max-jobs 100 | --max-time 3600
```

`SIGTERM`/`SIGINT` finish the current job and exit (exit code 0). The worker sleeps between polls (never busy-loops), logs each job's start/finish/retry/failure (ids and class names only - never payloads), and closes its connections on exit. A **sync** handler that exceeds its timeout cannot be killed in Python: the attempt is recorded as failed and the worker stops so the supervisor starts a clean process. Async handlers are cancelled.

Example supervisor / systemd unit:

```ini
[Service]
ExecStart=/srv/app/venv/bin/python manage.py queue:work --max-time 3600
Restart=always
KillSignal=SIGTERM
TimeoutStopSec=90
```

Run several workers for throughput; reservations are safe across processes.

### Retries, failures and crashes

A failing attempt is retried after `retry_after` seconds (or the job's `backoff`; exponential is capped at one hour) until `max_attempts`, then moved to `failed_jobs` and its `failed()` hook runs. Attempts are counted when a job is *taken*, so a worker that crashes mid-job counts as an attempt; once a job's lease (`timeout` + 30 s) expires another worker recovers it, and a job that keeps killing workers is failed without running again. There are no infinite loops.

```bash
python manage.py queue:failed             # id, class, queue, attempts, exception class, sanitized message (no payload)
python manage.py queue:retry [JOB_ID]     # no id = all (asks to confirm; --yes to skip)
python manage.py queue:forget JOB_ID      # asks to confirm
python manage.py queue:flush              # deletes ALL failed jobs; confirmation + typed word, or --yes
```

Error messages are reduced to one line, 300 characters, with URL credentials, `password=`/`token=` pairs and Bearer tokens redacted.

### Drivers

| Driver | Needs | Notes |
|---|---|---|
| `database` | the migrated tables | PostgreSQL: `SELECT ... FOR UPDATE SKIP LOCKED` so concurrent workers never take the same row, followed by a compare-and-set update. Other databases (SQLite for tests) fall back to the compare-and-set alone. |
| `redis` | `pip install -r requirements-redis.txt` | Reuses `REDIS_HOST/PORT/DB/PASSWORD`. Atomic Lua scripts over ready/delayed/reserved sorted sets (no pop-and-delete); an unacknowledged job returns after its lease. Keys use the prefix `<CACHE_PREFIX>_queue`, so clearing the cache cannot touch them. Single Redis node only (no Cluster). |

A database-only project never imports `redis`; a missing package gives a clear install message.

### Queued listeners

```python
class SendWelcomeEmail:
    queue = True                 # or "emails"; or subclass ShouldQueue
    max_attempts = 5             # same options as a job
    async def handle(self, event: UserRegistered) -> None: ...
```

With the queue and events both enabled, dispatching `UserRegistered` stores a job instead of running that listener (other listeners are unaffected). The event's dataclass fields / public attributes must follow the payload rules. The worker rebuilds the event and runs the listener through its own dispatcher: the listener must subscribe to the event **class** and the stored names are matched against those registrations - nothing is imported from stored text. If storing fails (queue down, bad payload) it is handled like any listener failure: logged under `continue`, raised under `fail_fast`; the event is never silently lost or run in-line.

### Delivery guarantees and idempotency

Delivery is **at-least-once**: a job can run twice (crash after the work but before completion, lease expiry on a slow job, a manual retry). Write handlers to be idempotent - use natural keys, `INSERT ... ON CONFLICT`, "already sent" flags, or provider idempotency keys. Exactly-once is not provided.

### Deployment notes and limits

- Run `migrate` before deploying workers (database driver); restart workers after deploys (they hold the loaded code).
- Set `timeout` above a job's real worst case; the lease is `timeout + 30 s`.
- Completed jobs are deleted; failed jobs stay until `queue:forget`/`queue:flush`.
- Job names default to `module.ClassName`; renaming or moving a class with queued jobs needs a `job_name`.
- Not included: scheduling, rate limiting, batches with callbacks, job chaining, unique jobs.

## Task Scheduler

Optional and **off by default** (`SCHEDULER_ENABLED=false`): when disabled no scheduler module, cron library, lock driver or table is loaded, and the web application **never** starts a scheduler. You run it as a separate process (`schedule:work`, or `schedule:run` from cron/systemd timers), so it cannot block FastAPI's event loop.

```
src/fastapi_modular_framework/scheduler/
├── scheduler.py    # Scheduler: define tasks (decorator + helpers)   ├── runner.py   # due -> claim -> run/dispatch -> record
├── task.py         # TaskDefinition + validation                     ├── worker.py   # schedule:work loop, graceful shutdown
├── registry.py     # TaskRegistry (only registered names can run)   ├── executor.py # one execution: DI scope, sync/async, timeout
├── cron.py         # CronSchedule (cronsim) + timezone/DST rules     ├── history.py  # RunRecord stores (database / null / memory)
├── locks.py        # LockBackend contract + LockManager (renewal)    ├── queue_bridge.py  # queue=True -> ScheduledTaskJob
└── drivers/{memory,database,redis}.py (lazy)   models/   migrations/0006_create_scheduler_tables.py
```

### Setup

```bash
pip install -r requirements-scheduler.txt     # adds the cron parser (cronsim); redis only for SCHEDULER_LOCK_DRIVER=redis
python manage.py migrate                      # creates scheduler_locks / scheduler_runs (database locks and history)
python manage.py schedule:check
```

```env
SCHEDULER_ENABLED=true
SCHEDULER_TIMEZONE=UTC             # default timezone for tasks (IANA name)
SCHEDULER_POLL_INTERVAL=15         # seconds between checks in schedule:work
SCHEDULER_LOCK_DRIVER=database     # database | redis | memory (memory = one process only)
SCHEDULER_LOCK_TTL=300             # default overlap-lock lease (seconds); long tasks renew it
SCHEDULER_HISTORY_ENABLED=true     # false = no scheduler_runs rows (and no table needed)
SCHEDULER_HISTORY_RETENTION_DAYS=30
SCHEDULER_TASK_TIMEOUT=3600        # default per-task timeout (seconds)
SCHEDULER_MISFIRE_GRACE=60         # how long after its time a due task may still start; must be >= the poll interval
SCHEDULER_FAILURE_POLICY=continue  # or fail_fast (sequential, skip the rest after the first failure)
```

The migration lives in `src/fastapi_modular_framework/scheduler/migrations/` (chained after the queue's `0005`) and is bundled with the framework; `migrate` applies it, and `make:migration` writes your own revisions to your project's `migrations/versions/`. Migrations are never run at startup.

### Registering tasks

Override `SchedulerServiceProvider.schedule()` in `src/fastapi_modular_framework/providers/scheduler.py` (the framework's `Console\Kernel::schedule`):

```python
from fastapi_modular_framework.scheduler import Scheduler

class SchedulerServiceProvider(ServiceProvider):
    def schedule(self, scheduler: Scheduler) -> None:
        from myapp.tasks import generate_report, prune_tokens, send_monthly_report

        @scheduler.task(name="daily-report", schedule="0 9 * * *", description="Build the daily report")
        async def daily_report(reports: ReportService) -> None:        # sync or async; typed params are injected
            await reports.build()

        scheduler.every_five_minutes(name="generate-report", prevent_overlap=True, timeout=240)(generate_report)
        scheduler.weekly_on("monday", "09:00", name="weekly-digest", timezone="Europe/Berlin")(send_digest)
        scheduler.task(name="send-monthly-report", schedule="0 9 1 * *", queue=True)(send_monthly_report)
        scheduler.hourly(name="prune-tokens", args=(30,), kwargs={})(prune_tokens)   # fixed args, never logged or stored
```

Options: `name` (lowercase letters, digits and `. _ : -`; defaults to the function name), `schedule`, `description`, `enabled`, `timeout`, `timezone`, `queue` (`True` or a queue name), `prevent_overlap`, `lock_ttl`, `args`, `kwargs`. Names must be unique; invalid cron expressions, timezones, names and options raise immediately at registration - nothing is silently accepted. `Scheduler()` is a plain object (no module-level state), so every application and every test has its own.

Helpers (each returns a decorator and accepts the options above): `every_minute`, `every_five_minutes`, `every_ten_minutes`, `every_fifteen_minutes`, `every_thirty_minutes`, `hourly`, `hourly_at(minute)`, `daily`, `daily_at("09:00")`, `weekly`, `weekly_on("monday", "09:00")`, `on_weekdays(["mon", "fri"], "08:30")`, `weekdays("08:00")`, `monthly`, `monthly_on(1, "09:00")`, `cron("*/5 * * * *")`. `monthly_on(31, ...)` skips months without a 31st.

### Cron expressions and timezones

Exactly **five fields**: `minute hour day-of-month month day-of-week`. Parsing is done by the maintained `cronsim` package (an optional dependency with a clear error if missing), not a homemade parser. Supported: `*`, lists `1,15`, ranges `1-5`, steps `*/5` / `10-30/5`, `JAN-DEC`, `MON-SUN` (`0` and `7` are Sunday), `L` (last day of month), `5#2` (second Friday). Six-field (seconds) expressions and `@daily`-style macros are rejected. If both day-of-month and day-of-week are restricted, either may match (classic cron). Examples: `*/5 * * * *`, `0 * * * *`, `0 9 * * *`, `0 9 * * 1`, `0 0 1 * *`, `0 9 * * MON-FRI`.

**Timezones.** Every task has an IANA timezone (`timezone=` or `SCHEDULER_TIMEZONE`); the expression is evaluated in that zone, but every occurrence is converted to a timezone-aware **UTC** instant, and everything stored (history, lock keys) is UTC. Daylight saving time follows classic cron:

- a time that does not exist (spring forward, e.g. `30 2 * * *`) runs at the first valid moment after the gap;
- a fixed wall-clock time that happens twice (fall back, e.g. `30 1 * * *`) runs **once**;
- interval schedules (`*/30 * * * *`) keep their interval, so they run in both passes through the repeated hour - these are different UTC instants, and each is claimed exactly once.

On Windows install `tzdata` for timezone names.

### Running the scheduler

```bash
python manage.py schedule:list [-v]        # name, cron, next run (UTC + local), timezone, enabled, mode
python manage.py schedule:run [-v]         # run what is due now, then exit; non-zero exit if a task failed
python manage.py schedule:work             # continuous; --interval N, --once, --max-time N, -v
python manage.py schedule:check            # config, cron library, lock backend, history table (read-only)
python manage.py schedule:history [-t NAME] [-s STATUS] [-n 20]
python manage.py schedule:clear-cache      # DANGEROUS: delete locks and claims (confirmation or --yes)
```

Pick one of two deployments:

```cron
* * * * * cd /srv/app && venv/bin/python manage.py schedule:run >> /var/log/schedule.log 2>&1
```

```ini
# systemd unit for the continuous worker (SIGTERM = finish running tasks, then exit 0)
[Service]
ExecStart=/srv/app/venv/bin/python manage.py schedule:work
Restart=always
KillSignal=SIGTERM
TimeoutStopSec=120
```

`schedule:work` polls every `SCHEDULER_POLL_INTERVAL` seconds (it sleeps on an event, never busy-loops) and runs tasks in the background, so a slow task never delays the next poll. **SIGTERM/SIGINT** stop polling and wait for running tasks (each bounded by its timeout); a **second** signal cancels them (recorded as `failed/cancelled`, locks released). Run several workers/instances for redundancy - they coordinate through the lock backend.

**Which occurrence is due.** The latest occurrence `T <= now` is due while `now - T < SCHEDULER_MISFIRE_GRACE`. Older occurrences are not replayed after downtime (no catch-up storm). Polling must be at least as often as the grace (validated).

### Distributed locks, claims and overlap

Two kinds of lock keys are used, both through the same atomic, owned, expiring backend:

| Key | Purpose | Lifetime |
|---|---|---|
| `claim:<task>:<UTC epoch>` | exactly one process starts each occurrence | never released; expires `grace + 60 s` after acquisition |
| `overlap:<task>` | `prevent_overlap=True`: no second run while one is active | held during the run, renewed every `ttl/3`, released at the end |

Backends:

| Driver | Atomicity | Notes |
|---|---|---|
| `database` | `UPDATE ... WHERE expires_at <= now` (take an expired lock) else `INSERT` (primary key: one winner); release/renew match `owner = token` | works on PostgreSQL and SQLite; needs the migrated `scheduler_locks` table; uses the application clock, so keep hosts on NTP |
| `redis` | `SET key token NX PX ttl`; Lua compare-token scripts for renew/release | single node; not Redlock - a failover can lose a fresh lock and let two workers overlap briefly |
| `memory` | in-process mutex | **not distributed**: single worker, development, tests; a `schedule:run`-per-minute deployment needs `database` or `redis` |

Every acquisition gets a unique token; only the holder's token can renew or release, so a worker can never release another worker's lock, and a crashed holder's lock simply expires (stale locks cannot become permanent). A long task keeps its lock alive by renewal until it ends or times out, so set `timeout` (default 1 h) - a hung task cannot hold a lock forever. If the lock backend itself fails the runner **fails closed**: that occurrence is recorded as `failed/lock_error` and not run, because running without a lock could execute it on several workers. When an overlap lock is busy the occurrence is recorded as `lock_conflict` and **not** retried later.

### Delivery guarantees and idempotency

This is **not exactly-once**. A task normally runs once per occurrence, but it can run twice (a claim expiring while a slow worker still runs, a Redis failover, a queued job retried by the queue, or a crash after the work but before it was recorded) and can be missed (downtime longer than the grace window, a lock backend outage). Write tasks to be idempotent - natural keys, `INSERT ... ON CONFLICT`, "already sent" flags.

### Queue integration

`queue=True` (default queue) or `queue="emails"` makes the scheduler **dispatch** a background job instead of running the handler inline; inline execution is unchanged and queueing is never automatic. It reuses the existing queue (`QUEUE_ENABLED=true`, the same `QueueManager`, drivers and workers) through one registered job, `scheduler.task`, whose payload is only the task name and occurrence time - task arguments are never serialized. The queue worker looks the name up in its own scheduler registry (an unknown name fails the job; nothing is imported from stored data) and runs the handler in a fresh DI scope with the task's timeout. Queue workers therefore need the same providers with `SCHEDULER_ENABLED=true`.

Dispatch failures (queue unreachable) are recorded as `failed/dispatch` and the claim is released so the next poll inside the grace window retries; with the queue disabled the failure is recorded and not retried. `prevent_overlap` is rejected for queued tasks (the scheduler cannot hold a lock for a job running elsewhere). The queue's retry policy applies to queued tasks.

**Dispatch history is not execution history.** A `queued` row in `schedule:history` means "handed to the queue". Whether the job later succeeded or failed is in the queue (`queue:failed`, worker logs).

### Task history and failure handling

`schedule:history` shows, per occurrence handled by this installation: task, scheduled time, start/end (UTC), duration, status (`success`, `failed`, `skipped`, `lock_conflict`, `queued`), failure category (`exception`, `timeout`, `dispatch`, `lock_error`, `fail_fast`, `cancelled`, `overlap`), a one-line sanitized summary (`ExceptionClass: message` with URL credentials, `password=`/`token=` pairs and Bearer tokens redacted, 300 characters), execution mode and worker id. Task arguments, tracebacks and secrets are never stored or logged. History is pruned automatically after `SCHEDULER_HISTORY_RETENTION_DAYS` (by `schedule:run` and hourly by `schedule:work`). A claim lost to another worker is not recorded (it is normal in multi-instance setups). A failing history store never stops tasks.

A failing task never stops unrelated due tasks unless `SCHEDULER_FAILURE_POLICY=fail_fast` (then tasks run one after another and the rest are recorded as `skipped/fail_fast`). A timed-out **async** task is cancelled; a timed-out **sync** task cannot be killed in Python, so it is recorded as failed and `schedule:work` stops so your supervisor restarts it clean.

### Limits

- Occurrence granularity is one minute; there is no seconds-level scheduling.
- Missed occurrences during downtime are skipped, not replayed.
- Redis locks assume a single node; database locks depend on reasonably synchronised host clocks.
- Not included: dynamic (database-defined) tasks, per-task retries for inline tasks (use `queue=True` for retries), pause/resume commands.

## Notifications

An optional module (`src/fastapi_modular_framework/notifications/`) that sends one message to a user over several **channels**: `database` (in-app inbox), `mail` (SMTP), `sms` and `push` (FCM). It is **off by default** (`NOTIFICATIONS_ENABLED=false`): nothing is imported, registered or connected until you turn it on.

### Architecture

```
src/fastapi_modular_framework/notifications/
├── base.py          # Notification (via + to_<channel>)          ├── manager.py     # NotificationManager (send / send_many / queued delivery)
├── dispatcher.py    # per-channel timeout + failure isolation    ├── registry.py    # NotificationRegistry, ChannelRegistry
├── results.py       # ChannelResult / NotificationResult         ├── recipients.py  # how a "notifiable" is identified and addressed
├── messages.py      # MailMessage, SmsMessage, PushMessage + validation
├── channels/        # database, mail, sms, push (one class each; channels never know providers)
├── drivers/         # smtp (stdlib), fcm (firebase-admin, lazy); your own drivers plug in here
├── templates.py     # sandboxed Jinja2 renderer (lazy import)   ├── jobs.py        # SendNotificationJob on the existing queue
├── models/ repositories/ services/ schemas/ migrations/      # the database channel
```

The provider (`src/fastapi_modular_framework/providers/notifications.py`) registers one `NotificationManager` per application (no module-level state), builds **only** the channels whose drivers are configured and imports a driver's dependencies only when that driver is used. It sits after the scheduler and before events in `PROVIDERS`.

### Install and configure

```bash
pip install -r requirements-notifications.txt   # only for Jinja2 mail templates; push also needs: pip install firebase-admin
python manage.py migrate                        # creates the `notifications` table (migration 0007, in src/fastapi_modular_framework/notifications/migrations/)
```

| Variable | Default | Meaning |
|---|---|---|
| `NOTIFICATIONS_ENABLED` | `false` | Master switch |
| `NOTIFICATION_DEFAULT_CHANNEL` | `database` | Used when `via()` returns nothing; must be an enabled channel |
| `NOTIFICATION_QUEUE_ENABLED` | `false` | Queue by default (requires `QUEUE_ENABLED=true`) |
| `NOTIFICATION_MAX_PAYLOAD_SIZE` | `65536` | Max bytes of stored/queued payload and template context |
| `NOTIFICATION_DELIVERY_TIMEOUT` | `15` | Seconds per channel delivery |
| `NOTIFICATION_TEMPLATE_DIR` | `templates/notifications` | Where mail templates live |
| `MAIL_DRIVER` | *(empty = off)* | `smtp` or a driver you register |
| `MAIL_HOST` `MAIL_PORT` `MAIL_USERNAME` `MAIL_PASSWORD` | `587` | SMTP server; username and password go together |
| `MAIL_FROM_ADDRESS` `MAIL_FROM_NAME` | | Sender (validated) |
| `MAIL_USE_TLS` `MAIL_USE_SSL` `MAIL_TIMEOUT` | `true` `false` `10` | STARTTLS or implicit TLS (not both) |
| `MAIL_MAX_ATTACHMENT_SIZE` | `5242880` | Total attachment bytes |
| `SMS_DRIVER` `SMS_MAX_LENGTH` | *(off)* `1600` | No SMS provider is built in; register one |
| `PUSH_DRIVER` `PUSH_FCM_CREDENTIALS_FILE` | *(off)* | `fcm` needs `firebase-admin` and a service-account file |

Settings are validated at startup (bad port, TLS+SSL together, missing host, unknown driver names, ...). Nothing connects at startup. `MAIL_PASSWORD` is a secret: it is never logged, printed or included in errors.

### Creating and sending a notification

```bash
python manage.py make:notification InvoicePaid     # <package>/notification_types/invoice_paid.py
```

```python
class InvoicePaidNotification(Notification):
    def __init__(self, invoice_id: int) -> None:
        self.invoice_id = invoice_id                      # plain data, same-named public attribute

    def via(self, notifiable) -> list[str]:
        return ["database", "mail"]

    def to_database(self, notifiable) -> dict:
        return {"invoice_id": self.invoice_id}

    def to_mail(self, notifiable) -> dict:
        return {"subject": "Invoice paid", "template": "invoice_paid", "context": {"id": self.invoice_id}}
```

Register trusted classes in `NotificationServiceProvider.NOTIFICATIONS`, then:

```python
notifications = container.resolve(NotificationManager)
await notifications.send(user, InvoicePaidNotification(7))                 # immediately
await notifications.send_many(users, InvoicePaidNotification(7))           # one recipient's failure never stops the others
await notifications.send(user, InvoicePaidNotification(7), queue=True)     # via the queue
```

A **notifiable** is any object. It is addressed per channel by `route_notification_for_mail()` / `_sms()` / `_push()` or, by convention, its `email`, `phone_number` (or `phone`) and `device_tokens` attributes. `AnonymousNotifiable({"mail": "a@b.c"})` sends to an address with no user (immediate only).

**Results and errors.** `send()` tries every channel, returns a `NotificationResult` (per-channel `sent` / `queued` / `failed`, error class, safe message, duration) and then **raises `NotificationDeliveryError`** (carrying the result) if any channel failed. Failures are never swallowed; pass `raise_on_failure=False` to inspect the result yourself. Error messages are fixed, safe strings; server responses, addresses and credentials are never included.

### Database channel

Stores `{id (uuid), notifiable_type, notifiable_id, type, data (JSON), read_at, created_at}` in UTC. Only the recipient's type and id are stored, never an email or phone. The payload must be JSON-typed, free of credential-like keys and within `NOTIFICATION_MAX_PAYLOAD_SIZE`. Read it with `NotificationService(NotificationRepository(session))`: `list_for(user, unread_only=, type=, page=, per_page=)`, `unread_count`, `mark_as_read`, `mark_all_as_read`, `delete`. Every query is scoped to the owner, so one user can never read or change another's notifications.

### Email, SMS and push

* **Mail**: `to_mail()` returns `subject`, `body` (text), `html`, `cc`, `bcc`, `reply_to`, `attachments`, or `template` + `context`. Addresses are validated (no header injection), attachments are bytes only (never read from paths, plain filenames, total size limit), SMTP runs in a worker thread with `MAIL_TIMEOUT`. Delivery lives in the driver, separate from the manager.
* **SMS**: `to_sms()` returns a string. Numbers must be E.164 (`+14155550123`); length is limited by `SMS_MAX_LENGTH`. Add a provider (e.g. Twilio) without touching the core:
  ```python
  class NotificationServiceProvider(ServiceProvider):
      SMS_DRIVERS = {"twilio": lambda settings: TwilioDriver(...)}   # a SmsDriver subclass; then SMS_DRIVER=twilio
  ```
  The same works for `MAIL_DRIVERS` and `PUSH_DRIVERS`; `CHANNELS = {"slack": lambda settings, container: SlackChannel()}` adds a whole new channel.
* **Push**: `to_push()` returns `title`, `body`, `data` (string to string) and `android` / `ios` / `web` options. A recipient may have several devices; invalid tokens are reported. `PUSH_DRIVER=fcm` needs `firebase-admin` and `PUSH_FCM_CREDENTIALS_FILE`; without them you get a clear configuration error, never a pretend delivery.

### Templates

`to_mail()` may name a template: `<name>.html` and/or `<name>.txt` in `NOTIFICATION_TEMPLATE_DIR` (`{% extends "base.html" %}` works for reusable layouts). Rendering uses a **sandboxed** Jinja2 environment with strict undefined variables (a missing variable is an error), HTML autoescaping, no filesystem escape from the template directory, and a context that must be plain JSON data without credential-like keys. Variables are never evaluated as templates.

### Queued delivery

`queue=True` (or `NOTIFICATION_QUEUE_ENABLED=true`) enqueues **one job per channel** on the existing queue (`notifications.deliver`), so channels fail and retry independently with the queue's backoff. Only the notification's registered name, its plain public data, the recipient's type and id and the channel are queued. The worker rebuilds the class from the trusted registry (never from a name in the payload) and reloads the recipient inside a fresh DI scope, so register a resolver for custom recipient types (`NOTIFIABLES = {"customer": resolver}`; `user` is built in). Anonymous recipients cannot be queued. If the queue is disabled, sending immediately still works.

Delivery is **at-least-once**: the `database` channel is idempotent (the notification id is the primary key), but a retry after a timeout can send a duplicate email, SMS or push. Keep messages safe to repeat.

### CLI

| Command | Purpose |
|---|---|
| `make:notification NAME [--force]` | Generate a notification class (not registered automatically) |
| `notification:channels` | List enabled channels, drivers and registered notifications |
| `notification:check` | Validate configuration and test each channel (SMTP login, FCM credentials, DB table); non-zero exit on failure; never prints secrets |

### Security notes

Header-injection-safe addresses, E.164 numbers, payload and attachment limits, sandboxed templates, no credentials in payloads, queue payloads or logs, per-channel timeouts, and fixed error messages. SMTP server responses are never surfaced.

### Testing

`tests/test_notifications.py` uses fake drivers, a mocked `smtplib` and a stubbed `firebase_admin`; no real SMTP, SMS or Firebase service is contacted. Optional live checks are yours to run with your own credentials and a throwaway mailbox.

## File Storage

An optional module (`src/fastapi_modular_framework/storage/`) with one API for **local disks** and **S3-compatible stores**: `StorageManager` with named disks (`local` private, `public`, `s3`), validated uploads, public vs private visibility and expiring signed URLs. Off by default (`STORAGE_ENABLED=false`). The full guide, with configuration, S3 setup, validation, custom drivers and security notes, is in [`docs/storage.md`](storage.md).

```bash
pip install -r requirements-storage.txt     # only for S3 (boto3)
python manage.py storage:check [--connect]  # configuration, permissions, drivers
python manage.py storage:links --create     # public/storage -> storage/app/public (asks first)
```

```python
storage = container.resolve(StorageManager)
storage.put("documents/report.pdf", data)                 # refuses to overwrite unless overwrite=True
storage.copy("documents/report.pdf", "backup/report.pdf")
storage.disk("public").url("avatars/a.png")               # private disks have no URLs
storage.temporary_url("documents/report.pdf", expires_in=300)   # signed, expiring
stored = await run_in_threadpool(storage.store, "avatars", upload, disk="public")   # validate + generated name
```

Security in short: paths are normalised and confined to the disk root (traversal, absolute and Windows paths, NUL bytes and symlink escapes are rejected); uploads are written atomically through unpredictable temp files; type is detected from content and must match the extension (executables are always blocked); secrets never appear in settings output, logs or errors. Migrations: none (storage has no tables).

## API Rate Limiting

Optional token-bucket rate limiting (`RATE_LIMIT_ENABLED=true`): a global per-user/per-IP limit, stricter route limits (login is 5 per minute per IP by default),
`429` responses in the standard error envelope with `Retry-After` and `RateLimit-*` headers. Drivers: `memory` (default, **per process only**) and `redis`
(atomic Lua script, shared across workers; `pip install -r requirements-redis.txt`). `X-Forwarded-For` is ignored unless the peer is in `RATE_LIMIT_TRUSTED_PROXIES`.
Backend failures are fail-open by default (`RATE_LIMIT_FAIL_OPEN`).

```python
@router.post("/export", dependencies=[Depends(rate_limit("upload"))])
def export(): ...
```

```bash
python manage.py rate-limit:check
```

Full guide (algorithm, configuration, proxies, policies, failure modes, production notes): [docs/rate_limiting.md](rate_limiting.md).

## Testing Utilities

`fastapi_modular_framework.testing` (never imported by the application) gives tests a safe application factory, SQLite database helpers, real-RBAC authentication helpers with test secrets,
temporary dependency overrides, fakes for cache, queue, events, notifications, storage, scheduler and rate limiting, HTTP/CLI helpers and opt-in pytest fixtures.

```python
from fastapi_modular_framework.testing import testing_application, authenticated_client, FakeQueue, assert_rate_limited

with testing_application(RATE_LIMIT_ENABLED=True) as app:
    admin = authenticated_client(app, user_id=1, role="admin")
    assert admin.get_json("/api/v1/users").status_code == 200
```

Test applications refuse production configuration (non-testing environment, non-SQLite databases, Redis/SMTP/SMS/push/S3, real JWT secret). Full guide: [docs/testing.md](testing.md).

## Password Hashing Approach

- Passwords are never stored in plaintext.
- `src/fastapi_modular_framework/core/security.py` uses **Argon2id** (`argon2-cffi`) via `hash_password()` and `verify_password()`.
- Each hash uses a unique cryptographic salt, so identical passwords produce different hashes.
- The database stores `users.password_hash`, and `UserResponse` never exposes `password` or `password_hash`.

## Database Migrations (Alembic)

Use the framework commands (they run Alembic for you; see "Database & Migration Commands" above and `docs/migration-packaging.md`):

```bash
fastapi-modular migrate                          # apply pending framework + project migrations
fastapi-modular make:migration "describe change" # autogenerate a project revision (needs the project's models)
fastapi-modular rollback                         # roll back the last migration of the project scope
```

In a checkout of this repository the equivalent is `python manage.py ...`; the repository's `alembic.ini` exists only as a developer convenience
for the bundled migrations.

## Running the Server

```bash
uvicorn fastapi_modular_framework.main:app --reload
```

Interactive OpenAPI documentation is available at `http://127.0.0.1:8000/docs`.

## Running Tests

```bash
pytest -v
```

## Super Admin Bootstrap (CLI)

The first registered user is **never** automatically promoted to `super_admin`. Use the idempotent administrative CLI instead:

```bash
python -m fastapi_modular_framework.scripts.bootstrap_super_admin
```

You can provide credentials interactively or via environment variables (`BOOTSTRAP_SUPER_ADMIN_NAME`, `BOOTSTRAP_SUPER_ADMIN_EMAIL`, `BOOTSTRAP_SUPER_ADMIN_PASSWORD`).

## Production Configuration Notes

- Set `ENVIRONMENT=production` and generate a strong, random `JWT_SECRET_KEY` (at least 32 characters; placeholder/default secrets are rejected in production).
- Keep `JWT_ALGORITHM` within the allowlist (`HS256`, `HS384`, `HS512`).
- **Refresh Token Concurrency**: On PostgreSQL, `RefreshTokenRepository.get_by_token_hash(..., for_update=True)` uses row-level `SELECT ... FOR UPDATE` alongside conditional `UPDATE ... WHERE revoked_at IS NULL` so concurrent refresh requests cannot reuse the same token. SQLite tests rely on the atomic conditional `UPDATE` because SQLite does not support `SELECT ... FOR UPDATE`.

## API Endpoints

### Root & Health
- `GET /` — Welcome message and API version
- `GET /api/v1/health` — Application health check

### Users
- `POST /api/v1/users` — Create a new user (`201 Created`, `409 Conflict` on duplicate email)
- `GET /api/v1/users` — List users (`200 OK`)
- `GET /api/v1/users/{user_id}` — Get a user by ID (`200 OK`, `404 Not Found`)
- `PUT /api/v1/users/{user_id}` — Partial/full update (`200 OK`, `422 Unprocessable Entity` on empty body or explicit `null`, `409 Conflict` on duplicate email)
- `DELETE /api/v1/users/{user_id}` — Delete a user (`200 OK`, `404 Not Found`)
