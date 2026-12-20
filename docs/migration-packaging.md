# Migration packaging

All seven migrations ship inside the package and keep their revision ids and order:

| Revision | File (below `fastapi_modular_framework/`) |
|---|---|
| `0001_create_users` ... `0004_rbac_refresh_tokens` | `migrations/versions/` |
| `0005_create_queue_tables` | `queue/migrations/` |
| `0006_create_scheduler_tables` | `scheduler/migrations/` |
| `0007_create_notifications_table` | `notifications/migrations/` |

The chain is linear (`0004 -> 0005 -> 0006 -> 0007`), so it is always bundled completely; the tables of a module that is
not enabled are created but unused, exactly as before packaging. Nothing is generated at install time.

## How they are found

* **Installed projects (no `alembic.ini`):** `MigrationService.for_project(root)` builds an Alembic `Config` from package
  resources (`bundled_config()`): script location `migrations/` (with `env.py` and `script.py.mako`) and the four version
  directories. `env.py` reads the active settings (`get_settings()`, which honours the project's settings factory).
  `python manage.py migrate`, `migrate:status`, `migrate:history`, `migrate:rollback`, `migrate:reset` and `health` use it.
* **Framework checkout:** the root `alembic.ini` points at the same directories under `src/`; a project that has its own
  `alembic.ini` keeps using it (the existing behaviour).
* `make:migration` is refused when the bundled migrations are in use: it would have to write into the installed package.

## Project migrations

A project generated with a database module owns a second, independent migration chain in its own `migrations/` directory:

* `create:project` writes `migrations/` (marker, managed `env.py`, `script.py.mako`, `versions/`, README) and appends
  `[tool.fastapi-modular.migrations]` to `pyproject.toml`. Core-only projects get neither. A project generated before this
  existed is initialised by its first `make:migration` (the same shared code; nothing is overwritten, and a failure restores
  the project exactly as it was).
* `migrate` runs the framework scope first, then the project scope. `--scope framework|project|all` (default `all`) selects
  one; `migrate:status` and `migrate:history` accept the same option and stay read-only. The two scopes use separate version
  tables (`alembic_version` and `alembic_version_<package>`).
* `make:migration` autogenerates (or `--empty`) into `migrations/versions/` with a project-specific revision id and file name.
  Only project tables are compared; framework tables are never touched, `drop_table` is never emitted in `upgrade()` and a
  generated `downgrade()` drops only tables the same revision created. A foreign key to `users.id` / `roles.id` stamps
  `framework_requires = "<framework revision>"`, which `migrate` enforces. Revisions are never written into site-packages.
* Models are discovered through the configured models module (every submodule, in sorted order). `make:model` appends its
  import to `models/__init__.py` only when that file still carries the scaffold marker comment.
* A project with its own `alembic.ini` (a framework checkout or a user-owned Alembic setup) keeps its previous behaviour, and
  an existing `migrations/` directory that is not managed here is never adopted or modified.

### Collision pre-flight

Before any DDL of either scope, `migrate` runs a read-only check (SELECT/PRAGMA only; revisions are read, not executed):
a pending framework revision whose table already exists, a pending project revision that creates a reserved framework table
or a version table, and — for `--scope all` only — the same table created by a pending framework and a pending project
revision. A refusal names the table and revisions and changes nothing.

### Executing, rolling back and resetting (Phase 3.4)

* `migrate [--scope all|framework|project]` runs the framework scope first, then the project scope, each in its own transaction on
  PostgreSQL. A project failure after a framework success reports both scopes (what was applied, what failed, what did not run, the
  current revisions) and tells you to fix the project migration and run `migrate --scope project`; the framework stays upgraded.
  Re-running is always safe. On SQLite and other dialects DDL may not be transactional, so a failed run can be partially applied:
  the report says so; restore a backup if the state is not what you expect.
* `rollback [--scope framework|project] [--steps N | --to REVISION] [--confirm-revision ID] [--yes]` works on **one** scope
  (`--scope all` is refused). The default scope is the **project** when project migrations are configured, else the framework.
  Scope, current revision, target revision, the revisions to be undone and the data-loss warning are printed first. The target is
  resolved to an absolute revision, and the runtime verifies after taking the migration lock that the database is still where you
  confirmed it (a runner that waited for the lock cannot undo something different).
* **Production** (`ENVIRONMENT=production`): rolling back the framework scope is **blocked completely** for every layout (no flag
  overrides it; restore a backup and deploy the previous framework package). A project rollback needs its target revision confirmed:
  type it, or pass `--yes --confirm-revision <target>`; `--yes` alone fails.
* Before any DDL, rollback and reset refuse: a range that contains an irreversible revision (the framework's
  `0003_hash_plaintext_passwords`, or a project revision whose `downgrade()` unconditionally raises `NotImplementedError`), and a
  framework rollback while an applied project revision declares a `framework_requires` that the rollback would undo.
* `migrate:reset [--scope project|framework|all]` (default: project when configured) is disabled in production, resets project
  before framework, and refuses up front when the framework range is not reversible, so nothing is changed.
* `migrate:status` and `migrate:history` accept `--json` (read-only commands only).
* Pre-flight additions: a pending project revision may not create a table that already exists (use a scratch database or an
  `--empty` baseline), may not name a framework revision in `down_revision` or `depends_on` (`framework_requires` is only a static
  minimum-framework annotation, never an Alembic dependency), and hand-written foreign keys to framework tables are limited to
  `users.id` and `roles.id`.
* Exit codes: `0` success, `2` invalid option or combination (unknown scope, `rollback --scope all`, `--steps` with `--to`), `1` a
  refusal, a declined confirmation or a failed run. Messages never contain credentials, URLs or absolute paths.
* PostgreSQL and PgBouncer behaviour (the lock, timeouts and transactional rollback) is verified by the Docker integration gate of Phase 3.6; see `docs/integration-testing.md` and "Running behind PgBouncer" below.

### Validation: `migrate:check` (Phase 3.5)

```
python manage.py migrate:check [--scope all|framework|project] [--models] [--offline] [--json]
```

Read-only; allowed in every environment (including production); takes **no lock**. Exit `0` = no errors (warnings and info never fail the
command), `1` = at least one error, `2` = usage error. By default it reads revision files with `ast` only: it **does not import or run** any
revision file, never calls `upgrade()`/`downgrade()`, and does not import your application code. The database is only read (`SELECT`/`PRAGMA`).

* `--offline` skips every database check (CI without a database). Without it, an unreachable database is an **error**, never a silent skip.
* `--models` also imports the project's models (this runs your model code in the CLI process), validates ownership and foreign keys, reports
  **pending autogenerate operations as an error**, lists tables owned by neither scope, and on PostgreSQL prints the database *name* and the
  derived advisory-lock key (diagnostic only; no URL or credentials).
* `--json` prints `{"ok", "summary", "scopes", "offline", "findings": [{"id", "scope", "severity", "message", "fix", "file"?}]}`.

| Id | Severity | Meaning |
|---|---|---|
| `MC-CFG-1` | error | project configuration, marker, `env.py` or directory invalid / not configured |
| `MC-CFG-2` | error | invalid or clashing version table name |
| `MC-CFG-3` | warning | stored version table differs from the name generated for the package (the stored name is used) |
| `MC-CFG-4` / `MC-CFG-5` / `MC-CFG-6` | warning / error / info | missing `script.py.mako` / missing `versions/` / legacy `alembic.ini` |
| `MC-CHN-1`…`4` | error | unreadable revision file, duplicate id, missing parent, multiple heads or a cycle |
| `MC-CHN-5` / `MC-CHN-7` | info | merge point / irreversible revision ("not reversible below 0003…") |
| `MC-CHN-6` | error | the bundled framework chain is damaged |
| `MC-X-1` | error | a project revision names a framework revision in `down_revision`/`depends_on` (use `framework_requires`) |
| `MC-X-2` | error | `framework_requires` malformed or unknown |
| `MC-X-3` | error | duplicate table ownership: a project revision creates a framework table or a version table |
| `MC-X-4` | error | a project revision operates on a framework table (`add_column`, `drop_table`, `create_index`, …) |
| `MC-X-5` | error | a project revision imports framework models, services or repositories |
| `MC-X-6` | error / warning | foreign key to an unsupported framework table / missing `ondelete` |
| `MC-X-7` / `MC-X-8` / `MC-X-9` | warning / warning / info | raw SQL naming a framework table / non-literal table name / upgrade drops a project table |
| `MC-MOD-1`…`6` | error / warning | (`--models`) import failure, duplicate mapping, reserved name, model foreign keys, no tables, unmapped tables |
| `MC-DB-1` | error / skip | database unreachable / skipped by `--offline` |
| `MC-DB-2` | error | database revision unknown, or several rows in a version table |
| `MC-DB-3` | error / warning | unmet `framework_requires`: a warning only with `--scope all` when the same `migrate` run applies the framework revision first; an error otherwise |
| `MC-DB-4` | error | a pending revision creates a table that already exists (collision pre-flight) |
| `MC-DB-5` | info | applied / pending counts |
| `MC-DB-6` / `MC-DB-7` / `MC-DB-8` | error / warning / info | (`--models`) pending autogenerate operations / tables owned by neither scope / database name and lock key (PostgreSQL) |

Static analysis cannot prove dynamic constructs (computed table names, raw SQL); those produce warnings, never a silent pass. A passing check proves
the configured policy holds, not that a migration is semantically correct. CI example: `python manage.py migrate:check --offline --json` (static) and
`python manage.py migrate:check --models` against a throw-away database (full).

#### Foreign keys to framework tables (FK-safe contract)

| Target | Supported | Notes |
|---|---|---|
| `users.id`, `roles.id` | yes | set `ondelete` explicitly (`CASCADE`, `SET NULL` or `RESTRICT`); the framework hard-deletes these rows |
| any other framework table or column | no | `MC-X-6` / `MC-MOD-4` |

### Adopting an existing database

The first autogenerate is refused when project tables exist without project history (no `alembic stamp`). Generate it against
a scratch database, or write an `--empty` baseline revision and review it.

## Integrity

* Revision ids, `down_revision` chain and order are unchanged; existing databases upgrade as before.
* The files moved byte-for-byte, with one exception forced by the namespace change: `0003_hash_existing_plaintext_passwords.py`
  imports `fastapi_modular_framework.core.security` instead of `app.core.security` (one line; the old hash was
  `d1fff457…df64`, the new one is `6074a902…e3ef`). `tests/test_project_requirements.py` pins all seven hashes.
* `core/security.py` imports `argon2`/`jwt` lazily, so the chain runs without the `auth` extra (0003 only hashes when
  plaintext passwords exist).


### Running behind PgBouncer (Phase 3.6)

Verified against PgBouncer 1.26.2 (and a 1.20.1 control) in `pool_mode = transaction`, with PostgreSQL 15, 16 and 18:

* The migration lock is a **transaction-scoped** advisory lock (`pg_advisory_xact_lock`) taken inside the migration transaction, together
  with `SET LOCAL` timeouts. Both live and die with one server connection's transaction, so they are safe with transaction pooling and
  never leak to other clients. A *session* advisory lock or a plain `SET` would leak (the gate proves this with negative controls).
* The lock key is derived from `current_database()`, so a PgBouncer alias name and the real database name use the same lock.
* Run migrations through the pooler or directly against PostgreSQL; the resulting schema is identical. Direct connections are still the
  conservative choice for a deploy step. A pool with every server connection busy makes the runner wait at the pooler (before
  `MIGRATION_LOCK_TIMEOUT` starts) until a connection is free or PgBouncer's own `query_wait_timeout` expires.
* A killed or terminated server connection fails the run cleanly and the transaction is rolled back; re-run the command.
* `MIGRATION_DDL_LOCK_TIMEOUT` expiry rolls the scope back as a whole but is reported as a generic `LockNotAvailable` failure (not
  "Another migration is running").
* PgBouncer older than 1.21 has no protocol-level prepared-statement support; the gate did not reproduce a failure with 1.20.1, but if
  you see "prepared statement ... does not exist", set `max_prepared_statements` (1.21+) or add `?prepare_threshold=0` to the URL.
