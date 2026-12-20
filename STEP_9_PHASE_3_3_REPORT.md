# STEP 9 – Phase 3.3: Project Migration Generator (report)

Scope: implemented the approved Phase 3.3 plans (revision 2). **Phase 3.4 was not started.** Nothing was published.
**No PostgreSQL, PgBouncer or Docker was run; no PostgreSQL/PgBouncer test passed or is claimed.** Everything was verified on fresh SQLite
databases (the developer's PostgreSQL at 127.0.0.1:5432 was never contacted; the redaction test uses port 1, where nothing listens).

## Implementation summary
- **Shared skeleton** (`cli/services/project_migration_skeleton.py`, stdlib-only at import): `skeleton_files`, `pyproject_table`, `decide`, `apply`, `validate`.
  Appends only the config table to `pyproject.toml` (bytes and newline style preserved), never adopts an existing `migrations/`, validates with the
  project-scope loader, staged writes with exact restoration on failure.
- **`create:project`**: database-enabled projects get the skeleton + config table (validated before the atomic rename); core-only projects get nothing.
  Output of the pre-existing generator paths is byte-identical (golden digests in `tests/data/phase33_generator_golden.json`).
- **First `make:migration` in an existing project**: decision table implemented (own `alembic.ini` → legacy behaviour; foreign `migrations/` → refused;
  configured-but-invalid → clear error; older generated project → initialised safely; never a silent fall back to framework migrations).
- **Project revisions**: autogenerate and `--empty`; 12-hex project ids and `YYYY_MM_DD_<id>_<slug>.py` names; independent chain; duplicate slug and
  id-collision refusal; `framework_requires` stamped for FKs to `users.id`/`roles.id` and enforced by `migrate`; OD-C scratch-database refusal; zero-table guard;
  post-generation AST check (no upgrade `drop_table`, downgrade drops only tables the same revision creates, no reserved names, no framework model/service imports).
  Alembic's absolute-path output is suppressed. Nothing is written into site-packages.
- **Collision pre-flight** (`cli/services/migration_preflight.py`): read-only (SELECT/PRAGMA), before any DDL: CF-1 (pending framework revision vs existing table),
  CF-2 (pending project revision creating a reserved/version table), CF-3 (cross-scope duplicates, `--scope all` only), plus the framework-requirement check.
- **Model registration**: discovery through the configured models module (sorted submodules); framework model packages stay lazy; `make:model` appends its import
  only when the scaffold marker is present (OD-B); `make:crud` has no migration side effects.
- **Lifecycle**: `migrate`, `migrate:status`, `migrate:history` accept `--scope framework|project|all` (default `all`; framework before project; independent version
  tables; status/history read-only; unchanged output when no project config exists). A project failure after framework success says the framework stays upgraded.

## Files
Created: `cli/services/project_migration_skeleton.py`, `cli/services/migration_preflight.py`, `migrations/names.py`, `migrations/requirements.py`,
`tests/phase33_helpers.py`, `tests/test_phase33_{skeleton,generation,preflight}.py`, `tests/data/phase33_generator_golden.json`, `docs/phase-3-3/*`.
Modified: `cli/services/migrations.py`, `cli/services/migration_scopes.py`, `migrations/runtime.py`, `migrations/script.py.mako`, `database/ownership.py`,
`cli/generators/{project,components,crud}.py`, `cli/commands/{make_migration,migrate,migration_status,migration_history}.py`, templates
(`pyproject.toml.tpl`, database `models_init.py.tpl`, `summary.md.tpl`), `tools/verify_packaging.py` (new `project-migrations` scenario + skeleton checks),
`docs/migration-packaging.md`, `README.md`. Migrations 0001–0007 untouched.

## Deviations from the plan (disclosed)
- Skeleton file contents are constants in the skeleton module, not `cli/templates/project_migrations/*.tpl`.
- `script.py.mako` gained an optional `framework_requires` block (backward compatible) to stamp the requirement.
- (Resolved in the follow-up below: revision files are now created with an exclusive no-clobber publish.)
- `project_scope_notice` (Phase 3.2 interim notice) was removed.

## Test results
| | passed | failed | skipped |
|---|---|---|---|
| Baseline before any change | 2357 | 0 | 15 |
| After implementation (full suite, `docs/phase-3-3/post_full_suite.log`) | **2450** | **0** | **15** |

The first post-implementation run (`-x`) stopped at one failure (below, fixed); the final run is the second, complete run. New Phase 3.3 tests: skeleton, generation and
preflight files (all passing). Failing-first evidence: `docs/phase-3-3/tests_failing_first.log`.

## Changed existing tests (with reasons)
1. `tests/test_project_scaffolding.py`: `test_database_scaffold_documents_the_migration_gap` replaced by `test_database_scaffold_documents_project_migrations` – the old test pinned "migration gap" wording and no `versions` directory, which this phase intentionally changes.
2. `tests/test_phase32_scopes.py`: removed `test_commands_notice_a_configured_project_scope` – the interim "not run by this command" notice no longer exists (commands now run the project scope; covered by the L-tests).
3. `tests/test_phase32_scopes.py`: removed `test_project_scope_create_revision_is_not_available_yet` – project revision creation is now implemented (covered by generation tests).
4. `tests/test_project_layout.py` was NOT edited; the `make:crud` note wording was adjusted in source so it still names `models/__init__.py`.

## Build / packaging
- `compileall -q src tests tools`: exit 0. `python -m build`: OK. `twine check dist/*`: PASSED (wheel + sdist).
- Wheel contains `project_migration_skeleton.py`, `migration_preflight.py`, `migrations/names.py`, `requirements.py`, `script.py.mako`.
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage all PASS (265 checks ok, 0 FAIL): core-only projects have no `migrations/`;
  database projects have the skeleton; clean venv + installed wheel → `create:project` → `migrate --scope framework` → `make:model Post` → `make:migration create_posts` → `migrate` → `migrate:status` → `migrate:history`
  on fresh SQLite; a pre-3.3-style project initialises on its first `make:migration`; site-packages tree hash unchanged. (Log: `docs/phase-3-3/verify_packaging.log`.)

## Hash comparison
SHA-256 of migrations 0001–0007 before vs after: **identical** (`revision_hashes_before.txt` / `revision_hashes_after.txt`, `diff` empty).

## Known limitations
- Pre-flight reads tables statically from `op.create_table` / `op.rename_table` literals; dynamic names produce a warning, not a refusal.
- No `alembic stamp` adoption path (OD-C); existing project tables require a scratch database or an `--empty` baseline.
- Locking and advisory-lock behaviour verified only on SQLite/stubs; PostgreSQL/PgBouncer **not tested**.

## Confirmations
PostgreSQL/PgBouncer were NOT tested. Phase 3.4 was NOT started. Out-of-scope commands (`rollback`, `migrate:reset`, `migrate:check`, health checks) unchanged.

## Follow-up: atomic no-clobber revision creation (G7)
Alembic's writer opens the target with "w". During project revision generation, `ScriptDirectory._generate_template` is now replaced (scoped to the call, via
`_exclusive_revision_writer`) so the template is rendered to a hidden temporary file next to the target (no `.py` suffix) and published with
`_publish_exclusive`: `os.link` (atomic, fails with `FileExistsError` if the target appeared); where hard links are unavailable, an atomic no-replace rename
(`_rename_noreplace`: Linux `renameat2(RENAME_NOREPLACE)`, macOS `renamex_np(RENAME_EXCL)`, Windows `os.rename`). If neither exists the revision is **refused** with a clear
`MigrationError` and nothing is written: the former `O_EXCL` create-then-write fallback was removed because it prevents overwriting but can expose a partially written file.
An existing target is never replaced (error: "already exists ... nothing was overwritten"); the temporary file is removed on every outcome; revision metadata, file names,
the independent chain, autogenerate, the id-collision retry and secret redaction are unchanged. New tests (`tests/test_phase33_generation.py`): G7 race with `--empty` (existing
bytes identical, no partial/temporary file), G7 race in autogenerate mode, link-less fallback publishes the complete file via the atomic rename (deterministic double), fallback destination collision (direct and during generation) never overwrites and cleans up, no atomic strategy available -> refusal with nothing written, failure inside the fallback leaves no temporary file and redacts secrets, real platform rename never replaces (skips where unsupported), template/publish failure leaves no temporary file and
redacts secrets; normal generation, `--empty`, autogenerate and duplicate-id tests (G3, G6, O1…) still pass.

## Final regression (all commands finished; logs in `docs/phase-3-3/final/`, exit codes in `summary.txt`)
| Command | Result |
|---|---|
| `tests/test_phase33_*.py` | 105 passed, 0 failed |
| G7 tests (`tests/test_phase33_generation.py -k g7`) | 10 passed, 0 failed |
| full suite | **2460 passed, 15 skipped, 0 failed** (236.23 s) |
| `compileall -q src tests tools` | exit 0 |
| `python -m build` | exit 0 (wheel + sdist) |
| `twine check dist/*` | PASSED (wheel, sdist) |
| `tools/verify_packaging.py` | exit 0; core, database-auth, project-migrations, cache, scheduler, storage all PASS |
| migrations 0001–0007 SHA-256 vs baseline | identical (empty diff, 7 files) |

PostgreSQL/PgBouncer were NOT tested; Phase 3.4 was NOT started.

## Deliverable ZIP
`fastapi-learning.zip`: **599 entries (522 files, 77 directories)**; `zipfile.testzip()` = None. Built from the current tree with every file under a top-level `fastapi-learning/` folder. Verified programmatically: no venv/.venv, `__pycache__`, `.pytest_cache`, `.git`, `.env`, `*.pyc`, nested ZIPs, dist/build/egg-info, `.github/` or `.github/modernize/`; all source, tests, plans, reports and logs present.

