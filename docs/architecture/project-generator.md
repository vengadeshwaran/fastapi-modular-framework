# Project Generator (`create:project`) – STEP 8 Phases 4, 5 and 6

```bash
python manage.py create:project BlogAPI                    # ./blog-api/
python manage.py create:project URLShortener --path ~/Projects/
python manage.py create:project BlogAPI --force            # only into an existing EMPTY directory
python manage.py create:project BlogAPI                    # in a terminal: interactive module selection (Phase 5)
python manage.py create:project BlogAPI --modules database,auth
python manage.py create:project BlogAPI --modules scheduler --no-interaction --yes
```
Core command: it is part of the `core` module, so it exists in every CLI configuration (also `FRAMEWORK_MODULES=[]`).
Code: `src/fastapi_modular_framework/cli/commands/create_project.py`, `src/fastapi_modular_framework/cli/generators/project.py`, `src/fastapi_modular_framework/cli/utils/project_names.py`,
templates in `src/fastapi_modular_framework/cli/templates/project/`. It reuses the existing `TemplateEngine`, `FileGenerator`, `parse_component_name`,
`ensure_within`, the `CLIError` hierarchy (exit codes) and the console helpers; no second engine or registry exists.

## Naming
`parse_project_name` builds on `parse_component_name` (rejects empty names, `/ \ . .. :`, NUL, keywords, digit-first,
over 64 characters) and adds reserved names. One name gives:

| Input | Directory | Python package | Title |
|---|---|---|---|
| `BlogAPI`, `BlogApi`, `blog-api`, `blog_api`, `blogApi` | `blog-api` | `blog_api` | `Blog API` / `Blog Api` |
| `EcommerceAPI` | `ecommerce-api` | `ecommerce_api` | `Ecommerce API` |
| `URLShortener` | `url-shortener` | `url_shortener` | `URL Shortener` |

(The title keeps acronyms only when the input has them: `blog-api` becomes `Blog Api`.)
Reserved (rejected): Python standard-library module names, the generated layout (`app`, `config`, `tests`, `test`, `manage`,
…), common third-party top-level packages, OS directory and device names (`tmp`, `etc`, `con`, `nul`, `com1`, …).

## Destination and safety
* `--path DIR`: `~` expanded, relative paths resolved against the working directory, **`..` refused**, must exist, be a
  directory and be writable. Default: the current directory. The project directory is `DIR/<slug>`, checked to stay inside `DIR`.
* **No overwrite, no deletion.** Without `--force` the target must not exist. `--force` only permits an existing
  **empty** directory (it is replaced by the finished project in one step; nothing is deleted besides that empty directory,
  which is restored if the move fails). A non-empty directory, a file, or a symbolic link is always refused – with or
  without `--force`, hidden files included. Nothing is changed in that case.
* **Staged generation.** Every file is rendered first (unsafe paths and Python that does not compile are rejected before
  anything is written), written into a hidden sibling directory `.<slug>.tmp-<id>` with the exclusive-create
  `FileGenerator`, and moved into place with a single `rename`. Any failure (including `KeyboardInterrupt`) removes only that
  staging directory. A file or directory that appears during generation is not overwritten.
* Exit codes: 2 invalid name / unsafe path / usage; 1 existing target, missing or unwritable destination, I/O failure.

## Generated project
```
blog-api/
├── blog_api/                 # Python package named after the project
│   ├── __init__.py
│   ├── main.py               # exposes `app`
│   └── api/{__init__,router}.py, api/routes/{__init__,health}.py
├── config/{__init__,settings}.py
├── tests/{__init__,test_health}.py
├── .env.example  .gitignore  requirements.txt  pyproject.toml  manage.py  README.md
```
The project package carries the project's name (`blog_api/`). Since Phase 7 the framework lives in its own import package
(`fastapi_modular_framework`), so nothing would shadow a project package called `app`; the generated layout is kept for
compatibility with projects generated earlier.

The project contains no authentication, database, queue, cache or other optional module code.

### Application factory integration
`blog_api/main.py` calls the framework's public factory unchanged – `from fastapi_modular_framework.core.application import create_application` and
`create_application(settings)` – then attaches the project routers with `app.include_router`. The factory is not copied.
Startup/shutdown are the framework's (`with TestClient(app)` runs them). The framework already serves
`GET <API_PREFIX>/health`; the project adds `GET <API_PREFIX>/health/app` (name, version, environment – no secrets) as the
example of a project route.

### Configuration
`config/settings.py` defines `ProjectSettings(Settings)` – it extends the framework settings (so validation, logging, CORS,
secrets and per-module configuration are not duplicated) and overrides only `APP_NAME`, `APP_VERSION`, `API_PREFIX` and
`FRAMEWORK_MODULES`. `FRAMEWORK_MODULES` defaults to the modules chosen at creation (core only: `["core"]`, explicit mode – the Phase 3
mechanism; see "Module selection"). `.env` and `.env.<ENVIRONMENT>` are read from the project directory, whatever the
working directory is; real environment variables win. `.env.example` contains no secrets.

**Environment resolution** (`resolve_env_files`): the environment name is the process variable `ENVIRONMENT`, else
`ENVIRONMENT` read as plain text from the project's `.env` (last assignment wins; quotes, `export` and trailing comments
handled; nothing executed), else `development`. Then `.env` and `.env.<ENVIRONMENT>` are loaded (the latter overrides the
former; real environment variables override both). Missing files are skipped; a malformed name is never turned into a file
name (only `.env` loads and the settings validation rejects the value); an environment file that is not UTF-8 text is
reported by file name without echoing content.

**Production validation is module-aware.** `Settings.validate_production_security` always enforces `DEBUG` off and no
wildcard CORS; database credentials are required only if the `database` module runs and a secure `JWT_SECRET_KEY` only if
`auth` runs (explicit `FRAMEWORK_MODULES`, resolved through the registry with required dependencies, so `["auth"]` also
needs the database). Legacy mode (`FRAMEWORK_MODULES` unset) keeps requiring both. A core-only project therefore runs in
production without database credentials or a JWT secret.

### The framework is an installed dependency (since Phase 7)
`requirements.txt` starts with `fastapi-modular-framework[<extras>]>=<version>,<<next major>` (the extras follow the selected
modules, see `docs/module-extras.md`) and `pyproject.toml` records the same requirement. Projects import
`fastapi_modular_framework.*` like any installed library: there is no `config/framework.py`, no `FRAMEWORK_PATH`, no `sys.path`
manipulation and no copy of framework code. To develop against a local checkout use `pip install -e /path/to/framework`.

Limitations: `manage.py` does not publish `ENVIRONMENT` from `.env` (only `config/settings.py` does), so the framework CLI picks `.env.<ENVIRONMENT>` only when the variable is set in the process environment; the framework's `make:*` generators locate the project by `manage.py` plus its application package (see "Project root and package discovery" in `docs/architecture/module-scaffolding.md`) and work in generated projects; `manage.py` delegates to the framework CLI (`list`, `version`, `create:project`, …).

### Templates
`src/fastapi_modular_framework/cli/templates/project/*.tpl` with the engine's strict `{{ var }}` substitution (unknown variables raise; substituted values
are never re-scanned). Variables: `name`, `slug`, `package`, `title`, `framework_requirement`, `framework_version`, `framework_major` (name-derived ones are validated: letters, digits, `_`) and, since Phase 5, `modules_json`,
`modules_literal`, `modules_text`, `extra_settings`, `env_modules`, `requirements`, `modules_readme` (all built by the
generator from the resolved module list). Generated `.py`
files are compiled before they are written.

## Package distribution (Phase 7, done)
The integration was replaced by a real requirement (see "The framework is an installed dependency" above and
`docs/project-generation.md`). The module selection and requirements mapping below are unchanged; only the way the
requirement is written changed: the module packages come from the framework's extras instead of being listed one by one.

## Module selection (Phase 5)

Code: `src/fastapi_modular_framework/cli/generators/module_selection.py` (menu, parsing, resolution), `src/fastapi_modular_framework/cli/generators/requirements.py`
(requirements mapping), `src/fastapi_modular_framework/cli/commands/create_project.py` (options and flow). There is no second registry or
resolver: dependency closure is `ModuleRegistry.resolve(names, include_dependencies=True)`; the menu and the validation
only read the manifest metadata, so no provider, route or command module is imported to show module information.

### Options
| Option | Meaning |
|---|---|
| *(none)* in a terminal | interactive menu (below) |
| `--modules a,b,c` / `-m` | comma-separated modules; `core` or `""` = core only; names are case-insensitive, `rate-limiting` = `rate_limiting`; duplicates are ignored; an empty entry (`a,,b`) is an error |
| `--no-interaction` / `-n` | never prompt. Without `--modules` the project is **core only** |
| `--yes` / `-y` | accept automatically added required dependencies |
| `--path`, `--force` | unchanged |

* No terminal (stdin or stdout piped, CI) behaves like `--no-interaction`, so every pre-Phase-5 invocation keeps working
  and produces a core-only project.
* `--modules` that needs dependencies it does not list (`--modules auth`): in a terminal the resolved configuration is shown
  and confirmed (`Continue with this configuration? [Y/n]`; **No** returns to the menu); with `--no-interaction` (or no
  terminal) it fails with exit code 2 and the message names the missing modules and the two ways out (list them, or `--yes`).
  Nothing is created on failure.
* Unknown names are rejected with a suggestion (`Unknown module 'authh'. Did you mean 'auth'?`) and the module list;
  `testing` is development-only and rejected as a runtime module.
* The project name and the target directory are validated **before** any question is asked.
* `q`, Ctrl+C or end of input cancels (`Cancelled. No project was created.`, exit code 1).

### Interactive menu
```
==================================================
       FASTAPI PROJECT CONFIGURATION
==================================================
[Core]
  1. Core                (Required)
[Optional Modules]
  2. Database ... 10. Rate Limiting
Enter module numbers (or names) separated by commas.   Press ENTER for Core Only.   Press Q to cancel.
```
Numbers and names may be mixed (`2,auth`); `1` (core) is accepted and changes nothing; duplicates are ignored; an invalid
answer prints the reason (and a suggestion for a misspelt name) and asks again. The menu lists `selectable_modules()`:
every registry module with a provider that is neither core nor development-only (so `testing` never appears).

### Dependency resolution (required dependencies only)
| Selected | Final `FRAMEWORK_MODULES` | Added |
|---|---|---|
| *(nothing)* | `["core"]` | – |
| `auth` | `["core","database","auth"]` | database |
| `scheduler` | `["core","database","queue","scheduler"]` | database, queue |
| `notifications` | `["core","database","notifications"]` | database |
| `storage` | `["core","storage"]` | – |
| `queue` | `["core","queue"]` + `QUEUE_DRIVER=redis` (see below) | – |

`optional_requires` (queue → events/database, notifications → queue/auth, storage → queue, rate_limiting → cache,
events → queue, scheduler → events) are **never** enabled automatically. The list is written in the registry's
deterministic topological `(order, name)` order whatever the input order. `ProjectGenerator(destination, modules=...)`
validates its input with the same registry and refuses a list that is missing a required dependency; `modules=None` keeps
the Phase 4 behavior (core only, written as `FRAMEWORK_MODULES=[]`).

`queue` alone: `QUEUE_DRIVER` defaults to `database`, which needs the `database` module, but the registry only lists
`database` as an *optional* integration of `queue`. Rather than silently enabling `database`, the generated project uses
`QUEUE_DRIVER=redis` (written to `.env.example` and the `ProjectSettings` default) and `redis` is added to the requirements.
Select `database` as well to use the database queue.

### What is written
* `.env.example`: `FRAMEWORK_MODULES=["core","database","auth"]` (compact JSON), then commented, secret-free hints for each
  selected module (`# --- auth ---`, `# JWT_SECRET_KEY=...`).
* `config/settings.py`: the same list as the `ProjectSettings.FRAMEWORK_MODULES` default (still the framework's Pydantic
  settings; no global state is touched).
* `README.md`: the enabled modules and how to change them. `requirements.txt`: below.

### `requirements.txt` generation
Layout: runtime requirements (core, then each module's packages in registry order, duplicates removed by canonical name),
an optional `# Optional packages, NOT installed by default` comment block, the framework-integration note, then
`# Development and tests` (pytest, httpx2, httpx; always last and separate from runtime requirements).

The manifest lists every package a module *can* use (`ModuleSpec.extra_dependencies`, distribution names, no versions).
`requirements.py` classifies them from an audit of the real imports (verified by a subprocess test that blocks every package
not in the generated list and then builds the application and loads the commands):

| Module | Installed by default | Optional (comment only) |
|---|---|---|
| core | fastapi, uvicorn[standard], pydantic, pydantic-settings, typer, rich, python-dotenv | – |
| database | SQLAlchemy, alembic, psycopg[binary] (default `postgresql+psycopg` driver) | – |
| auth | argon2-cffi, PyJWT, email-validator (+ database) | – |
| cache | – | redis (`CACHE_DRIVER=redis`) |
| queue | – (database driver) | redis (`QUEUE_DRIVER=redis`; installed when `database` is not selected) |
| scheduler | cronsim (+ database, queue) | redis (`SCHEDULER_LOCK_DRIVER=redis`) |
| notifications | email-validator (+ database) | firebase-admin (`PUSH_DRIVER=fcm`), Jinja2 (notification templates) |
| storage | – (local disk) | boto3 (`STORAGE_DEFAULT_DISK=s3`) |
| rate_limiting | PyJWT | redis (`RATE_LIMIT_DRIVER=redis`) |
| events | – | – |

Import names are not distribution names (`jwt` → `PyJWT`, `argon2` → `argon2-cffi`, `firebase_admin` → `firebase-admin`,
`email_validator` → `email-validator`, `psycopg` → `psycopg[binary]`); `DISTRIBUTIONS` is keyed by distribution name and a
test checks it against the manifest and the driver rules. Existing version ranges of the framework's own `requirements.txt`
were preserved; ranges for packages it never pinned (redis, boto3, cronsim, Jinja2, firebase-admin) are bounded to the
next major version (not verified against a package index in this environment).

### Limitations
* There is no general driver-selection system: the generated project uses each module's default driver. Choosing Redis,
  S3 or FCM means editing `.env` and installing the package listed in the comment; the framework already fails at startup
  with an actionable message when a selected driver's package is missing. (The one exception is `queue` without `database`.)
* `phonenumbers` was removed from the notifications manifest entry: no code imports it (SMS numbers are validated with an
  E.164 regex in `src/fastapi_modular_framework/notifications/messages.py`, and there is no built-in SMS driver, `BUILTIN_SMS = {}`). A future SMS
  driver that needs it must declare it again together with its driver rule.

* Every manifest dependency must be classified (default runtime, driver-specific, or documented optional); a regression test
  enforces this and also rejects unused entries in `DISTRIBUTIONS`.
* Generated projects do not contain Alembic scaffolding: the framework's migrations (users, queue, scheduler, notifications)
  are bundled in the installed package and `python manage.py migrate` applies them without an `alembic.ini`
  (see `docs/migration-packaging.md`). Nothing is migrated or connected to during project creation.
* The `health` command checks the installed framework package (components and directories), the project's `tests/` and
  `manage.py`, the configuration, the database and the bundled migrations.

### Framework changes made for this phase (found by the import audit)
Core-only and non-database projects could not run `manage.py` without SQLAlchemy/Alembic because two core-level places
imported them eagerly: `src/fastapi_modular_framework/cli/services/health.py` (database and migration services, now imported lazily and the checks
are skipped when the packages are missing) and the `ask_confirmation` helper, which lived in the database command
`rollback` and was imported by the storage, queue and scheduler commands (now in `src/fastapi_modular_framework/cli/commands/runner.py`;
`rollback` still exposes it).

## Module scaffolding (Phase 6)

`create:project` now also generates **project-owned** files for the modules of the final resolved list (full audit, design and
file table: `docs/architecture/module-scaffolding.md`). The code is in `src/fastapi_modular_framework/cli/scaffolding/` (frozen-dataclass `SCAFFOLDS`
catalog, a per-generation `ScaffoldRegistry`) and `src/fastapi_modular_framework/cli/templates/project/modules/`.

```bash
python manage.py create:project BlogAPI --modules core                  # core only: no extra files
python manage.py create:project BlogAPI --modules database,auth         # + models/, modules/auth/
python manage.py create:project BlogAPI --modules scheduler --no-interaction --yes
                                                                        # + models/, modules/queue/, modules/scheduler/, providers/
python manage.py create:project BlogAPI --modules storage               # + modules/storage/ (no queue)
```

* **Framework implementation vs project-owned code.** Managers, providers, drivers and middleware stay in the framework and are
  imported, never copied. The project owns `modules/<module>/` (starter code, templates, README), `providers/` (subclasses of
  the framework providers that add the project's jobs, listeners, tasks, notifications and rate-limit policies; the framework's
  documented extension points), `models/` and its routes. Module configuration is environment settings; optional external
  integrations (Redis, S3, Firebase, SMTP, Jinja2) are never installed implicitly.
* **Application factory.** `main.py` still calls the framework's `create_application`; with provider overrides it passes
  `provider_classes=provider_classes(settings)` (the framework's own plan with the project subclasses substituted).
* **Dependency-aware.** Scaffolds, settings, `.env.example`, requirements and the README all use the resolved list; optional
  integrations are not scaffolded; a disabled module has no folder and its provider is never imported.
* **README** is composed from the enabled modules only (a core-only README mentions no queue, Redis, S3 or authentication
  setup); `tests/test_modules.py` is generated for projects with modules.
* **Safety.** Scaffold paths and the core files are checked together (unsafe/duplicate paths are errors before anything is
  written); staging, atomic install, `--force` and existing-directory protection are the Phase 4 ones.

### Known limitations
* Project models cannot be discovered by the framework's Alembic environment yet (no `alembic.ini` is generated, nothing is
  migrated); see the "Gaps" in `docs/architecture/module-scaffolding.md`.
* Event auto-discovery scans only the framework's listener package, so listeners are registered through `LISTENERS`. Project
  providers do load in `queue:work`, `schedule:*` and `event:list` (see "Project providers in CLI processes" in
  `docs/architecture/module-scaffolding.md`).
* The `make:*` generators work inside a generated project (they write into its own package); `make:migration` is refused there (see `docs/migration-packaging.md`) and `make:command`/`make:middleware`/`make:provider` generate files that the framework does not register automatically (each prints how to register it).
