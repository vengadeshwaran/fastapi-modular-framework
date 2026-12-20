# STEP 9 – Phase 3.3: Project Migration Generator (implementation plan, revision 2)

**Status: PLAN ONLY – nothing in Phase 3.3 is implemented.** Revision 2 incorporates the architecture review. No source, test, migration or
package-configuration file was modified to produce this document and `STEP_9_PHASE_3_3_TEST_PLAN.md`; no database was touched; nothing was
installed, rebuilt or published. Awaiting explicit owner approval.

Authority: approved Phase 3.1 revision 3 (`STEP_9_PHASE_3_1_ARCHITECTURE.md`, `_TEST_PLAN.md`, `_DECISIONS.md`) and the Phase 3.2 implementation
(`STEP_9_PHASE_3_2_REPORT.md`). Ids: AD-n approved decision, OD-n owner decision, DF-n deferred, test ids (`U3`, `A24`, `P20`, …) from the Phase 3.1 test plan.

## 0. Changes in revision 2 (owner review)

| # | Revision | Where |
|---|---|---|
| 1 | `create:project` **now** writes the migration skeleton for database-enabled projects (core-only projects get none). The first `make:migration` of an existing project initialises it safely. Both paths use **one shared skeleton definition** (render + validate + pyproject table), so no initialisation logic is duplicated. (Replaces revision 1's OD-A, which deferred `create:project`.) | §2 |
| 2 | **Framework collision pre-flight is in Phase 3.3** (Arch §3.4, AD-3; tests F3, P20, X9, U8): read-only, runs before any migration DDL for either scope; covers tables owned by the framework, tables a **pending framework revision** will create, and reserved names in pending project revisions. | §4 |
| 3 | Preserved: OD-B (marker-guarded import append in `make:model`), OD-C (refuse first autogenerate when project tables exist without project history; `alembic stamp` deferred), OD-E (refuse duplicate slugs). | §3.5, §5, §6 |
| 4 | Explicit mapping to approved Phase 3.1 decisions and test ids; Phase 3.2 behaviour preserved; rollback, `migrate:reset`, `migrate:check` and `health` unchanged; Phase 3.4 out of scope. | §9, §10, §12 |

---

## 1. Audit of the current repository (facts verified in the tree)

| Area | Current state (file) | Consequence for 3.3 |
|---|---|---|
| Scope abstraction | `cli/services/migration_scopes.py`: `MigrationScope`, `load_project_scope(root)`, `ScopeConfigurationError`, `MARKER_FILENAME`, `SHIM_HEADER`, `MARKER_SCHEMA`. Project scope is active only with `enabled=true` + valid marker + managed `env.py` header + `versions/`. `alembic_config()` builds an in-code `Config` (no `alembic.ini`) with `fmf_*` attributes. | The skeleton must satisfy exactly this loader. The loader is the single source of truth and is **not changed**. |
| Service | `cli/services/migrations.py`: `MigrationService.for_project` (validates project config, returns the **framework** service), `for_scope(root, "framework"\|"project")`; project `create_revision` raises "not available yet"; `project_scope_notice()` is printed by `migrate`/`migrate:status`. | 3.3 replaces the stub and the notice. |
| Runtime | `migrations/runtime.py`: `run_from_context`, `run_environment` (project branch: import `fmf_models_module`, FK-contract + reserved-name validation, `OwnershipFilter`, `strip_drop_table_ops`), `acquire_migration_lock`, `generate_version_table_name`, `validate_version_table_name`; project scope refuses raw `alembic`. | Reused. Small additive changes only (§3.6). |
| Ownership | `database/ownership.py`: pinned nine tables, `RESERVED_FRAMEWORK_TABLES` (table → creating revision), `classify()`, `OwnershipFilter`, `strip_drop_table_ops`, FK contract (`users.id`, `roles.id`). | AD-8/AD-9 already enforced; 3.3 drives them end to end. **Not weakened.** |
| `make:migration` | `cli/commands/make_migration.py` → `MigrationService.for_project(...).create_revision(...)`. For a generated project (no `alembic.ini`) that is the bundled framework service and the call raises "never modified". For a framework checkout (`alembic.ini`) it writes into the checkout. | Scope-aware dispatch (§3); checkout and own-`alembic.ini` behaviour stays byte-for-byte. |
| `make:model` / `make:crud` | `cli/generators/components.py::ModelGenerator` renders `templates/model.py.tpl` into `<package>/models/<snake>.py` and only **prints a note** to import it in `models/__init__.py`. | Unregistered models are invisible to autogenerate today (§5). |
| `create:project` | `cli/generators/project.py::ProjectGenerator`: **staged** generation – `render_all()` returns `{path: content}` for the base files (`pyproject.toml` from `templates/project/pyproject.toml.tpl`, which writes `[tool.fastapi-modular] package = …`) plus the files of each selected module scaffold (`cli/scaffolding/catalog.py`; database module → `<package>/models/__init__.py` only), everything is rendered/syntax-checked, written into a hidden sibling directory and moved into place with one rename; failures leave nothing behind. | The skeleton joins this staged `render_all()` output for projects with the `database` module (§2.4). |
| Templates text | `templates/project/modules/database/{models_init.py.tpl,summary.md.tpl}` state that project migrations are unsupported. | Rewritten (new projects only). |
| Registry/manifest | `make:migration`, `migrate`, `migrate:status`, `migrate:history`, `rollback`, `migrate:reset` belong to the **database** module; commands load lazily. | No new commands; options only. Core-only projects never load them. |
| Health | `health.py` uses `MigrationService.for_project(root)` (framework scope). | Unchanged. |
| Tests | `test_migration_cli.py`, `test_migrations.py`, `test_packaging.py`, `test_project_requirements.py` (revision hashes), `test_project_scaffolding.py`, `test_project_generator.py`, `test_cli_generators.py`, `test_phase32_*.py`. | Stay green; assertions on removed wording are listed in §8. |

---

## 2. Project migration skeleton – one shared initializer design

### 2.1 Principle
One module owns **what a project migration skeleton is**; two thin callers decide **where it is written**:

```
cli/services/project_migration_skeleton.py          (new; pure functions, standard library only, no SQLAlchemy at import)
  skeleton_files(package) -> dict[str, str]        # {"migrations/.fastapi-modular-migrations": …, "migrations/env.py": …,
                                                   #  "migrations/script.py.mako": …, "migrations/versions/.gitkeep": "",
                                                   #  "migrations/README.md": …}
  pyproject_table(package, newline) -> str         # the [tool.fastapi-modular.migrations] table (version_table generated here, once)
  decide(root) -> InitializationPlan               # the decision table §2.2 (existing projects)
  apply(root, plan) -> InitializationResult        # staged write + restore on failure (existing projects)
  validate(root_or_files) -> None                  # re-runs the loader rules (marker, header, package, version table) on the result
```
* **`create:project`** (new project, database module enabled) merges `skeleton_files(package)` into the dictionary returned by `render_all()` and renders `pyproject_table(package, "\n")` into the generated `pyproject.toml` (a new `migrations_table` template variable, empty for core-only projects). The existing staging/rename machinery installs everything atomically; `validate()` runs on the staged tree before the rename.
* **First `make:migration`** (existing project) calls `decide()` + `apply()`.
* The same functions produce byte-identical files in both paths (test SI1). The only difference is the pyproject handling: the generator renders the table into a file it creates; `apply()` appends to an existing file.

### 2.2 Decision table for existing projects (first `make:migration`; evaluated in order)

| # | State | Action |
|---|---|---|
| 1 | Project has its own `alembic.ini` and **no** project configuration (framework checkout, user-owned Alembic setup) | **Legacy path, unchanged.** |
| 2 | `[tool.fastapi-modular.migrations]` present and `enabled=true` | `load_project_scope()`; any problem is an error naming the file; never re-initialise, never fall back. |
| 3 | Configuration present, `enabled=false` | Refuse ("set enabled = true"); no write. |
| 4 | No configuration and **no** `migrations/` path | **Initialise** (§2.3). |
| 5 | No configuration and a `migrations/` path exists (anything: empty directory, user's Alembic env, file, symlink) | **Refuse, write nothing**: not managed by fastapi-modular, never adopted or modified (A21, X7). Alternate directory deferred (DF-11). |
| 6 | Marker present but no configuration | Same as 5 (a marker never activates, Arch §4.3). |
| 7 | `pyproject.toml` missing/unparsable, or `[tool.fastapi-modular] package` missing/invalid | Refuse with the exact key to add (A24). Legacy-layout or auto-discovered projects without the `package` key need those two lines first. |
| 8 | Core-only project (database module not enabled) | The command is not registered; nothing to do (W3). |

### 2.3 What `apply()` writes (never overwriting; nothing else)
`migrations/` (marker `{"schema": 1, "package": "<package>"}`, managed shim `env.py` starting with `SHIM_HEADER`, `script.py.mako` byte-identical to the packaged template, `versions/.gitkeep`, `README.md`) and one appended table in `pyproject.toml`: `enabled = true`, `directory = "migrations"`, `version_table = generate_version_table_name(package)` (generated **once, now**, stored, never recomputed – AD-2/OD-5), `models_module = "<package>.models"`.
* **No `alembic.ini` is created** (the project `Config` is built in code by `MigrationScope.alembic_config()`; an `alembic.ini` would collide with decision row 1).
* **`pyproject.toml` preservation (OD-3):** append only; add exactly one newline if the file does not end with one; use the file's existing newline style; every other existing byte unchanged; the whole result is re-parsed with `tomllib` and checked by the loader **before** the temp file replaces the original (`os.replace`). Existing migrations table in any form is row 2/3, never an append.
* **All-or-nothing:** build `migrations/` in a hidden sibling directory, validate, then one `rename` (cannot clobber because row 5 guarantees absence). The original `pyproject.toml` bytes are held in memory; any failure **before a revision file exists** removes the new directory and restores the file ("nothing was changed"). After a revision exists the skeleton is kept.
* Messages: project-relative paths only; no URLs, credentials or absolute paths. Concurrent first runs: the atomic rename lets one win; the other reports row 5.

### 2.4 `create:project` integration
* Triggered by the resolved module list containing `database` (`ProjectGenerator.scaffold_files`/`render_all`); **core-only projects receive no `migrations/` and no migrations table** (A3, W3).
* New files only inside the staging directory; existing-target handling (`check_target`, `--force`) is unchanged; no existing user file is touched because `create:project` only ever creates a new tree.
* `pyproject.toml.tpl` gains the `{{ migrations_table }}` placeholder (empty string for core-only) – the rest of the file is byte-identical to today's output.
* README/`summary.md.tpl`/`models_init.py.tpl` text updated to describe project migrations (new projects only).
* No framework revision source is copied (A3); `migrations/` is project-owned and committed; deployment note added to the generated README.
* Requirement on `FRAMEWORK_MODULES`: the skeleton is generated from the resolved modules, not from the filesystem, so the generator test matrix (`database`, `database,auth`, `queue` implying `database`, core-only) decides it deterministically.

---

## 3. `make:migration` (project scope)

```
python manage.py make:migration create_posts [--empty]
```

### 3.1 Dispatch
`make_migration` resolves the project root and applies §2.2. Row 1 → existing code path unchanged. Rows 2/4 → project scope via `MigrationService.for_scope(root, "project")`. The command never writes into the installed package and never touches the framework chain (AD-1, AD-11, A4).

### 3.2 Autogenerate flow
1. Validate the message (existing `validate_migration_message`).
2. Resolve or initialise the scope (§2; for generated projects the skeleton already exists, so this step is a no-op).
3. Project history checks: single head (A10), revision files parse.
4. **Name/collision checks (before connecting):** refuse a slug equal to an existing revision's slug and name the existing revision (**OD-E**); refuse an existing target file; ensure the revision id is not already in the chain (retry ≤ 5). Alembic's random 12-hex id with file template `%(year)d_%(month).2d_%(day).2d_%(rev)s_%(slug)s`.
5. Connectivity check (existing, redacted); skipped for `--empty`.
6. **Stale-framework guard (Arch §5.2):** the framework version table must be at the packaged head, otherwise refuse with "run `python manage.py migrate --scope framework` first".
7. **Project-head guard:** pending project revisions ⇒ refuse (Alembic would duplicate them).
8. **Adoption guard (OD-C):** if the project chain has **no applied revision** (empty project version table) **and** project-owned tables already exist in the database ⇒ refuse with the safe procedures (generate against an empty scratch database via `DATABASE_URL`, or write the baseline by hand with `--empty`). `alembic stamp` is **not** offered (deferred).
9. `command.revision(config, autogenerate=True, version_path=<directory>/versions)` through the redacting `_run` wrapper. In `run_environment` the Phase 3.2 rules apply unchanged: models import, FK-contract + reserved-name validation, `OwnershipFilter`, `strip_drop_table_ops`, one transaction.
10. **Zero-table guard:** zero project tables ⇒ refuse unless `--empty` (guards a wrong `models_module`).
11. **Post-generation validation (AST of the new file; violation ⇒ file deleted, command fails, nothing remains):** no `drop_table` in `upgrade()`; any `drop_table` in `downgrade()` names a table created by `op.create_table` in the same `upgrade()`; no operation on a reserved framework table or either version table (U8); no import of `fastapi_modular_framework.models|services|repositories` (AD-10); `framework_requires` present and correct for FKs to `users`/`roles` (§3.4).
12. Output: revision id, project-relative file path, the "review before applying" warning (AD-9 rule 4), and the created skeleton paths when initialisation ran.

### 3.3 `--empty`
Empty `upgrade()`/`downgrade()` from the packaged template; no database, no model import; still initialises the skeleton when needed (existing projects) and still runs steps 3–4. Documented route for hand-written revisions, including table removal (AD-9, A6).

### 3.4 `framework_requires` (Arch §5.4, A7, A9, U6, U7)
`migrations/requirements.py` (new package resource) exposes `required_framework_revision(tables)` over `ownership.RESERVED_FRAMEWORK_TABLES` (reused, not duplicated). A `process_revision_directives` hook stamps `framework_requires = "<revision>"` into new revisions with FKs to `users` (0001) / `roles` (0004). `migrate` for the project scope refuses when the framework version is below the maximum `framework_requires` of the **pending** project revisions (before any DDL).

### 3.5 Downgrade rule (owner decision, kept)
Generated downgrades drop **only tables created by the same revision**; upgrades never contain `drop_table`; framework, unknown and version tables are never touched (A6, A17, O6, O7). Implemented by `OwnershipFilter` + `strip_drop_table_ops` (Phase 3.2) plus the §3.2 step 11 safety net.

### 3.6 Small additive changes to Phase 3.2 code (existing paths unchanged)
* `migrations/runtime.py::_load_project_models`: discover submodules of the models package (§5), return structured problems instead of the `"mapped by a project class"` substring match, typed zero-table guard error.
* `database/ownership.py`: `import_project_models()` wrapper turning SQLAlchemy `InvalidRequestError` into `OwnershipError` naming module and table; `project_tables()` helper.
* `cli/services/migrations.py`: project `create_revision()`; `migrate` orchestration (§6).
Covered by the unmodified Phase 3.2 suites.

---

## 4. Framework collision pre-flight (AD-3; Arch §3.4; tests F3, P20, X9, U1, U8)

### 4.1 Contract
A **read-only** check that runs **before any DDL and before any version-table write** of either scope. A refusal changes nothing (both version tables and every table unchanged) and exits non-zero with an actionable, redacted message. It never alters ownership classification, `OwnershipFilter`, the FK contract or `strip_drop_table_ops`.

### 4.2 New module `cli/services/migration_preflight.py`
* `created_tables(script)`: static AST scan of a revision file's `upgrade()` for string-literal first arguments of `op.create_table(...)` and the new name of `op.rename_table(old, new)`. No revision code is executed; comments/strings elsewhere are ignored (U8). Non-literal names cannot be resolved statically: framework revisions are covered by the registry cross-check test (U7); for project revisions an unresolved name yields a warning, never a silent pass (documented limitation).
* `pending_revisions(script_dir, current_heads)`: revisions between the database position and head, via Alembic's `ScriptDirectory.iterate_revisions` (works for the test-only `0008` fixture supplied through an extra version directory, F1/F3/P20).
* `existing_tables(connection)`: names from the SQLAlchemy inspector in the default schema (the same schema for both version tables, Arch §4.1), a read-only catalog query.
* `check_framework_upgrade()`, `check_project_upgrade()`, `check_cross_scope()` return a list of `Collision(scope, revision, table, kind)`; `MigrationService.preflight(scope)` raises `MigrationError` when non-empty.

### 4.3 Checks
| Id | Scope | Rule | Refusal text names |
|---|---|---|---|
| CF-1 | framework upgrade (`migrate`, `--scope framework|all`) | For each **pending framework revision**, every table it creates must **not already exist** in the database. Covers (a) framework tables that exist without matching history (database built outside migrations; today this fails late with "relation already exists"), and (b) a **non-framework table whose name a pending framework revision will create** (P20/X9, F3 – e.g. a project table named like the future `0008` table). | table, creating revision, whether it is a known framework table or foreign |
| CF-2 | project upgrade | A pending project revision must not create/rename-to a **reserved framework table** (`RESERVED_FRAMEWORK_TABLES`) or either **version table** – independent of database content (U8, Arch §3.4 step 3). | table, revision file |
| CF-3 | cross-scope (**only** `migrate --scope all`; Q-1 approved, not extended to independent scope runs) | Tables created by pending **project** revisions must not intersect tables created by pending **framework** revisions (framework runs first, so without this the project step would fail after the framework step changed the database). | table, both revisions |
| CF-4 | `make:migration` | A new revision (and the models behind it) must not use a reserved name, nor a name created by any revision of the **installed** framework chain (registry ∪ AST of the chain, including a fixture `0008`). Models: existing 3.2 reserved-name error; revision: §3.2 step 11 (U4, U8, O4). | table, source |

### 4.4 Wiring and ordering
* `migrate` flow becomes: connectivity → read both version tables → refuse unknown/branched histories and configured-but-missing project scope → **pre-flight (CF-1…CF-3, requirement check §3.4)** → framework upgrade → project upgrade → re-read and print. `--scope framework|project` runs only the relevant checks.
* The check is connection-level read-only and runs outside the migration transaction and lock. A table created by a concurrent process between pre-flight and DDL still fails inside the transactional migration (PostgreSQL rolls the scope back; risk R-10). No weakening of the transaction lock or timeouts.
* Applies to every project, including framework checkouts and projects with their own `alembic.ini` (Arch §11: additive protections apply to everyone). It changes only **when** an already-failing situation is reported.
* SQLite: same check (read-only); DDL non-transactionality remains NR-2.

### 4.5 Not changed
Rollback, `migrate:reset` (including the OD-7 irreversible pre-flight, Phase 3.4), `migrate:check` (`--models`, CF reports, Phase 3.5) and `health`.

---

## 5. `make:model` integration (OD-B preserved)

1. **Discovery:** the project environment imports `models_module` and then every submodule of that package (`pkgutil.iter_modules` over the package path, recursive through subpackages, sorted, names starting with `_` skipped, only inside the project package directory); import errors are reported by module name only. A model file created by `make:model` is therefore visible to autogenerate without a manual import (M1, U2, U14).
2. **`make:model` still writes only `<package>/models/<snake>.py`** (naming, `--force`, template conventions, `Base` import unchanged – M7). The note now says registration for migrations is automatic and the optional import is for runtime use.
3. **OD-B (preserved):** `make:model` appends `from <package>.models.<snake> import <Class>  # noqa: F401` to `<package>/models/__init__.py` **only when that file contains the scaffold marker comment** written by the project template; idempotent (never duplicates); a user-edited file without the marker is never modified (note only); a missing `models/__init__.py` is never created by this step.
4. **Duplicate registration:** the same module imported under two names, two classes with one `__tablename__`, or a project table named like a framework table gives an actionable error naming module/table (and the creating framework revision for reserved names) – M9–M11.
5. **Import order:** unchanged guarantee (ownership by mapped-class module, Phase 3.2); subprocess permutation tests (M8, U14).
6. **Framework model imports stay lazy:** nothing imports `fastapi_modular_framework.models` or the module model packages at CLI start-up; only `run_environment`/`import_framework_models()` do (M12).
7. `make:crud` note updated; no migration side effects.

---

## 6. Migration lifecycle

| Situation | Behaviour in 3.3 |
|---|---|
| **New project (database module)** | `create:project` already wrote the skeleton and configuration (§2.4); the first `make:migration` finds row 2 and just creates a revision. Nothing is applied automatically. |
| **Existing project without skeleton** | First `make:migration` initialises safely (§2.2–2.3), then creates the revision. |
| **First / subsequent migration** | §3.2 steps 3–12; head guards prevent duplicates. |
| **Project upgrade** | `migrate --scope project`: pre-flight (CF-2, requirement check) → one transaction → project version table only. |
| **Framework upgrade** | `migrate --scope framework`: pre-flight CF-1 → today's behaviour; project untouched. |
| **`migrate` (default `all`)** | Pre-flight CF-1/CF-2/CF-3 first, then framework, then project. No project scope ⇒ identical to today apart from CF-1 reporting earlier. Framework success + project failure leaves the framework upgraded (Arch §7.1). The 3.2 "not run by this command yet" notice is removed. |
| **Status / history** | `migrate:status`/`migrate:history` accept `--scope all|framework|project` (default `all`), one section per scope, read-only, each with its own version table. |
| **Empty migration** | §3.3. |
| **Failed autogenerate** | No revision file left; skeleton created by this run (existing-project path) rolled back; redacted message; exit 1. For `create:project` the project already exists, nothing to roll back. |
| **Missing dependencies** | Existing safe driver/Alembic messages; project model import failure by module name only; core-only projects never load any of this. |
| **Existing database with tables but no project history** | §3.2 step 8 (OD-C). |
| **Locking** | Autogenerate runs inside the migration transaction and waits at most `MIGRATION_LOCK_TIMEOUT` for a running migration (R-6). |

**Out of scope (Phase 3.4 and later; unchanged here):** rollback scope semantics and production confirmations, `migrate:reset` semantics and its irreversible-revision pre-flight, `migrate:check`, `health` changes, `docs/versioning.md` policy, PostgreSQL/PgBouncer gates (3.6).

---

## 7. Implementation order (each step ends green; the failing test is written first)

1. Tests for steps 2–8 (failing first); fixtures: real `create:project` output, hand-built edge projects, a test-only framework `0008` version directory.
2. `ownership`/`runtime` structured errors, models discovery, zero-table guard, duplicate-registration wrapper (§3.6).
3. `project_migration_skeleton.py` (render/validate/decide/apply) + `pyproject_table`; unit tests SI1–SI8, I*, P*, F*.
4. `create:project` integration (`render_all`, `pyproject.toml.tpl` placeholder, README/summary/models_init text); generator matrix tests CP1–CP10.
5. Project `create_revision()`, requirements map/hook, post-generation AST validation, OD-C/OD-E guards, `make_migration` dispatch.
6. `migration_preflight.py` (CF-1…CF-4) and `migrate` orchestration; `--scope` on `migrate`, `migrate:status`, `migrate:history`; remove the 3.2 notice.
7. `make:model` note + marker-guarded append (OD-B); `make:crud` note.
8. Docs: `docs/migration-packaging.md` (project migrations, collision pre-flight, adoption procedure), README Database section.
9. Verification gates: targeted tests, existing migration/CLI/project tests, full suite, `compileall`, `build`, `twine check`, `tools/verify_packaging.py` (existing scenarios + the new project-migration scenario), hash comparison 0001–0007, ZIP rules; report baseline vs post-implementation separately; state that PostgreSQL/PgBouncer were not exercised.

## 8. Affected files

**New:** `cli/services/project_migration_skeleton.py`, `cli/services/migration_preflight.py`, `migrations/requirements.py`, `cli/templates/project_migrations/{env.py.tpl,marker.json.tpl,README.md.tpl,pyproject_table.tpl}`, `tests/test_phase33_*.py` + helpers, `STEP_9_PHASE_3_3_REPORT.md` (at delivery).
**Modified:** `cli/generators/project.py`, `cli/templates/project/pyproject.toml.tpl` (placeholder), `cli/templates/project/modules/database/{models_init.py.tpl,summary.md.tpl}`, `cli/templates/project/README.md.tpl` (deployment note), `cli/commands/{make_migration,migrate,migration_status,migration_history}.py`, `cli/services/migrations.py`, `migrations/runtime.py`, `database/ownership.py`, `cli/generators/components.py` (`ModelGenerator` note + marker-guarded append), `cli/generators/crud.py` (note), `docs/migration-packaging.md`, `README.md`, `tools/verify_packaging.py`.
**Existing tests whose assertions pin removed wording or the previous `create:project` output** (updated only where the wording/output intentionally changes; reported individually): `tests/test_project_scaffolding.py`, `tests/test_project_generator.py`, `tests/test_project_layout.py` (if it lists generated files), `tests/test_phase32_scopes.py::test_commands_notice_a_configured_project_scope` (the notice is removed). Any other change is reported.
**Must not change:** the seven revision files (SHA-256 pinned), the checkout `alembic.ini`, the framework's own packaging configuration (`pyproject.toml`, requirements files), Phase 3.2 behaviour of `MigrationScope`, `load_project_scope`, `run_environment` for existing inputs, and `rollback`/`migrate:reset`/`health`/`database_check`.

## 9. Mapping to approved Phase 3.1 decisions and tests

| Phase 3.1 item | How Phase 3.3 applies it | Phase 3.3 tests (see test plan) |
|---|---|---|
| AD-1 two scopes, two version tables | project revisions only in project chain; `create:project`/`make:migration` never touch framework chain | L1, L3, C1; A8 |
| AD-2 / OD-5 stable version table, generated once, stored | `pyproject_table()` generates once at create/first-make; loader reads stored value | I5, I6, SI4; U16, A23 |
| AD-3 reserved names, collision checks before migrations | §4 (CF-1…CF-4) | CF1–CF16; F3, P20, X9, U1, U8 |
| AD-4 `--scope all|framework|project` | `migrate`, `migrate:status`, `migrate:history` only (rollback/reset/check belong to later phases) | L1–L6, U13 |
| AD-5 rollback protections, OD-4/OD-7 | **not in 3.3** (unchanged; regression only) | L13, C9 |
| AD-6 / OD-3 marker + configuration, skeleton at first `make:migration`, byte-preserving append | §2 (existing projects) | I*, P*, F*, A21, A22, A24, X6, X7, W8 |
| Arch §5.1 generated structure (database module only; core-only none) | §2.4 | CP1–CP10; A3, W3, W4 |
| AD-7 transaction lock, OD-8 key | reused from 3.2; pre-flight stays outside the transaction | E5, CF12; U11, V2 (Phase 3.2 suites) |
| AD-8 shared `Base`, classification by class module | reused; discovery + duplicate wrapper | M8–M12, O*; U1, U2, U14, U15 |
| AD-9 autogenerate rules, never `drop_table` | §3.5 | O1–O13, G*; A5, A6, A17, O6, O7 |
| AD-10 / OD-6 FK-safe contract, additive policy, no framework model imports | FK errors before writing; AST net; `framework_requires` | O1–O4, O9; U6, U7, U20, U21, A7, A9, O8 |
| AD-11 revisions 0001–0007 untouched | no change; hash test | C1; A2 |
| AD-12 test-plan requirements | SQLite-only claims, PostgreSQL/PgBouncer remain 3.6 gates | all; stated in report |
| OD-1 `env.py` backward-compatible edit | unchanged from 3.2 | C2; V1 |
| OD-B/OD-C/OD-E (3.3 decisions) | §5.3, §3.2 step 8, §3.2 step 4 | M2, M3, L8, G3, G4 |
| OD-7 irreversible pre-flight, OD-4 production confirmation | **deferred to 3.4** | – |
| Phase 3.1 §13 phase table | 3.3 now covers shim/skeleton, project `make:migration`, autogenerate rules, requirement map, **collision pre-flight** and (owner revision) the `create:project` part of the generator; 3.4 keeps rollback/`migrate:reset` semantics and protections; 3.5 `migrate:check`/`health`/docs; 3.6 full matrix and real PostgreSQL/PgBouncer gates | – |

## 10. Compatibility and what stays unchanged
Revisions 0001–0007 (ids, parents, hashes); `alembic_version`; Phase 3.2 `MigrationScope`/`load_project_scope`/`runtime`/`ownership` behaviour for all existing inputs; every CLI command not listed in §8; existing generated projects (no change unless the user runs `make:migration`; the pre-flight only reports an already-failing upgrade earlier); package installation and extras; optional module activation (core-only: no migration files, no migration commands, no imports); framework model ownership (nine pinned tables, reserved registry, FK contract); `check --deploy` (no database).

## 11. Risks

| # | Risk | Mitigation |
|---|---|---|
| R-1 | `pyproject.toml` corruption by the append | append-only, whole-file `tomllib` re-parse + loader check before `os.replace`; newline/CRLF/no-final-newline tests; bytes restored on failure |
| R-2 | Adopting/overwriting a user's `migrations/` | decision rows 5/6; staged creation, atomic rename |
| R-3 | Autogenerate emits a destructive op | filter + hook + AST net + end-to-end tests |
| R-4 | Import side effects while walking the models package | restricted to the project's own models package; errors by module name |
| R-5 | First revision on a database that already has project tables | OD-C refusal with procedures |
| R-6 | Autogenerate waits on the migration lock | bounded by `MIGRATION_LOCK_TIMEOUT` |
| R-7 | Revision id / name collisions | slug refusal, id retry, atomic no-clobber write |
| R-8 | Behaviour change for existing projects | opt-in only; `--scope` default `all` identical when no project scope; regression tests |
| R-9 | PostgreSQL-specific behaviour untested | SQLite only; no PostgreSQL/PgBouncer claims; gates stay in 3.6 |
| R-10 | Pre-flight race (table created between check and DDL) | transactional DDL on PostgreSQL still rolls back; documented; SQLite is NR-2 |
| R-11 | Static AST cannot resolve dynamic table names | framework revisions covered by U7 registry cross-check; project dynamic names warn; documented limitation |
| R-12 | Pre-flight changes the error text of an already failing upgrade (existing tests may assert the old text) | grep existing tests first; update only intentional wording; report each change |
| R-13 | `create:project` output change breaks pinned generator tests | the diff is limited to the database-module paths and `pyproject.toml`; listed in §8; core-only output byte-identical (test CP8) |
| R-14 | Skeleton drift between the generator path and the existing-project path | single shared definition; parity test SI1 |

## 12. Acceptance criteria
1. `create:project <Name> --modules database` (and `database,auth`, and any selection that includes `database`) generates `migrations/{.fastapi-modular-migrations,env.py,script.py.mako,versions/.gitkeep,README.md}` and the `[tool.fastapi-modular.migrations]` table; `load_project_scope` accepts the result immediately. **Core-only projects contain no migration files and no migrations table**; the rest of the generated tree is byte-identical to today's output.
2. For an existing project without a skeleton, the first `make:migration` produces **byte-identical skeleton files** to those of `create:project` (same shared definition), appends only the migrations table, preserves every other existing byte, and is atomic (failure restores the original state).
3. A foreign or half-initialised `migrations/` path, a marker without configuration, conflicting configuration, or a missing/unparsable `pyproject.toml` is never modified; the command exits non-zero and nothing changes.
4. **Collision pre-flight:** a table that a pending framework revision will create (framework-owned or foreign, including a test-only `0008`), a reserved/version name in a pending project revision, and cross-scope duplicates are all refused **before any DDL or version-table write**, with nothing changed and a redacted actionable message; no ownership protection is weakened (Phase 3.2 ownership tests pass unmodified).
5. Autogenerate output never contains an `upgrade` `drop_table`, never touches framework, unknown or version tables, and each downgrade drops only tables created by the same revision.
6. `make:model` output is discovered without manual imports; the import is appended only when the scaffold marker is present (OD-B); import order does not change classification; duplicate registration yields an actionable error; framework model packages remain lazily imported.
7. Duplicate slugs are refused (OD-E); the first autogenerate on a database that already has project tables but no project history is refused (OD-C); `--empty` works offline; a failed autogenerate leaves no revision and no new skeleton.
8. `migrate`, `migrate:status`, `migrate:history` support `--scope all|framework|project`; with no project scope their behaviour equals today's (apart from CF-1 reporting earlier). Rollback, `migrate:reset`, `migrate:check`, `health` unchanged.
9. Migrations 0001–0007 byte-identical; existing tests pass (only the wording changes listed in §8); `compileall`, targeted + full suite, `build`, `twine check`, `tools/verify_packaging.py` (all scenarios incl. the new one: wheel in a clean virtual environment → `create:project` with database module → `make:model` → `make:migration` → `migrate` on SQLite) pass.
10. No PostgreSQL, PgBouncer or Docker used; none claimed. Phase 3.4 work not started.

## 13. Decisions

| Id | Status |
|---|---|
| OD-A (skeleton location) | **Superseded by owner review:** `create:project` writes the skeleton for database-enabled projects; first `make:migration` initialises existing projects; one shared definition (§2). |
| OD-B | **Preserved** (§5.3). |
| OD-C | **Preserved** (§3.2 step 8); `alembic stamp` deferred. |
| OD-D | **Superseded by owner review:** collision pre-flight is in Phase 3.3 (§4). |
| OD-E | **Preserved** (§3.2 step 4). |
| DF-11 | Alternate migrations directory name when `migrations/` is foreign: deferred. |
| Q-1 | **APPROVED by the owner.** CF-3 (duplicate table names between pending framework and pending project revisions) is kept for `migrate --scope all` only. It is **not** extended to independent `--scope framework` / `--scope project` executions, which run only their own checks (CF-1 respectively CF-2 plus the requirement check). |
