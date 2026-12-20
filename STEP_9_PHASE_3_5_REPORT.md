# STEP 9 – Phase 3.5: Migration Validation & Safety Checks — Report

Status: **implemented, awaiting owner review.** Not marked approved or completed. Phase 3.6 not started.
PostgreSQL, PgBouncer and Docker were **not** used; nothing in this phase was tested against them (reserved for Phase 3.6).

## 1. Delivered
* `migrate:check [--scope all|framework|project] [--models] [--offline] [--json]` — registered (CLI registry and the `database` module manifest).
* `cli/services/revision_graph.py` — stdlib-only AST revision graph (no import/execution of revision files, no Alembic script-directory loader). All-errors with `MC-CHN-*` codes.
* `cli/services/migration_validation.py` — staged validation service: configuration (`MC-CFG`), chains (`MC-CHN`), cross-scope/ownership (`MC-X`), models under `--models` (`MC-MOD`), read-only database stage (`MC-DB`), `Finding`/`Report`, JSON via `Report.to_dict`, `additive_policy_problems`, `lock_key_finding`.
* `cli/services/migration_preflight.py` — **additions only** (`operated_tables`, `raw_sql_mentions`, `forbidden_import_problems`, `dropped_tables_in_upgrade`); existing functions, messages and `run_preflight` untouched.
* `cli/utils/migration_report.py` — human renderer `print_check`; `cli/commands/migrate_check.py`; `cli/services/health.py` — Migration Status now covers framework **and** project scopes (minimal; framework-only projects unchanged).
* Docs: README (seven revisions, `0003` irreversible, command table, read-only list), `docs/versioning.md` (additive policy), `docs/migration-packaging.md` (`migrate:check`, finding catalogue, FK-safe contract). `tools/verify_packaging.py`: six `migrate:check`/health steps in the installed-wheel flow.
* Approved decisions Q-1…Q-10 implemented as written (Q-10: with `--scope all` an unmet `framework_requires` is a warning only when the same run applies it; `--scope project` or unsatisfiable ⇒ error).

## 2. Verification (exact, from `docs/phase-3-5/final/`)
| Check | Result |
|---|---|
| Failing-first run (`tests_failing_first.log`) | collection errors only (modules did not exist yet) |
| Phase 3.5 tests (`phase35_tests.log`) | **104 passed**, 0 failed, 0 skipped |
| Phase 3.2/3.3/3.4 + `tests/postgres` skeleton (`phase32_33_34_regression.log`) | **343 passed, 11 skipped** (the 11 are the unconditional PG skeleton) |
| **Full suite** (`full_suite.log`) | **2681 passed, 0 failed, 26 skipped** (211.5 s); baseline before: 2577 passed / 26 skipped |
| `compileall` | rc 0 |
| `python -m build` / `twine check` | OK / wheel and sdist PASSED; wheel contains the 3 new modules |
| `tools/verify_packaging.py` | core, database-auth, project-migrations, cache, scheduler, storage all **PASS** (278 ok lines, 0 FAIL) |
| Migrations 0001–0007 SHA-256 vs Phase 3.4 baseline (`revision_hashes_check.log`) | all 7 **OK** |
| ZIP | see §5 |

## 3. Existing tests changed (reasons)
* `tests/test_phase34_cli.py`: `test_cl10_…not_registered_in_this_phase` → `test_cl10_migrate_check_is_registered_since_phase_3_5` (Phase 3.4 asserted the command was absent).
* `tests/test_module_activation.py` (lines 429, 486) and `tests/test_project_generator.py` (line 397): command count pinned at 45 → 46 (one new command). No test was removed or skipped.

## 4. Behaviour notes and known limitations
* **Placement:** `migrate:check` lives in the `database` module (like the other migration commands), so it exists only where the database module is enabled. The validation service itself is stdlib-only for static stages and `--offline` (verified in a subprocess: `alembic`/`sqlalchemy` are not imported), but a core-only install without the database module has no such command; the planned core-only packaging scenario (K1) was therefore **not** added.
* Static analysis cannot prove dynamic table names or raw SQL: reported as warnings (`MC-X-7/8`), never as a pass guarantee.
* `--models` imports the project's models in the CLI process (runs project code); opt-in only. Its `compare_metadata` dry run was tested on SQLite only.
* `MC-DB-8` (database name and lock key) is exercised through a stub on SQLite/unit level only; real PostgreSQL equality with the migration lock key is a Phase 3.6 item. PostgreSQL false-positive pending operations from type reflection also untested.
* CF-3 (both chains creating the same table) is reported statically as `MC-X-3` over all revisions rather than only pending ones.
* `MC-DB-4` covers CF-1/CF-5 against existing tables; CF-2 is `MC-X-3`. `run_preflight` (raising API) is unchanged; the validator does not call it.
* Not done (not requested): `--strict`, `deploy_check` two-scope view (still framework-only, known blind spot).
* P10, C6f and other PostgreSQL/PgBouncer scenarios: **not tested**.

## 5. Archive
`fastapi-learning.zip` rebuilt with the standard excludes (no `venv`, caches, `dist`, `build`, nested zips, `.github/modernize`); see the verification line below.

ZIP verification: 653 entries (570 files, 83 directories), `zipfile.testzip()` → None, `unzip -tq` clean, one project tree, no `venv`/`dist`/`build`/caches/nested ZIPs.
(The report is written before the final archive; it is included in it.)
