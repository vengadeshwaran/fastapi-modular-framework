# STEP 9 – Phase 3.4: Migration Execution & Rollback Management — Implementation Plan

Status: **PLAN ONLY (revision 1). Nothing in this document has been implemented, no phase is marked completed, no migration was run, no
application source was modified.** Implementation starts only after explicit approval. Phases 3.5 and 3.6 are not started.
Companion documents: `STEP_9_PHASE_3_4_TEST_PLAN.md`, `STEP_9_PHASE_3_4_ARCHITECTURE_REVIEW.md`.

Sources read: Phase 3.1 architecture / decisions / test plan / review, Phase 3.2 report, Phase 3.3 plans and report, and — verified against the
code, not only the documents — `cli/commands/{migrate,rollback,migrate_reset,migration_status,migration_history,make_migration}.py`,
`cli/services/{migrations,migration_scopes,migration_preflight,project_migration_skeleton,health}.py`, `migrations/{runtime,names,requirements}.py`,
`core/config.py`, `cli/utils/errors.py`, `cli/commands/runner.py`, and `tests/test_migration_cli.py`, `tests/test_phase32_*.py`, `tests/test_phase33_*.py`.

---

## 1. Current implementation findings (verified in the code)

### 1.1 What already exists (do not rebuild)
| Area | Finding | Where |
|---|---|---|
| Two independent environments / version tables | Framework scope = `alembic_version`; project scope = `alembic_version_<pkg>` (validated, ≤63 bytes, framework name and reserved names rejected: `validate_version_table_name("alembic_version")` raises). Scopes use separate `Config` objects. | `migrations/names.py`, `cli/services/migration_scopes.py` |
| `migrate [--scope all\|framework\|project]` | Implemented in 3.3: `run_migrate` — statuses + `ensure_linear_history` for each scope, read-only pre-flight, framework then project, a project failure after a framework success is reported as such. Idempotent re-run (second run finds nothing pending). | `cli/services/migrations.py::run_migrate`, `cli/commands/migrate.py` |
| `migrate:status` / `migrate:history` `--scope` | Implemented in 3.3, read-only, per-scope sections only when a project scope is configured; output unchanged otherwise. | `cli/commands/migration_status.py`, `migration_history.py` |
| Collision pre-flight | CF-1 (pending framework revision vs existing table), CF-2 (pending project revision creating a reserved/version table), CF-3 (`--scope all` only), `framework_requires` check. Read-only (SELECT/PRAGMA), static (AST) table-name extraction, dynamic names → warning. | `cli/services/migration_preflight.py` |
| Locking | `acquire_migration_lock` runs **inside the migration transaction** before `run_migrations()` in the one shared `run_environment` used by **both scopes and both directions** (upgrade and downgrade): `SET LOCAL lock_timeout`, `SELECT current_database()`, `pg_advisory_xact_lock(key)`, `SET LOCAL lock_timeout` (DDL). Key = sha256 of namespace + server-reported database name; one key for all scopes/apps of a database; no session-level locks; no-op on non-PostgreSQL. `MIGRATION_LOCK_TIMEOUT` (60) / `MIGRATION_DDL_LOCK_TIMEOUT` (10) exist and are validated (1…3600). Lock timeout → `MigrationLockTimeoutError` → printed without driver text. `transaction_per_migration=False` explicit. | `migrations/runtime.py`, `core/config.py` |
| Safety nets | Ownership filter, `strip_drop_table_ops`, FK contract (`users.id`/`roles.id`, explicit `ondelete`), reserved-name checks at model load, post-generation AST check. Revision creation is atomic no-clobber (Phase 3.3 follow-up). | `database/ownership.py`, `migrations/runtime.py`, `migrations.py` |
| Error redaction | `safe_error_text` + `redact`; runtime errors are converted by `_run` to `MigrationError` (exit 1). | `cli/services/migrations.py` |
| Confirmation helpers | `ask_confirmation` (no terminal ⇒ "no"), `typer.Exit(EXIT_FAILURE)` on decline; `migrate:reset` has `settings.is_production` block and a typed word `reset`. | `cli/commands/runner.py`, `migrate_reset.py` |

### 1.2 Gaps — what Phase 3.4 must change (verified)
| # | Gap | Evidence | Consequence today |
|---|---|---|---|
| G-1 | `rollback` and `migrate:reset` have **no `--scope`** and call `MigrationService.for_project(root)`, which is always the **framework** scope (or the project's own `alembic.ini`). | `rollback.py:21`, `migrate_reset.py:46` | In a generated project with project migrations, `rollback` silently targets the **framework** chain — the opposite of AD-5 (default must be project) and it can drop `users`/`roles`. **This is the most important defect to fix.** |
| G-2 | No production protection on `rollback` at all (only `migrate:reset` checks `is_production`). | `rollback.py` | Framework rollback is possible in production, violating the approved AD-5/Q6. |
| G-3 | No typed-target / `--confirm-revision` confirmation (OD-4). | `rollback.py` | `--yes` alone works in production for project rollback. |
| G-4 | No irreversible-revision pre-flight. `0003_hash_plaintext_passwords.downgrade()` raises `NotImplementedError` **during** execution; there is no static list. `rollback --steps 3` from 0005 and `migrate:reset` start executing downgrades (0005, 0004 …) before failing at 0003. On PostgreSQL the single transaction rolls everything back; on SQLite DDL may already have been applied. | `migrations/versions/0003…:90`; no `IRREVERSIBLE` in `src` | Violates OD-7 (reset must refuse before changing anything). |
| G-5 | No "applied project revision requires the framework revision being undone" check (Arch §5.4). `framework_requires` is only enforced for upgrades. | `migration_preflight._requirement_problems` is upgrade-only | Framework rollback could remove `users`/`roles` under applied project FKs (PostgreSQL would refuse; SQLite would not). |
| G-6 | Rollback uses a **relative** Alembic target (`-N`) resolved by Alembic **after** the advisory lock. If another runner changes the head while this one waits for the lock, `-N` resolves from the **new** head — different from what the user confirmed. | `migrations.py::rollback_target` returns `("-N", description)`; `rollback.py` passes `target` | Confirmed target ≠ executed target (race). Requires an absolute target + an "expected current" guard. |
| G-7 | No explicit-revision rollback (`--to`), no validation that a target is an ancestor of the current revision in the chosen scope. | `rollback.py` options | Target-revision rollback (objective B) unavailable. |
| G-8 | `--scope` is validated by hand in each command (`MigrationError`, exit **1**); an invalid value is a *usage* error elsewhere in the CLI (exit 2). Parse logic duplicated across `migrate`, `migrate:status`, `migrate:history`, `run_migrate`. | commands + `run_migrate` | Inconsistent exit codes; duplicated logic (E-requirement "do not duplicate"). |
| G-9 | Partial-failure reporting is a single sentence; no structured result (what was applied, what failed, what is still pending, current revisions per scope). On SQLite a failed scope may be half-applied and the message does not say where each version table stands. | `run_migrate` | Weak diagnostics (objective F). |
| G-10 | **`migrate:check` does not exist.** `check` is the unrelated deployment-readiness command (`check.py`, with `--json`). Phase 3.1 assigns `migrate:check` to **Phase 3.5**. | `cli/commands/` listing; Arch §13 | Needs an owner decision (see §9, D-1). |
| G-11 | Pre-flight does not detect: project revision whose `down_revision`/`depends_on` names a **framework** revision id; unsupported framework FK targets / missing `ondelete` in **hand-written** revisions; a pending project revision creating a table that **already exists** in the database (non-reserved). | `migration_preflight.py` scans only `create_table`/`rename_table` | Objective D items; failures surface only as DDL errors (and half-applied SQLite state). |
| G-12 | `health` Migration Status and `deploy_check` look at the framework scope only. | `health.py:299` | Out of scope for 3.4 (3.5 owns `health`); recorded to avoid surprise. |
| G-13 | No JSON output for any migration command (only `check --json`). | `grep json cli/commands` | Objective F "JSON, if supported": currently not supported (see D-5). |
| G-14 | Existing tests pin current behaviour that Phase 3.4 intentionally changes (see §8 "Existing tests expected to change"). | `tests/test_migration_cli.py` | Must be reviewed one by one, never loosened silently. |

### 1.3 Behaviour that must stay unchanged
`rollback` outside project scopes (legacy `alembic.ini`/framework-only projects): same prompts, same messages, same `--steps`, same exit codes. Revisions 0001–0007 untouched (SHA-256 pinned). `--sql` still not offered. SQLite behaviour: no lock statements.

---

## 2. Architecture (what Phase 3.4 adds; approved decisions unchanged)

All new logic lives in **shared services**; commands become thin (parse → call service → print). No decision of Phase 3.1 is changed; every limitation found is in the Architecture Review.

```
cli/commands/{migrate,rollback,migrate_reset,migration_status,migration_history}
        │   parse options only (shared scope option + shared printers)
        ▼
cli/services/migration_plan.py        NEW  scope resolution, option validation, MigrationContextInfo (which scopes exist)
cli/services/migration_preflight.py   EXT  upgrade checks (3.3) + new checks (CF-5/6/7) + rollback checks (RB-*)
cli/services/migrations.py            EXT  run_migrate (structured result), run_rollback, run_reset, absolute-target resolution
migrations/runtime.py                 EXT  "expected current" guard evaluated inside the lock
migrations/names.py                   EXT  IRREVERSIBLE_FRAMEWORK_REVISIONS (stdlib only)
cli/utils/migration_report.py         NEW  result dataclasses + human printer (+ optional JSON dict form)
```

### 2.1 A. Migration execution (`migrate`)
Semantics (already implemented in 3.3; 3.4 hardens and specifies them):

| Command | Behaviour |
|---|---|
| `migrate` / `migrate --scope all` | No project configured ⇒ identical to `--scope framework` (today's output). Project configured ⇒ pre-flight for both scopes, then **framework upgrade (one transaction)**, then **project upgrade (one transaction)**. |
| `migrate --scope framework` | Framework only; project scope not loaded for execution (but a configured-and-broken project setup still fails fast — existing rule: never fall back silently). |
| `migrate --scope project` | Requires configured project scope (else usage error). Pre-flight includes `framework_requires` against the **applied** framework revision; the framework scope is never modified. |
| Independence | Separate version tables; a project revision never lists a framework revision in `down_revision`/`depends_on` (new check CF-6 enforces this). `framework_requires` is a **non-Alembic annotation** (module variable, read statically); it creates no Alembic dependency edge and no shared chain. (Clarification, see review L-1.) |
| Partial failure | PostgreSQL: the failing scope's transaction rolls back entirely; the other scope's earlier success persists. SQLite/other: DDL may be non-transactional ⇒ state after failure is **re-read per scope** and reported; no automatic repair. |
| Safe re-run | Every mutating command re-reads each scope's version table **after** acquiring the lock (Alembic does this inside `run_migrations`), so a waiter finds nothing pending (exit 0). Re-running after a failure resumes at the failed scope. |
| Result | `MigrateOutcome` gains per-scope `status` (`applied`, `up_to_date`, `failed`, `not_run`) plus `error` text (redacted), and the final revisions of **both** scopes even when one failed (re-read, read-only). |

### 2.2 B. Rollback (`rollback`)
```
rollback [--scope framework|project] [--steps N | --to REVISION] [--yes] [--confirm-revision ID]
```
* **Default scope**: `project` when project migrations are configured, else `framework` (today's behaviour). `--scope all` → usage error (exit 2: "rollback works on one scope at a time", AD-4/AD-5).
* **Target resolution** (new, shared by both scopes): resolve an **absolute** target revision id (or `base`) from `--steps N` (counted in the chosen chain only, as today) or `--to REVISION` (**new option, needs approval — D-2**). Validation: single DB head in that scope; DB revision known to the scripts; no merge point crossed; for `--to`: the revision must exist in the chosen scope's chain and be a **strict ancestor** of the current revision (or `base` for project scope; framework `base` is only reachable below 0003, which is refused by RB-3). Unknown or non-ancestor ⇒ refuse, nothing changed (exit 1). `--steps` and `--to` are mutually exclusive (exit 2).
* **Always printed before any prompt** (AD-5/A20): scope, current revision, **target revision**, the revisions that will be undone (in order), and the data-loss warning. Printed even with `--yes`.
* **Confirmation matrix**

| Environment | Scope | Behaviour |
|---|---|---|
| any | framework | pre-flight RB-1…RB-4 (below) |
| **production** | **framework** | **Blocked completely.** Exit 1, message names the supported path (restore from backup + previous package version). No flag, no `--yes`, no `--confirm-revision`, no environment override. Checked **first**, before connecting to the database. |
| production | project | typed confirmation of the **target revision id** (interactive) **or** `--yes --confirm-revision <target-id>`; `--yes` alone ⇒ exit 1, nothing changed; wrong id ⇒ exit 1, nothing changed; target `base` is confirmed by typing `base`. No terminal and no `--confirm-revision` ⇒ "no". |
| non-production | project / framework | existing prompt (`Proceed with rollback?`) or `--yes`. `--confirm-revision` is accepted and, if given, must match (a mismatch fails — never silently ignored). |

* **Framework-only pre-flight (non-production)**, all **before any DDL**:
  * RB-1 *applied project revision requires the revision being undone* (Arch §5.4): read the project version table, read each applied project revision's static `framework_requires`; if any requirement lies in the range being undone ⇒ refuse naming the project revision and the framework revision. (Project scope not configured ⇒ check skipped.)
  * RB-2 *irreversible range*: `IRREVERSIBLE_FRAMEWORK_REVISIONS = {"0003_hash_plaintext_passwords"}` (stdlib constant in `migrations/names.py`, pinned by a test that parses the package's revision files and proves `downgrade()` raises). A target below or at 0003's undo ⇒ refuse (message contains the word "Irreversible", preserving the substring asserted by existing tests).
  * RB-3 *never below 0003 via any path* (same constant; covers `--to`).
* **Project irreversible detection** (best effort, static): a project revision in the range whose `downgrade()` contains an unconditional `raise` ⇒ refuse before DDL. Anything the AST cannot prove is left to runtime failure (below).
* **Execution**: `command.downgrade(config, <absolute target>)` through the shared runtime (lock, timeouts, single transaction). New **expected-current guard** (G-6): `config.attributes["fmf_expected_current"]` = the revision(s) the user confirmed; `run_environment` verifies it **after** the advisory lock and **before** `run_migrations()`, and aborts with "The database changed while waiting for the migration lock; nothing was changed. Run the command again." Also applied to `migrate:reset`.
* **Failure**: PostgreSQL: whole downgrade rolled back, version table unchanged, message "Rollback failed: …" (redacted), exit 1, then the command **re-reads and prints the current revision** (read-only). SQLite: exit 1; re-read state printed with the explicit statement "this database does not run DDL transactionally; verify the schema or restore from backup" (message only; no automatic repair, no `stamp`).

### 2.3 B'. `migrate:reset` (Phase 3.1 places it in 3.4)
`migrate:reset [--scope project|framework|all] [--yes]`; default = project when configured, else framework (today). Order **project → framework**. Production: blocked entirely (unchanged, extended to all scopes). **OD-7 pre-flight** before changing either scope: a framework/`all` reset when the framework scope is at or beyond 0003 ⇒ refuse (nothing changed, project data never destroyed by a reset that cannot finish); project-only reset is allowed (project chain only; static irreversible check applies). Typed word `reset` stays. `--scope all` is accepted here only (Arch §5.2).

### 2.4 C. Locking (integration; no new mechanism)
Already implemented by the shared runtime. 3.4 work is **integration and proof, not new design**:
* Confirm (test) that downgrade (`rollback`, `migrate:reset`) goes through the same `acquire_migration_lock` path — the same key for framework and project scopes and for every application sharing the database.
* Add the expected-current guard (above) so a lock waiter cannot execute a different downgrade than the one confirmed.
* Lock timeout in a multi-scope run: the failing scope reports `MigrationLockTimeoutError` text (no driver text); the earlier scope's success is reported; exit 1.
* No session-level advisory locks anywhere (existing test `test_session_level_locks_are_never_used` remains; extended to new code paths by a grep-style guard test).
* Real concurrency proof is **PostgreSQL (and PgBouncer) work reserved for Phase 3.6**. Phase 3.4 verifies only: statement ordering/recording stubs, the SQLite single-process behaviour, and that no lock SQL is issued on SQLite.

### 2.5 D. Cross-scope safety (pre-flight additions)
| ID | Check | Applies to | Result |
|---|---|---|---|
| CF-1/2/3 | existing (3.3) | upgrade | unchanged |
| **CF-5** | a pending **project** revision creates a table that **already exists** in the database (and is not owned by this scope's history) | `migrate` project step / `all` | refuse, names table + revision; suggests scratch database / `--empty` baseline (consistent with OD-C). Dynamic names ⇒ warning. |
| **CF-6** | a project revision's `down_revision` or `depends_on` names a **framework** revision id (or any id not in the project chain) | `migrate`, `rollback`, status/history validation | refuse with "project revisions must not reference framework revisions; use `framework_requires`" |
| **CF-7** | hand-written project revision with a foreign key to a framework table/column outside the supported set (`users.id`, `roles.id`), via `sa.ForeignKey("t.c")` / `ForeignKeyConstraint` / `create_foreign_key` string literals | `migrate` | refuse (static); missing `ondelete` on supported targets ⇒ **warning** (cannot be proven statically in every form) |
| CF-8 | project scope configured but missing/invalid (marker, `env.py` header, `versions/`, models module, version-table name equals framework's/reserved) | every command | existing loader errors (3.2), now asserted for **all** commands including `rollback`/`reset` (today they ignore the project setup) |
| CF-9 | scope combination validity | all commands | `rollback --scope all` ⇒ exit 2; `--scope project` without configuration ⇒ exit 2 (usage) with the configuration hint; unknown scope ⇒ exit 2 |
| CF-10 | rollback requirement + irreversible checks (RB-1…RB-3) | `rollback`, `migrate:reset` | see §2.2/2.3 |

### 2.6 E. CLI consistency (single implementation)
* One shared Typer option factory `scope_option(default, allow_all)` in `cli/commands/runner.py` (or a new `cli/commands/scope_options.py`) and one `parse_scope()` in `migration_plan.py`. Used by all five commands. Removes the hand-written `if scope not in …` blocks (G-8).
* One `resolve_scopes(root, requested, *, command)` returning the ordered scopes to act on, raising the right error class.
* One result/printer module (§2.7). `migrate`, `rollback`, `migrate:reset` call `run_migrate` / `run_rollback` / `run_reset`; commands contain no migration logic.
* `migrate:status` / `migrate:history` stay read-only and lock-free; their `--scope` semantics are unchanged (3.3).
* **`migrate:check`**: validation logic (`validate_scopes`, built from the pre-flight and the CF-6/CF-7/RB checks) is designed here as a service so that `migrate`, `rollback` and the future command share it; **the command itself remains Phase 3.5** unless the owner decides otherwise (D-1).

### 2.7 F. Errors, exit codes, reporting
| Condition | Exit | Message rule |
|---|---|---|
| success / nothing to do | 0 | |
| invalid option value or combination (unknown scope, `rollback --scope all`, `--steps` with `--to`, scope `project` without configuration) | **2** (`EXIT_USAGE`) | `MigrationUsageError(CLIError)` new subclass, `exit_code = EXIT_USAGE` |
| refused by pre-flight / protection (production block, irreversible, requirement, collision, wrong confirmation) | 1 | nothing changed — the message says so |
| declined or no terminal | 1 (existing) | "Aborted. Nothing was changed." |
| execution failure (migration error, lock timeout, DDL timeout, connection) | 1 | redacted; states what ran |
| partial (framework applied, project failed) | 1 | structured report (below) |

`EXIT_USAGE` for an invalid `--scope` changes today's exit code 1 (3.3) → 2; it is the only exit-code change and is listed in §8 and the review (R-4).

Partial-execution report (printed on stderr-equivalent console error stream, secrets redacted):
```
Migration did not complete.
  Framework: applied 0006 → 0007            (current: 0007_create_notifications_table)
  Project:   FAILED — <redacted one-line cause>   (current: 2026…_abc, unchanged | state re-read: …)
  Not run:   -
The framework migrations stay applied. Fix the project migration and run 'python manage.py migrate --scope project'.
```
Logging: the existing `redact`/`safe_error_text` path only; no URLs, no credentials, no absolute paths in messages (existing tests assert this for 3.3; new commands get the same assertions). No new logger output at INFO that contains SQL text.

**JSON**: not supported by any migration command today (G-13). Proposal (D-5, needs approval): a shared `--json` flag **only on read-only commands** (`migrate:status`, `migrate:history`) built from the result dataclasses' `as_dict()`; mutating commands keep human output. If the owner prefers no JSON in 3.4, the dataclasses still carry `as_dict()` so Phase 3.5 can add it cheaply.

---

## 3. Files / modules

### 3.1 Expected to change
| File | Change |
|---|---|
| `cli/commands/rollback.py` | new options (`--scope`, `--to`, `--confirm-revision`), thin wrapper over `run_rollback`; printing via report module |
| `cli/commands/migrate_reset.py` | `--scope`, OD-7 pre-flight via `run_reset`, production block for all scopes |
| `cli/commands/migrate.py`, `migration_status.py`, `migration_history.py` | shared scope option/parser; structured-result printing; optional `--json` (D-5) |
| `cli/services/migrations.py` | `run_rollback`, `run_reset`, absolute-target resolution (`resolve_rollback_target`), structured `MigrateOutcome`, `expected_current` plumbing, partial-failure state re-read; `rollback_target` retained (existing tests call it) |
| `cli/services/migration_preflight.py` | CF-5, CF-6, CF-7; rollback checks RB-1…RB-3; shared validators |
| `migrations/runtime.py` | `fmf_expected_current` guard after the lock |
| `migrations/names.py` | `IRREVERSIBLE_FRAMEWORK_REVISIONS` (stdlib-only) |
| `cli/utils/errors.py` | `MigrationUsageError` (exit 2) |
| `cli/commands/runner.py` | shared `scope_option`, typed-confirmation helper |
| `docs/migration-packaging.md`, `README.md` | rollback/reset/production protections, exit codes, partial-failure recovery |
| `tests/test_migration_cli.py`, `tests/test_phase32_scopes.py` | only the assertions listed in §8 (each reported with reason) |

### 3.2 New files
`cli/services/migration_plan.py`, `cli/utils/migration_report.py`, `tests/phase34_helpers.py`, `tests/test_phase34_execution.py`, `tests/test_phase34_rollback.py`, `tests/test_phase34_preflight.py`, `tests/test_phase34_cli.py`, `tests/test_phase34_locking.py`, and a PostgreSQL/PgBouncer test **module skeleton** (`tests/postgres/…`, skipped unless a test database URL is provided — written and reviewed in 3.6, **not** executed in 3.4), `STEP_9_PHASE_3_4_REPORT.md` and `docs/phase-3-4/` logs at delivery.

### 3.3 Must NOT change
Migrations 0001–0007; the ownership rules and FK contract; `strip_drop_table_ops`; the lock derivation, namespace and settings defaults; `rollback`/`reset` behaviour for projects that own an `alembic.ini` (legacy) except where the defects G-2/G-4/G-6 apply equally (they do apply: production block and irreversible pre-flight protect the **framework** scope in every layout — see review L-3).

---

## 4. Implementation sequence and dependencies

| # | Task | Depends on | Notes |
|---|---|---|---|
| T0 | Baseline: full suite + packaging + revision hashes, logs saved (as in 3.3) | — | no source edits before it finishes |
| T1 | Tests first: Phase 3.4 unit/integration/CLI tests written, run, expected failures recorded | T0 | |
| T2 | `MigrationUsageError`, `migration_plan.py` (scope parsing/resolution), shared option | T1 | removes duplicated parsing; keeps messages |
| T3 | `IRREVERSIBLE_FRAMEWORK_REVISIONS` + guard test (parses revision files) | T1 | stdlib only |
| T4 | Rollback target resolution (absolute id, `--steps`/`--to`, validation) | T2 | |
| T5 | Pre-flight additions CF-5/6/7 and RB-1…RB-3 | T3, T4 | reuse AST helpers from 3.3 |
| T6 | `fmf_expected_current` guard in `runtime.py` | T4 | runtime tests extended |
| T7 | `run_rollback` + production/typed-confirmation + `rollback` command | T2–T6 | |
| T8 | `run_reset` + OD-7 pre-flight + `migrate:reset` command | T3, T5, T6 | |
| T9 | Structured `MigrateOutcome` + report printer; `migrate`, `migrate:status/history` use shared option/printer; optional `--json` (D-5) | T2 | |
| T10 | Existing-test assertion updates (strictly the §8 list) | T7–T9 | each justified |
| T11 | Docs: README, `docs/migration-packaging.md` (protections, exit codes, recovery) | T7–T9 | |
| T12 | Packaging scenario additions (`tools/verify_packaging.py`): rollback/reset in a clean venv on SQLite | T7–T9 | |
| T13 | Full regression, build, twine, packaging, hash comparison, report, clean ZIP | all | |

Parallelisable after T2: T3 ‖ T4; T7 ‖ T8 ‖ T9 after T6.

---

## 5. Risks and mitigations
| ID | Risk | Mitigation |
|---|---|---|
| R-1 | Defaulting `rollback` to the project scope changes behaviour for projects that already have project migrations (they currently roll back the framework). | Only projects with `[tool.fastapi-modular.migrations]` are affected (introduced in 3.3); the new default is the approved AD-5; release note; framework rollback remains available via `--scope framework` outside production. |
| R-2 | Pre-flight refusals (CF-5/6/7) false-positive on legitimate hand-written revisions. | Static, literal-only checks; dynamic constructs ⇒ warning, never refusal; each rule has positive and negative tests; every message names the rule and the fix. |
| R-3 | SQLite DDL is non-transactional ⇒ failed rollback/reset may leave partial state. | Pre-flight moves foreseeable failures (irreversible, requirement) before DDL; unforeseeable failures are reported with re-read state; documented; characterised by tests that **record** rather than assume SQLite behaviour. |
| R-4 | Exit code 2 for invalid scope changes a 3.3 behaviour (was 1). | Single, documented change; test updated with reason; no known consumer (3.3 shipped to the owner only). If rejected, keep 1 (D-6). |
| R-5 | Expected-current guard adds a runtime option; mistakes could block legitimate runs. | Guard only active when the CLI passes `fmf_expected_current`; absent ⇒ legacy behaviour (raw Alembic path untouched); unit tests for match/mismatch/absent. |
| R-6 | Existing tests pin messages/flows that must change (reset irreversible, production). | §8 list; each change is justified; substring "Irreversible" kept so existing assertions on it still hold. |
| R-7 | `--to` expands the CLI surface. | Optional; decision D-2; implemented on the same resolver as `--steps`, so no second code path. |
| R-8 | Reading `framework_requires` of **applied** project revisions needs the revision files; a missing file for an applied revision. | Treated as "unknown requirement" ⇒ framework rollback refused with a clear message (fail closed). |
| R-9 | PostgreSQL/PgBouncer behaviour is unverified in 3.4. | Stated everywhere; SQL-recording stubs only; real tests deferred to 3.6; no claim made. |
| R-10 | Scope creep into 3.5 (`migrate:check`, `health`). | Explicit non-goals (§7); D-1. |

---

## 6. Acceptance criteria
1. In a project with project migrations, `rollback` defaults to the project scope, counts steps in the project chain only, and never touches the framework version table (T-RB1).
2. Framework rollback is refused in production with every flag combination, before any database access (T-RB8…RB10); project rollback in production requires the typed or `--confirm-revision` target; `--yes` alone fails.
3. Rollback and reset refuse irreversible ranges and framework requirements **before any DDL**; the database is byte-identical after a refusal (SQLite file comparison).
4. The executed downgrade target equals the confirmed target (expected-current guard proven by a deterministic race test).
5. `migrate` executes framework before project, re-runs are no-ops, partial failure reports both scopes' state, no secrets (T-X*).
6. Pre-flight CF-5/6/7 and RB checks have positive and negative tests and issue no write statements.
7. All five commands share one scope parser/option; no duplicated business logic (static test: no command module imports `alembic` or contains `command.upgrade|downgrade`).
8. Exit codes follow §2.7; messages never contain URLs, credentials or absolute paths.
9. Regression: all pre-existing tests pass except the assertions listed in §8; migrations 0001–0007 hashes identical; build/twine/`verify_packaging.py` pass; clean ZIP verified.
10. Reports state plainly that PostgreSQL and PgBouncer were **not** tested in 3.4.

## 7. Non-goals (unchanged by this phase)
`migrate:check` command and `health`/`deploy_check` changes (3.5), documentation overhaul beyond the listed sections (3.5), real PostgreSQL/PgBouncer tests (3.6), SQLite locking redesign, any change to revisions 0001–0007, new migration commands, `alembic stamp` adoption, offline `--sql`.

## 8. Existing tests expected to change (to be confirmed by running; each will be reported with its reason)
| Test (file) | Why it may change |
|---|---|
| `test_reset_stops_at_irreversible_migration_and_reports_failure` (`test_migration_cli.py`) | OD-7: reset now refuses up front. Expected outcome (exit 1, "Irreversible" in output, files unchanged) stays; the DB-unchanged assertion becomes stronger. Likely no edit. |
| `test_real_irreversible_migration_0003_blocks_rollback` | pre-flight now refuses instead of failing in `downgrade()`; message keeps "Irreversible"; DB revision stays 0003. Likely no edit. |
| `test_irreversible_migration_still_blocks_multi_step_rollback` | same family. |
| rollback tests that rely on the relative `-N` target (`test_rollback_target_service_values_and_limits`) | `rollback_target` is kept for compatibility; if its return shape changes the test is updated, with reason. |
| `3.3` scope tests asserting `--scope everything` exit ≠ 0 | still true (2). |
| Any test invoking `rollback`/`migrate:reset` in a project that has project migrations | default scope changed (AD-5) — expected to be none outside the new tests. |

---

## 9. Decisions needed from the owner (not assumed)
| ID | Question | Recommendation |
|---|---|---|
| D-1 | `migrate:check`: Phase 3.1 schedules the **command** for 3.5. Implement only the shared validation service in 3.4 and the command in 3.5? | Yes (service now, command in 3.5). |
| D-2 | Add `rollback --to REVISION` (target-revision rollback)? | Yes — same resolver as `--steps`. |
| D-3 | CF-5: refuse a pending project revision that creates an already-existing table (consistent with OD-C)? | Yes. |
| D-4 | Expected-current guard (`fmf_expected_current`) for rollback/reset — a small, backward-compatible runtime addition. | Yes. |
| D-5 | JSON output: only `migrate:status`/`migrate:history`, or none in 3.4? | Read-only commands only. |
| D-6 | Invalid `--scope` → exit 2 (usage) instead of today's 1? | Yes. |
| D-7 | `migrate:reset` for the project scope only is allowed in non-production with the existing typed word; `--scope all` keeps OD-7. | Yes. |
