# STEP 9 – Phase 3.1: Project-owned migration architecture (design, revision 3)

**Status: FINAL OWNER APPROVAL RECEIVED – the Phase 3.1 architecture is fully approved (AD-1…AD-12 approved; OD-1…OD-8, the former open questions U-1…U-8, resolved in
`STEP_9_PHASE_3_1_DECISIONS.md`). Implementation proceeds phase by phase; Phase 3.2 (migration core) is the first phase and is documented in `STEP_9_PHASE_3_2_REPORT.md`.**
Revision 3 applies the owner's final answers. Companion files: `STEP_9_PHASE_3_1_TEST_PLAN.md`, `STEP_9_PHASE_3_1_DECISIONS.md`,
`STEP_9_PHASE_3_1_ARCHITECTURE_REVIEW.md` (the review record; its experiments E1–E12 are cited here).
Words "must/never" below are design requirements for the later implementation phases.

---

## 1. Current architecture findings (unchanged facts)

| Area | Finding |
|---|---|
| Chain | One linear chain `0001_create_users` → `0002_rename_password_hash` → `0003_hash_plaintext_passwords` → `0004_rbac_refresh_tokens` → `0005_create_queue_tables` → `0006_create_scheduler_tables` → `0007_create_notifications_table`. Files: four versioned scripts in `migrations/versions/` (0001–0004), and one each in `queue/migrations/`, `scheduler/migrations/`, `notifications/migrations/`. |
| Alembic config | Installed projects have **no `alembic.ini`**. `cli/services/migrations.py::bundled_config()` builds a `Config` in code (`script_location=<package>/migrations`, `version_locations` = the four directories). The framework checkout has a root `alembic.ini` with the same locations. |
| Selection | `MigrationService.for_project(root)`: a root `alembic.ini` wins, otherwise `bundled_config()` and `self.bundled = True`. |
| Environment | `migrations/env.py` (shipped in the package) reads `get_settings().sqlalchemy_database_url`, imports only the four framework model packages, `target_metadata = Base.metadata`, default version table `alembic_version`, one transaction per upgrade, no `include_object`. |
| Tables | Nine framework tables (`users, roles, user_roles, refresh_tokens, queued_jobs, failed_jobs, scheduler_runs, scheduler_locks, notifications`) on the single `database/base.py::Base`. The chain creates **all nine for every project, regardless of enabled modules**. |
| Commands | `make:migration`, `migrate`, `migrate:status`, `migrate:history`, `rollback`, `migrate:reset`; `health` reads migration state. `migrate:reset` is blocked in production, requires typed confirmation. |
| Irreversible step | `0003_hash_plaintext_passwords.downgrade()` always raises. A framework downgrade can therefore never go below `0003`, and `migrate:reset` cannot succeed on any database at or beyond it (review E6). |
| Concurrency today | No lock. Four concurrent upgrades on an empty PostgreSQL database: 1 succeeds, 3 fail with `UniqueViolation` (review E9); the database stays consistent thanks to transactional DDL. |
| Generator | `create:project BlogAPI` → `blog-api/` with package `blog_api/`; `pyproject.toml` has `[tool.fastapi-modular] package = "blog_api"`; **no `alembic.ini`, no migrations directory**. |

### Why project-owned migrations are unsupported today
1. A generated project has no migrations directory and no `alembic.ini`, so the bundled (read-only) config is used.
2. `create_revision` refuses on the bundled config (it would write into site-packages).
3. The framework `env.py` imports only framework models; project models are never registered.
4. One chain/one version table: a project revision would descend from `0007` and create two heads at the first framework release.
5. No ownership filter: autogenerate in a shared environment can propose `DROP TABLE` for tables it does not own (E2: even for `alembic_version`).
6. No configuration point (migrations directory, models module, version table).
7. No serialisation of concurrent upgrades.

---

## 2. Architecture decision (AD-1) – Option C

**Two independent Alembic environments, two independent version tables.**

| | Framework scope | Project scope |
|---|---|---|
| Revisions | the existing seven, **unchanged** (ids, parents, bytes, hashes) | the project's own, chain starts at `down_revision = None` |
| Location | inside the installed package (read-only) | `<project>/migrations/versions/` |
| Version table | `alembic_version` (unchanged) | stable, project-specific, explicit (§4) |
| Environment | package `migrations/` (shared helper, §6) | project `migrations/env.py` shim calling the same helper |
| Writer | framework scope only | project scope only |

Rejected: A (shared chain; two heads at the first framework release) and B (branch labels in one table; couples failure domains).
Framework releases after project revisions exist are safe because project revisions never name framework revisions as parents.
Cross-scope ordering is enforced by the tooling (§5.4, §7), not by Alembic.

---

## 3. Metadata ownership (AD-8, AD-9)

### 3.1 One shared `Base`, ownership by mapped-class module
* The shared `Base` and its single `MetaData` stay (existing projects, FK-by-name such as `ForeignKey("users.id")`).
* **Framework tables** = tables of mappers whose class module starts with `fastapi_modular_framework.` (review E8: exactly the nine
  tables, independent of import order, every table has a mapper). **Project tables** = all other tables of `Base.metadata`.
* Classification is computed **lazily after all imports**, never from a snapshot taken at an arbitrary point (review E7 showed snapshots
  misclassify when project models are imported first).
* A **pinned framework table-set test** fails when the derived set differs from the pinned nine; adding a framework table is a reviewed change
  that also updates the reserved list (§3.4).
* A project table with the name of a framework table cannot exist in one `MetaData` (SQLAlchemy raises); the project environment additionally reports it
  with an actionable message before any revision is written.

### 3.2 Project model discovery
The project environment imports the module named in the project configuration (`models_module`, default `<package>.models`), which must
import every project model module (the generated `models/__init__.py` already says so). Import errors are reported by module name (no tracebacks,
no secrets). Zero discovered project tables makes autogenerate refuse unless `--empty` is used (guards a wrong `models_module`).

### 3.3 Autogenerate rules (AD-9)
The project environment installs an `include_object` filter and these rules:
1. Only **project-owned tables** and their columns, indexes and constraints participate; framework tables and everything else are invisible.
2. **Both version tables** (`alembic_version` and the project table) are excluded (E2: unfiltered autogenerate proposed `drop_table('alembic_version')`).
3. Tables present in the database but absent from the models (unknown, other applications, framework, removed models) are **never** dropped.
4. **`drop_table` is never generated automatically.** Removing a table needs a hand-written, reviewed revision (`make:migration --empty`).
   Autogenerate output may still contain `drop_column`/`drop_index`/`drop_constraint` for **owned** tables; every generated revision must be reviewed (data-loss capable).
5. Foreign keys from project tables to framework tables are rendered normally (`ForeignKeyConstraint(['author_id'], ['users.id'])`, E3) and fill `framework_requires` (§5.4).
6. When the database contains tables unknown to both scopes, `migrate:check --models` reports them as informational WARNs (never errors, never acts on them).
The same `include_object` ownership logic is also added to the framework environment (§6) so a framework developer running autogenerate against a mixed database cannot be offered drops for project tables.

### 3.4 Reserved framework table list and collision checks (AD-3)
* No mandatory project table prefix.
* The package ships a **reserved table list** (a package resource): the nine current names, plus names added by later framework releases, each tagged with the framework revision that creates it. A test pins it to the derived set.
* **Collision checks happen before any migration runs:**
  1. Before every framework-scope upgrade: for each pending framework revision, every table it creates must not already exist in the database. An existing table = collision → refuse, nothing changed (fixes today's late "relation already exists" failure).
  2. `make:migration` and `migrate:check` refuse project models/revisions whose table names are reserved (AST check of `op.create_table`/`op.*` first arguments in project revisions).
  3. Before the project-scope upgrade: reserved-name check of pending project revisions.
* Deferred (not decided): whether future framework tables use a reserved prefix (proposal `fmf_`), see DF-1 in `STEP_9_PHASE_3_1_DECISIONS.md`.

---

## 4. Version tables and project configuration (AD-2, AD-6)

### 4.1 Project version table
* Generated **once** – at project creation, or at the first `make:migration` of an existing project (§5.1) – and written explicitly into project configuration; **never derived at runtime**, never recomputed when the package is renamed.
* Generation rule: `alembic_version_` + package name (lower case, `[a-z0-9_]`); if the result exceeds 63 characters it is truncated and suffixed with the first 8 hex characters of the SHA-256 of the full package name (stable, deterministic; OD-5). Example for `BlogAPI`: `alembic_version_blog_api`.
* Validation at every load (not generation): matches `^[a-z_][a-z0-9_]{0,62}$`; ≠ `alembic_version`; not in the reserved framework list; framework and project version tables are in the same schema.
* An absent project table with existing project tables or applied revisions on record elsewhere is reported by `status`/`check` (wrong-name protection), never "fixed" automatically.

### 4.2 Project configuration (explicit, written by the generator)
`pyproject.toml` of the generated project:

```toml
[tool.fastapi-modular]
package = "blog_api"

[tool.fastapi-modular.migrations]
enabled = true
directory = "migrations"
version_table = "alembic_version_blog_api"
models_module = "blog_api.models"
```

### 4.3 Explicit framework-owned marker (AD-6)
* The project scope is active **only if** `[tool.fastapi-modular.migrations].enabled = true` **and** the directory contains the framework marker file
  `migrations/.fastapi-modular-migrations` (JSON: `{"schema": 1, "package": "blog_api"}`) **and** the project's `migrations/env.py` is the framework shim (recognised by a fixed managed header line). The marker's `package` must equal the configured package.
* An arbitrary `migrations/` directory (including a developer's own Alembic setup) is **never activated**. If it exists without marker/configuration it is ignored, and `make:migration` refuses to write into it (it explains how to choose another directory).
* **Configured but missing** (configuration says enabled, directory/marker/shim absent or inconsistent) is an **error** for every command that touches the project scope, including `status`, `check` and `health`. A project without configuration has no project scope and every command behaves as today.
* Deployment note: the image must contain `manage.py`, `pyproject.toml` and `migrations/`.

---

## 5. Directory structure, CLI and rules

### 5.1 Generated structure for `python manage.py create:project BlogAPI --modules database,auth`

```
blog-api/
├── blog_api/
│   ├── __init__.py
│   ├── main.py
│   ├── api/ …                              (unchanged)
│   └── models/__init__.py                  # imports every project model
├── config/settings.py
├── migrations/                             # NEW (database module only), project-owned, committed
│   ├── .fastapi-modular-migrations         # framework marker (schema 1)
│   ├── env.py                              # 3-line shim: managed header + call into the framework helper
│   ├── script.py.mako
│   ├── versions/.gitkeep
│   └── README.md
├── tests/ …
├── manage.py
├── pyproject.toml                          # + [tool.fastapi-modular.migrations] (§4.2)
├── requirements.txt
├── .env.example
└── README.md                               # "Database" section rewritten
```
Core-only projects get none of this. No framework migration source is copied. Existing generated projects get the same files on the first
`make:migration` **only when** no `migrations/` directory exists (never overwrites, never adopts a foreign directory); every created path is printed. For such projects the command also **appends** the `[tool.fastapi-modular.migrations]` table (with the version-table name generated at that moment, §4.1) to the existing `pyproject.toml` **by appending only that table at the end of the file; every other existing byte is preserved** (a missing final newline is the only addition before it); it refuses if `pyproject.toml` is missing, unparsable or already contains that table with different values.

### 5.2 CLI (AD-4): `--scope all|framework|project`, plus `migrate:check`; **no aliases**

| Command | Semantics | Destructive / protection |
|---|---|---|
| `migrate [--scope S]` | Default `all`. Order: framework, then project. Pre-flight (read-only): connectivity, histories valid, collision checks (§3.4), requirement check (§5.4), then each scope upgrades in **its own single transaction** (§6). | not destructive |
| `make:migration MESSAGE [--empty]` | project scope only; never writes into the package. Autogenerate follows §3.3; refuses on a stale framework scope, zero discovered tables (unless `--empty`), or a foreign directory. | writes a file |
| `migrate:status [--scope S]` / `migrate:history [--scope S]` | read-only, one section per scope; default `all` | read-only |
| `rollback [--steps N] [--scope project\|framework]` | `all` is **not accepted**. Default scope = **project when a project scope is configured**, else framework (today). Always prints **scope, current revision, target revision and data-loss warning** before the confirmation. | destructive (§5.3) |
| `migrate:reset [--scope project\|framework\|all]` | default = project when configured, else framework. Downgrades to base in the order project → framework. Blocked in production (existing). **Pre-flight refuses** a framework/all reset when the framework scope is at or beyond the irreversible revision `0003` **before changing either scope** (nothing is changed, so project data is never destroyed by a reset that cannot finish; OD-7). | **most destructive** |
| `migrate:check [--models]` | read-only validation for CI (§7.2). Exit 0/1. `--models` additionally dry-runs autogenerate (project scope), lists unknown tables and prints the database identity and the derived advisory-lock key (diagnostics only). | read-only |

### 5.3 Rollback protection (AD-5)
* **Framework scope is blocked entirely in production** (no flag, no override). The documented way back is restore-from-backup plus the previous package version.
* Outside production, framework rollback additionally requires: no applied project revision requires the revision being undone (§5.4), and the target must not cross an irreversible revision (static list shipped with the package; currently `0003_hash_plaintext_passwords`) – checked before any DDL.
* **Project rollback in production requires explicit confirmation**: an interactive typed confirmation of the **target revision id**, or non-interactively `--yes --confirm-revision <target-id>`. `--yes` alone **fails** in production (non-zero exit, nothing changed); a wrong id also fails (OD-4).
* Outside production: the existing prompt and `--yes`.
* Step counting (`--steps`) is resolved **within the chosen scope's chain only**.

### 5.4 Project → framework requirements (FK-safe contract, AD-10)
* A project revision may declare `framework_requires = "<framework revision>"`; autogenerate fills it automatically for FKs to framework tables from a package resource map (table → the revision that created it), which a test regenerates from the chain.
* Before a project upgrade: the framework revision recorded in `alembic_version` must be ≥ the maximum required revision; otherwise refuse (nothing changed).
* Framework rollback is refused while an applied project revision requires the revision being undone. PostgreSQL would also refuse the DDL (E5: `DependentObjectsStillExist`, whole downgrade rolled back) but SQLite would not, so the tool check is the primary protection.
* **Supported framework FK targets (documented contract, tested; OD-6).** Verified against migrations 0001, 0004–0007 and the model definitions:

  | Table.column | Definition (migration = model) | Supported FK target? | Compatibility policy |
  |---|---|---|---|
  | `users.id` | `Integer`, primary key (0001) | **Yes** | name, type (`Integer`) and primary-key status never change within a major version; table never renamed/dropped; rows are **hard-deleted** by the framework (`DELETE /users/{id}`), so project FKs must declare `ondelete` explicitly |
  | `roles.id` | `Integer`, primary key (0004, four seeded roles) | **Yes** | same policy as `users.id` |
  | `user_roles.id` | `Integer`, surrogate primary key (0004); the association is identified by the unique pair `(user_id, role_id)` | **No** | association rows are created and deleted by role assignment; the surrogate id carries no meaning; reference `users.id`/`roles.id` instead |
  | `refresh_tokens.id` | `Integer`, primary key (0004) | **No** | security-sensitive rows, revoked/expired and removed by the framework (Phase 2 session revocation) |
  | `queued_jobs.id` | `String(36)`, primary key (0005) | **No** | rows deleted when a job finishes or is cancelled (`queue/drivers/database.py`) |
  | `failed_jobs.id` | `String(36)`, primary key (0005) | **No** | rows deleted on retry/forget/flush |
  | `scheduler_locks.key` | `String(255)`, primary key (0006) | **No** | ephemeral lease rows released and purged on expiry (`scheduler/drivers/database.py`); the key is a lock name, not an entity |
  | `scheduler_runs.id` | `String(32)`, primary key (0006) | **No** | history pruned by retention (`SCHEDULER_HISTORY_RETENTION_DAYS`) |
  | `notifications.id` | `String(36)`, primary key (0007) | **No** | rows deleted by the notification service; id doubles as idempotency key |

  Rules: only the two **Yes** rows carry a compatibility promise. Every other column of every framework table – including the primary keys above marked **No** – is **not** a supported FK target and may change in any release permitted by the additive policy (§8). Promoting a column to supported requires a documented policy, a test in U20 and an owner decision. A test (U21) requires every primary-key column of every framework table to be classified in this table.
* **Project data migrations must not import framework application models or services** (use `sa.table(...)`/`sa.column(...)`); `migrate:check` flags `import fastapi_modular_framework.models|services|repositories|…` in project revisions.

---

## 6. Locking and transactions (AD-7)

* Each scope upgrade runs in **one transaction** (`transaction_per_migration=False`, set explicitly in both environments).
* On PostgreSQL, the environment helper, **inside** the migration transaction and **before** `run_migrations()`, executes:
  1. `SET LOCAL lock_timeout = '<lock wait timeout>'`
  2. `SELECT current_database()`, then `SELECT pg_advisory_xact_lock(<key>)` where the key is **database-scoped** (§6.1)
  3. after the lock is held: `SET LOCAL lock_timeout = '<DDL timeout>'` so DDL waits are bounded too.
* **Session-level advisory locks are never used.** Verified basis: review E10 (`lock_timeout` applies to advisory locks), E11 (session locks leak across sessions behind a pooler), E12 (4/4 concurrent upgrades succeed with the transaction lock; waiters re-read the version table after acquiring it).
* The lock is released automatically on commit, rollback or connection loss: no keep-alive connection, no leaked lock. Under PgBouncer transaction pooling the lock and all statements of the scope run on one server connection (to be proven with a real PgBouncer in a disposable Docker container: tests C6a–C6f).
* Settings (new, defaults provisional until implementation testing): `MIGRATION_LOCK_TIMEOUT` (wait for the advisory lock, default 60 s) and `MIGRATION_DDL_LOCK_TIMEOUT` (default 10 s).
* The two scopes are two transactions; the gap between them is harmless: each scope re-reads its state after acquiring the lock.
* SQLite: concurrency is **best effort and unverified** (`BEGIN IMMEDIATE` through Alembic/pysqlite not tested); other dialects: documented single-runner. No lock statement is issued on non-PostgreSQL dialects.
* **`migrations/env.py` change (owner-approved, OD-1):** the lock must execute inside the migration transaction, so the bundled `env.py` receives a **backward-compatible** edit: it calls a shared helper (`fastapi_modular_framework/migrations/runtime.py`, new) for the ownership filter, lock/timeouts and the explicit `transaction_per_migration=False`. **Revision files `0001`–`0007` are not touched**; their SHA-256 pins stay; test V1 proves an identical resulting schema and identical executed DDL for an upgrade without options. No other `env.py` behaviour changes.

### 6.1 Database-scoped advisory lock key (OD-8)
* **One key for both scopes and for every application instance that shares the same database**, so migrations of that database are strictly serial (framework and project scopes never run concurrently).
* **Different databases do not block each other:** the key is derived from the identity of the *database*, and PostgreSQL advisory locks are in addition scoped to the database in which they are taken (the lock tag contains the database OID); the derivation makes the separation explicit and testable (P21) instead of relying on it silently.
* Derivation (stable, no randomness, no process state):
  `identity = current_database()` (the name reported **by the server**, inside the migration transaction – not parsed from the URL, so hostnames, IP aliases, PgBouncer aliases and ports used by different instances cannot produce different keys for the same database);
  `key = int.from_bytes(sha256(b"fastapi-modular-framework:migrations:v1:" + identity.encode()).digest()[:8], "big", signed=True)`.
  The namespace string and version (`v1`) are part of the framework contract; changing them is a breaking change.
* **Collision consideration (64-bit hash):** the key space is 2⁶⁴ signed values. A collision with another advisory lock used by an unrelated application in the *same database* has probability about n/2⁶⁴ for n foreign keys (negligible), and its only consequence is an **unnecessary wait**, bounded by `MIGRATION_LOCK_TIMEOUT` – never data corruption, because the lock only orders migrations. Applications should avoid taking advisory locks with this framework's key; the key can be printed by `migrate:check --models` (diagnostic) for investigation.
* Limits: renaming a database while a migration is running changes the identity (not a supported operation); two *clusters* with the same database name share a key but cannot interact, because advisory locks never cross clusters. Schemas inside one database share the key (harmless serialisation).
* No lock statement is issued on non-PostgreSQL dialects (§6 SQLite note).

---

## 7. Execution lifecycle

Mutating commands: (a) verify connectivity, (b) read both version tables, (c) refuse unknown or branched histories and configured-but-missing project scope, (d) run pre-flight checks (collisions, requirements, irreversible ranges), (e) execute scope transactions with the transaction lock, (f) re-read and print results. Errors are redacted exactly as today.

| Scenario | Behaviour |
|---|---|
| **Initial setup** | `migrate`: pre-flight → framework 0001→0007 (one transaction) → requirement check → project revisions (one transaction). Both version tables created. |
| **Framework migration** | `migrate --scope framework`: framework only; project untouched. |
| **Project migration** | `migrate --scope project`: requirement check (framework head ≥ required), then project upgrade. |
| **Framework upgrade (package ships `0008`)** | collision check for tables `0008` creates; `0008` applies first; project revisions unaffected (no shared chain). |
| **Project upgrade** | developer adds a revision; `migrate` applies it after the framework step. |
| **Project rollback** | scope project, steps counted on the project chain; prints scope/current/target; production: typed target-revision confirmation. |
| **Framework rollback** | blocked in production; elsewhere requirement and irreversibility pre-flight; never below `0003`. |
| **Reset** | project → framework; framework/all refused when ≥ `0003` (pre-flight) so partial destruction cannot happen. |
| **Status / history** | read-only; per scope; reports pending, unknown (database newer than the installed package), requirement state, configured-but-missing scope. |
| **Validation** | `migrate:check` (§7.2); `health` shows both scopes (read-only). |
| **Concurrent instances** | later runners wait on the transaction lock, then find nothing pending → exit 0; lock timeout → exit non-zero with both version tables unchanged. |

### 7.1 Failure and recovery
* PostgreSQL: a failing scope upgrade rolls back **that scope's transaction** entirely; the version table is unchanged; fix and re-run.
* Framework succeeded, project failed: framework stays upgraded; `migrate` resumes at the project step.
* Process killed: PostgreSQL rolls back the transaction and releases the lock automatically.
* Database newer than the installed framework (package downgrade): `status`/`history` work; all mutating commands refuse for both scopes.
* Lock timeout or DDL timeout (long transaction holding `ACCESS EXCLUSIVE` locks): fails after the timeout, nothing changed, clear message.
* SQLite/other: DDL may be non-transactional; recovery = restore a backup or a documented, manual `alembic stamp` of the last good revision (never a CLI default).
* Read-only standby, missing DDL privileges: clear error, no traceback, no credentials.

### 7.2 `migrate:check`
Validates (read-only, exit 1 on any error): single head per scope; database revisions known to the scripts; project scope configuration/marker/shim consistent; version-table names valid and distinct; project revisions do not operate on reserved/framework tables and do not import framework models/services; `framework_requires` satisfiable; collision pre-flight for pending framework revisions; irreversible-range report for framework scope (“not reversible below 0003”); with `--models`: no pending autogenerate operations and informational list of unknown tables. It never needs the project's secrets in its output.

---

## 8. Compatibility policy for the framework (AD-10)
* **Additive within a major version:** framework revisions added after `0007` may only create tables/indexes, add nullable or defaulted columns, and widen constraints. They never drop, rename, retype or tighten existing objects. Destructive changes are allowed only in a new major version via expand → migrate → contract across releases. Revisions `0001`–`0007` are the baseline (they predate the rule; `0002` renamed a column) and are never altered.
* A static test inspects framework revisions after `0007` for forbidden operations.
* Rolling deployments: old application instances run against the schema migrated by the newer package, which is why the rule exists.
* Framework migrations must not depend on application code that evolves (the precedent `0003 → core.security` is not repeated).
* The policy goes into `docs/versioning.md` in Phase 3.5.

## 9. Existing migrations 0001–0007 (AD-11)
Files, revision ids, `down_revision` links and SHA-256 pins are untouched by this design. Documentation corrections (Phase 3.5): `migrate:reset` and the README must state that `0003` is irreversible (reset and any framework rollback stop at `0003`; reset now refuses up front instead of failing mid-way); the README's "0001–0004" is corrected to seven revisions.

## 10. Security considerations
* Project `env.py`, revisions and models are developer-authored code run with the developer's privileges (same trust as `manage.py`); the framework only activates a migrations directory that carries its marker, lies inside the project root, and matches configuration.
* No credentials printed (URL redaction, SQLAlchemy errors reduced to class names – existing behaviour for both scopes).
* No `DROP TABLE` can be generated automatically; framework tables are invisible to project autogenerate; framework rollback is impossible in production; project rollback in production needs typed confirmation of the target.
* Locks are transaction-scoped (no leaked locks); timeouts bound waits.
* Recommended (documented, not enforced): a migration-only database role with DDL rights, separate from the runtime role.
* Raw `alembic` use bypasses the lock and ownership rules; the project shim refuses to run unless invoked by the framework CLI.
* Migration messages keep the validated-name pattern.

## 11. Backward compatibility
* `alembic_version`, revisions 0001–0007 and their hashes unchanged; existing databases need nothing.
* A project without `[tool.fastapi-modular.migrations]` behaves exactly as today (same commands, same defaults). New additive protections apply to everyone and have regression tests: transaction lock + timeouts, collision pre-flight, `migrate:reset` irreversible pre-flight (the command still fails non-zero, now before running).
* Module activation, optional dependencies, `check --deploy` (config-only, no DB) unchanged.
* New settings/configuration: `[tool.fastapi-modular.migrations]` keys, `MIGRATION_LOCK_TIMEOUT`, `MIGRATION_DDL_LOCK_TIMEOUT`.

## 12. Risks (see `STEP_9_PHASE_3_1_DECISIONS.md` for the register, including those design cannot remove)
Lock-timeout defaults; SQLite concurrency; PgBouncer behaviour with psycopg 3 prepared statements; the reach of the (approved) `env.py` edit, covered by V1; naming conventions on the shared `Base`; framework table-name policy for future releases.

## 13. Implementation phases (none started; each needs its own approval)
| Phase | Scope |
|---|---|
| 3.2 | Scope abstraction in `MigrationService`; configuration/marker detection; version-table settings; shared environment helper with transaction lock, timeouts, ownership filter (approved backward-compatible `env.py` edit, OD-1); reserved list and pinned-set tests; no behaviour change without project scope |
| 3.3 | Project environment shim, `make:migration` (project), autogenerate rules, requirement map, collision pre-flight |
| 3.4 | Generator (`migrations/`, configuration, marker), `rollback`/`migrate:reset` semantics and protections |
| 3.5 | `migrate:check`, `health`, documentation (`docs/migration-packaging.md`, README fix, versioning policy, FK-safe contract) |
| 3.6 | Full test matrix incl. real PostgreSQL **and real PgBouncer** gates, packaging scenarios, release notes |
