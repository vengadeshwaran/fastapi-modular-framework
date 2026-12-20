# STEP 9 – Phase 3.4: Migration Execution & Rollback Management (implementation report)

Implemented per the approved plans (`STEP_9_PHASE_3_4_IMPLEMENTATION_PLAN.md`, `…_TEST_PLAN.md`, `…_ARCHITECTURE_REVIEW.md`) and the owner's decisions D-1…D-7, L-1, L-3.
**This report does not mark Phase 3.4 approved or completed; that is the owner's call.** Phase 3.5 and 3.6 were not started; `migrate:check` was not implemented.
**PostgreSQL and PgBouncer were NOT tested** (no PostgreSQL, PgBouncer or Docker was run; the developer's PostgreSQL was never contacted). Everything was verified on fresh SQLite databases and statement-recording stubs.

## 1. Implementation summary
- **Scope handling (shared):** `cli/services/migration_plan.py` (`parse_scope`, `default_scope`, `require_project_scope`, pure `confirm_rollback` policy) + one `scope_option` in `cli/commands/runner.py`, used by `migrate`, `rollback`, `migrate:reset`, `migrate:status`, `migrate:history`. Invalid option/combination ⇒ `MigrationUsageError` ⇒ **exit 2** (D-6).
- **`rollback [--scope framework|project] [--steps N | --to REV] [--confirm-revision ID] [--yes]`:** default scope = project when configured (AD-5; previously the framework chain was rolled back — the key defect fixed); `--scope all` refused; absolute target resolved (`MigrationService.rollback_plan`), scope/current/target/undone revisions/data-loss warning printed before any prompt; `--to` (D-2).
- **Production:** framework rollback blocked **completely**, evaluated before any database access, no flag overrides it, for every layout including projects with their own `alembic.ini` (L-3). Project rollback in production needs the target typed or `--yes --confirm-revision <target>`; `--yes` alone fails; a given `--confirm-revision` must always match.
- **Before any DDL:** irreversible ranges refused (`IRREVERSIBLE_FRAMEWORK_REVISIONS` + static detection of an unconditional `raise NotImplementedError` in `downgrade()`), and framework rollback/reset refused when an applied project revision's `framework_requires` would be undone (fails closed if a project revision file is missing).
- **Expected-current guard (D-4):** `runtime.verify_expected_current`, evaluated inside the transaction **after** `acquire_migration_lock` and before `run_migrations()`; only active when the CLI sets `fmf_expected_current` (raw Alembic/upgrade behaviour unchanged). No session-level advisory locks anywhere (guard test).
- **`migrate:reset [--scope project|framework|all]`:** default project when configured; project → framework order; blocked in production for every scope; OD-7 pre-flight refuses up front; typed word `reset` unchanged (D-7).
- **Pre-flight additions:** CF-5 existing-table collision for pending project revisions (D-3); CF-6 project `down_revision`/`depends_on` naming a framework id (static, runs before the script graph is loaded; `framework_requires` stays a non-edge annotation, L-1); CF-7 hand-written foreign keys to framework tables limited to `users.id`/`roles.id` (missing `ondelete` ⇒ warning). All read-only.
- **Partial-failure report:** per-scope applied / FAILED / up to date, current revisions re-read, "Not run", recovery command, honest SQLite non-transactional note; redacted. Single-scope runs keep their previous messages.
- **JSON (D-5):** `migrate:status --json`, `migrate:history --json` only (`cli/utils/migration_report.py`); mutating commands reject `--json` (exit 2).
- **Locking:** no new mechanism; downgrade/rollback/reset go through the same shared `acquire_migration_lock` path (tests LK1–LK6).

## 2. Files
Created: `cli/services/migration_plan.py`, `cli/utils/migration_report.py`, `tests/phase34_helpers.py`, `tests/test_phase34_{rollback,execution,preflight,cli}.py`, `tests/postgres/{__init__,test_phase34_postgres_skeleton}.py` (11 scenarios, skipped unconditionally, no connection, specified for Phase 3.6), `docs/phase-3-4/*`, this report.
Modified: `cli/commands/{rollback,migrate_reset,migrate,migration_status,migration_history,runner}.py`, `cli/services/{migrations,migration_preflight}.py`, `cli/utils/errors.py` (`MigrationUsageError`), `migrations/{runtime,names}.py`, `tools/verify_packaging.py`, `README.md`, `docs/migration-packaging.md`.
Migrations 0001–0007: untouched.

## 3. Test results (exact)
| Run | passed | failed | skipped |
|---|---|---|---|
| Baseline before any change (`docs/phase-3-4/baseline_full_suite.log`) | 2460 | 0 | 15 |
| Phase 3.4 tests written first, before implementation (`tests_failing_first.log`) | 56 | **61** | 0 |
| Phase 3.4 tests + PG skeleton after implementation (`final/phase34_tests.log`) | 117 | 0 | 11 |
| **Full suite after implementation** (`final/full_suite.log`, 209.29 s) | **2577** | **0** | **26** |

2577 = 2460 + 117 new; 26 = 15 + 11 skeleton skips. No test was removed or skipped to obtain a pass.
Test categories actually executed: unit, SQLite integration, CLI, regression, packaging. PostgreSQL and PgBouncer: **not executed** (specification skeleton only).

## 4. Existing tests changed
1. `tests/test_migration_cli.py::test_irreversible_migration_still_blocks_multi_step_rollback` – previously asserted `"Rollback failed"` plus `"Irreversible"` (the run began and failed inside 0003's `downgrade()`). Phase 3.4 refuses the range before any DDL (AD-5/OD-7), so "Rollback failed" no longer appears. Now asserts exit 1, `Irreversible`, `nothing was changed`, and that the database revision stays `0004_rbac_refresh_tokens` (a stronger assertion). No other existing assertion changed.
Interpretation note: plan item CL4 ("unchanged output without a project scope") is honoured as "every existing output line is still printed"; the new `Scope:`/`Target revision:` lines are printed always, as required by A20/AD-5.

## 5. Build and packaging (`docs/phase-3-4/final/`)
- `python -m compileall -q src tests tools`: exit 0.
- `python -m build`: wheel + sdist built. `twine check dist/*`: PASSED (both). Wheel contains `migration_plan.py` and `migration_report.py`.
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage all **PASS** (272 checks ok, 0 FAIL). The `project-migrations` scenario (clean venv, installed wheel, fresh SQLite) additionally verifies: `rollback --yes` defaults to the project scope, `rollback --scope all` exits 2, a framework rollback across 0003 is refused with no change, production framework rollback is blocked with the database file unchanged, `migrate:reset --scope project --yes`, `migrate:status --json`; site-packages tree hash unchanged.

## 6. Migration hash comparison
SHA-256 of 0001–0007 before (`docs/phase-3-4/revision_hashes_before.txt`, identical to the Phase 3.3 baseline) vs after (`final/revision_hashes_after.txt`): **identical** (`diff` empty, rc=0).

## 7. Decisions followed
D-1 shared validation logic only (`migrate:check` command not implemented); D-2 `--to`; D-3 CF-5; D-4 guard; D-5 JSON on status/history only; D-6 exit 2; D-7 project-only reset allowed outside production; L-1 `framework_requires` is a static annotation (CF-6 refuses framework ids as dependency edges); L-3 production framework block covers all layouts.

## 8. Known limitations
- Static (AST) pre-flight cannot see dynamically built table names or foreign keys (warnings only); the database error remains the last defence.
- SQLite does not provide the guarantees PostgreSQL does: a failed run may be partially applied (reported honestly, characterised not assumed); SQLite concurrency is best effort (LK8/LK9 assert integrity, not serialisation).
- Concurrency, lock timeout, DDL timeout, PgBouncer transaction pooling and PostgreSQL transactional rollback are **unverified** (Phase 3.6; scenarios specified in `tests/postgres/`).
- `health`/`deploy_check` still inspect the framework scope only (Phase 3.5).
- A project revision with an irreversible downgrade is detected only when `downgrade()` begins with an unconditional `raise NotImplementedError`; other irreversible patterns fail at run time (reported, redacted).

## 9. Confirmations
PostgreSQL/PgBouncer **not tested**. Phase 3.4 is **not** marked approved or completed. Phase 3.5/3.6 not started. Revisions 0001–0007 unchanged. No session-level advisory locks introduced.

## 10. Deliverable ZIP
`fastapi-learning.zip`: **629 entries (548 files, 81 directories)**; `zipfile.testzip()` = None; `unzip -tq`: no errors; `unzip -Z1` lists 629. One project tree only (a single `src/fastapi_modular_framework`, no nested archive, no second copy); excluded and absent: venv/.venv, `__pycache__`, `.pytest_cache`, `.git`, `.env`, `*.pyc`, `*.zip`, dist/build/egg-info, `.github/modernize/`. All Phase 3.4 source, tests, plans, report and logs are present (checked programmatically).
