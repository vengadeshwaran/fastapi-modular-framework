# STEP 9 – Phase 3.5: Migration Validation & Safety Checks — Implementation Plan

Status: **PLAN ONLY (revision 1).** Nothing here has been implemented. No source file, migration revision, test or configuration was modified; no migration or test
was run for this plan. Phase 3.4 is treated as approved (owner statement); Phase 3.6 is not started. Companions: `STEP_9_PHASE_3_5_TEST_PLAN.md`,
`STEP_9_PHASE_3_5_ARCHITECTURE_REVIEW.md`.
Sources read: Phase 3.1 architecture (§3.3, §3.4, §5.2, §5.4, §7.2, §8, §9, §13), decisions (AD-3, AD-4, AD-9, AD-10, OD-6, NR-3) and test plan (A14, A22, A23, O8, P10, C6f);
the Phase 3.4 plans and report; and the code as it stands: `cli/services/{migration_preflight,migrations,migration_scopes,health}.py`, `database/ownership.py`,
`migrations/{runtime,names,requirements}.py`, `cli/registry.py`, `cli/commands/{migration_status,migration_history,check}.py`, `cli/utils/migration_report.py`, `README.md`, `docs/{migration-packaging,versioning}.md`.

---

## 1. Current implementation findings (verified in the code)

### 1.1 What already exists (reused, not rebuilt)
| Check family | Existing function | Notes |
|---|---|---|
| Project configuration / marker / shim / version-table validity | `migration_scopes.load_project_scope` (+ `names.validate_version_table_name`) | **fail-fast**: raises on the first problem (single message). Reports `versions/`-less layout? — *to be confirmed by a test (T-first), not assumed* |
| Reserved/pinned framework tables, version-table names | `migrations/names.py` (`RESERVED_FRAMEWORK_TABLES`, `PINNED_FRAMEWORK_TABLES`, `FRAMEWORK_VERSION_TABLE`) | stdlib-only |
| Tables created by a revision file (`create_table`, new name of `rename_table`) | `migration_preflight.created_tables` (AST) | create/rename only; **other `op.*` table arguments are not scanned** |
| Reserved-name use in a revision | `reserved_name_problems`, `validate_revision_file` (no upgrade `drop_table`, downgrade drops only own tables, no framework model/service imports) | `validate_revision_file` is applied to *generated* files only; not run over existing/hand-written files |
| Framework ids used as dependency edges (CF-6) | `framework_edge_problems`, `ensure_project_files_valid` | static |
| Foreign keys to framework tables in revision files (CF-7) | `foreign_key_problems` | static; string literals only |
| `framework_requires` annotation | `declared_requirement`, `_requirement_problems`, `migrations/requirements.py` | requirement vs *known* framework ids / applied state exists for upgrades and rollback |
| Collision pre-flight CF-1/2/3/5 | `run_preflight` | **raises** `PreflightError`; no non-raising "collect findings" form |
| Irreversible detection | `downgrade_is_irreversible`, `IRREVERSIBLE_FRAMEWORK_REVISIONS` | static |
| Model-side ownership, duplicate mapping, reserved names, FK contract | `ownership.import_project_models`, `classify`, `validate_ownership`, `reserved_table_conflicts`, `validate_foreign_keys` | needs the project's models imported (project code runs) |
| Version-table reads | `MigrationService.current_revisions` (opens a read-only connection; does **not** load scripts) | |
| Read-only status/history, JSON for them | `migration_status`/`migration_history` + `migration_report` (`status_dict`/`history_dict`) | JSON approved in 3.4 (D-5) for those two only |
| Read-only proof tooling | `Recorder` (SELECT/PRAGMA assertion), SQLite byte comparison | tests |

### 1.2 Gaps — what Phase 3.5 must add (verified)
| # | Gap | Evidence |
|---|---|---|
| G-1 | **`migrate:check` does not exist** (`registry.py` has no entry; `check` is the unrelated deployment-readiness command). | `cli/registry.py` |
| G-2 | No unified, non-raising validation service: the checks are scattered raising functions (`PreflightError`, `ScopeConfigurationError`, `MigrationError`) that stop at the first problem. A CI report needs **all** problems, each with an id, severity, scope and a fix hint. | `migration_preflight.py`, `migration_scopes.py` |
| G-3 | Chains are validated only through Alembic's `ScriptDirectory`, which **imports every revision module** (module-level code runs) and stops with Alembic's own wording on the first structural error (duplicate id, missing parent, cycle, syntax error). No static, all-errors chain validation exists. | `MigrationService.script`, `status()` |
| G-4 | Existing hand-written project revisions are never scanned for: `op.*` operations on reserved/framework tables other than `create_table`/`rename_table` (3.1 §3.4(2): "`op.*` first arguments"), framework model/service imports (O8 is only checked on *generated* files), `framework_requires` that names an unknown framework revision or is not a string. | `validate_revision_file` call sites |
| G-5 | "Duplicate table ownership" has no single report: framework-vs-project tables created by revisions of both chains regardless of pending state; the same table mapped by two models; a project model mapping a reserved name. Pieces exist in `ownership` (models) and `preflight` (pending revisions only). | |
| G-6 | No check that the stored `version_table` still matches the generated name for the (possibly renamed) package (A23 "flagged by `migrate:check`"). | `names.generate_version_table_name` exists; unused for validation |
| G-7 | No "pending autogenerate operations" dry-run and no unknown-tables listing (3.1 §3.3(6), §5.2, §7.2 `--models`). | |
| G-8 | `health` and `deploy_check` look at the framework scope only (recorded in 3.4 L-9). | `health.py:299` |
| G-9 | Documentation corrections scheduled for 3.5 are still open: README still says "Existing revisions (`0001`–`0004`) are never edited" (line 292) and describes `alembic.ini`-only behaviour; `docs/versioning.md` has no framework additive-migration policy (AD-10); no FK-safe contract page. | `README.md:292`, `docs/versioning.md` |
| G-10 | The 3.1 additive-policy static test ("a static test inspects framework revisions after `0007` for forbidden operations") does not exist yet (vacuous today: no revision after 0007). | `tests/` |
| G-11 | The approved design specifies `migrate:check [--models]`, exit 0/1, and **does not specify JSON** for it; 3.4 approved JSON only for `migrate:status`/`migrate:history`. | Arch §5.2/§7.2; 3.4 D-5 |

### 1.3 Honest correction about Phase 3.4
Phase 3.4's plan promised a "shared validation service (`validate_scopes`)". What shipped is the *reusable detection functions* listed above (used by `migrate`, `rollback`, `migrate:reset`);
there is **no** single aggregating service yet. Phase 3.5 creates it on top of those functions without changing their behaviour (so Phase 3.4 protections and tests are unaffected).

---

## 2. Proposed design

### 2.1 Principles
1. **Read-only, executes nothing.** No `upgrade()`/`downgrade()`/`command.*` call, no DDL/DML, no `alembic stamp`, **no advisory lock** (a check must not queue behind a long migration: C6f), no write to the project tree, no revision creation. Database access = `SELECT`/`PRAGMA` through the existing read-only helpers only.
2. **Static first.** Default analysis reads files with `ast` and `tomllib`; it does **not import revision modules** and **does not import the project's application code**. (Alembic's `ScriptDirectory` is therefore *not used* for chain validation.) Project code is imported only under `--models` (opt-in, as the approved design says).
3. **Independent scopes.** Each scope's chain is validated alone; cross-scope checks are a separate stage (Phase 3.1 two-environment rule unchanged).
4. **All problems, not the first.** Findings are collected; stages whose prerequisites failed are reported as `SKIP` (not as cascading noise).
5. **Reuse, never duplicate.** The validator calls the Phase 3.2–3.4 detection functions; where a function only exists in raising form it gets a *non-raising twin that the raising form delegates to* (behaviour of `run_preflight` etc. unchanged and pinned by their existing tests).
6. **Actionable.** Every finding has: stable id, severity, scope, message (no paths beyond project-relative, no URLs/credentials), and a `fix` hint.

### 2.2 Command
```
migrate:check [--scope all|framework|project] [--models] [--offline] [--json]
```
* `--scope` uses the shared parser from Phase 3.4 (`parse_scope`, `scope_option`); invalid value ⇒ exit 2.
* `--models` (approved §5.2): additionally imports the project's models module, validates ownership/duplicates/FKs on the *mapped metadata*, dry-runs autogenerate (project scope), lists unknown tables and prints the database identity and derived advisory-lock key (diagnostic only; PostgreSQL only).
* `--offline` (**new, needs approval — Q-2**): skip the database stage explicitly (CI without a database). Without it, an unreachable database is an **error** (never a silent skip of a safety gate).
* `--json` (**not specified by the approved design — Q-1**; recommended): machine-readable report, same family as `migrate:status --json`.
* Allowed in every environment including production (it is read-only). Exit codes: `0` no errors (warnings/infos allowed), `1` at least one error, `2` usage error.

### 2.3 Stages and findings catalogue
Severity: **E**rror (exit 1), **W**arning, **I**nfo. "DB" = needs the database stage. IDs are stable (`MC-<area>-<n>`), part of the JSON contract.

| Stage | ID | Check | Sev | Reuses / new |
|---|---|---|---|---|
| 1 Configuration (static) | MC-CFG-1 | project configuration/marker/shim/directory invalid or inconsistent | E | `load_project_scope` (message passed through; stage stops for the project scope, its later stages `SKIP`) |
| | MC-CFG-2 | version tables valid and **distinct** (framework `alembic_version` vs project) | E | `validate_version_table_name`, comparison |
| | MC-CFG-3 | stored `version_table` differs from the name generated for the current package (A23) | W | `generate_version_table_name` (stored value is still used) |
| | MC-CFG-4 | `script.py.mako` missing in the project migrations directory | W | new (file test) |
| | MC-CFG-5 | `versions/` missing (if the loader does not already refuse it) | E | confirm by test first |
| | MC-CFG-6 | layout note: legacy `alembic.ini` present / bundled framework migrations | I | existing layout detection |
| 2 Chains (static, per scope) | MC-CHN-1 | revision file cannot be parsed (syntax error / unreadable / no `revision`) | E | **new** `revision_graph.py` (AST) |
| | MC-CHN-2 | duplicate revision id within a scope | E | new |
| | MC-CHN-3 | `down_revision`/`depends_on` names a revision that does not exist **in the same scope** | E | new (framework ids used by a project file ⇒ MC-X-1 instead) |
| | MC-CHN-4 | more than one head; cycle | E | new |
| | MC-CHN-5 | merge points / branch labels | I | new |
| | MC-CHN-6 | framework chain intact: linear, ids as pinned, tables created by the chain equal `RESERVED_FRAMEWORK_TABLES` (the CF19 consistency) | E | `chain_created_tables` equivalent over the static graph |
| | MC-CHN-7 | irreversible ranges ("not reversible below 0003") | I | `IRREVERSIBLE_FRAMEWORK_REVISIONS`, `downgrade_is_irreversible` |
| 3 Cross-scope & ownership (static) | MC-X-1 | project revision names a framework revision as a dependency edge (CF-6) | E | `framework_edge_problems` |
| | MC-X-2 | `framework_requires` malformed (not a string) or names an unknown framework revision | E | `declared_requirement` + framework ids |
| | MC-X-3 | **duplicate table ownership**: a table created by revisions of both chains; a project revision creating a reserved framework table or either version table | E | `created_tables` over **all** revisions (not only pending) |
| | MC-X-4 | a project revision applies an operation to a reserved/framework table (`drop_table`, `add_column`, `alter_column`, `drop_column`, `create_index`, `rename_table`, `batch_alter_table`, `create_foreign_key` source/referent, …) | E | **new** `operated_tables` scan (per-op table-argument positions); extends CF-2 beyond `create_table` |
| | MC-X-5 | a project revision imports `fastapi_modular_framework.models|services|repositories` (O8) | E | `FORBIDDEN_IMPORTS` over existing files |
| | MC-X-6 | supported foreign keys in revision files: unsupported target ⇒ E; missing `ondelete` ⇒ W | E/W | `foreign_key_problems` |
| | MC-X-7 | raw SQL (`op.execute("…")`) whose string literal mentions a reserved table name | W | **new** heuristic (NR-3); never an error |
| | MC-X-8 | dynamic table names / non-literal arguments that cannot be analysed | W | `created_tables` warnings |
| | MC-X-9 | upgrade `drop_table` in a project revision for a *project* table | I | allowed by AD-9(4) (hand-written, reviewed); reported for visibility |
| 4 Models (`--models`; imports project code) | MC-MOD-1 | models module cannot be imported (module name only, no traceback) | E | `import_project_models` |
| | MC-MOD-2 | same table mapped twice | E | `OwnershipError` |
| | MC-MOD-3 | a project class maps a reserved framework table | E | `reserved_table_conflicts` |
| | MC-MOD-4 | model foreign keys: unsupported target / missing `ondelete` | E | `validate_foreign_keys` |
| | MC-MOD-5 | no project tables discovered (wrong `models_module`?) | W | `classify` |
| | MC-MOD-6 | tables with no mapped class (owner unknown) | W | `validate_ownership` |
| 5 Database (read-only; skipped by `--offline`) | MC-DB-1 | database unreachable (safe message only) | E | `check_connection`-style read, redacted |
| | MC-DB-2 | database revision unknown to the scripts, or multiple database heads, per scope | E | `current_revisions` + static graph |
| | MC-DB-3 | applied project revision requires a framework revision the framework version table has not reached; pending project revision whose requirement is not yet satisfied | E / W | requirement logic over the static graph |
| | MC-DB-4 | collision pre-flight for pending revisions (CF-1, CF-2, CF-5; CF-3 only when `--scope all`) | E | non-raising twin of `run_preflight` |
| | MC-DB-5 | pending revision counts per scope | I | |
| | MC-DB-6 | `--models`: pending autogenerate operations (ownership filter, never `drop_table`) — only when the project has no pending revisions, else `SKIP` with a reason | E | `compare_metadata` through the ownership filter (read-only) |
| | MC-DB-7 | `--models`: tables unknown to both scopes | W | inspector |
| | MC-DB-8 | `--models`: database identity and derived advisory-lock key (PostgreSQL; `SKIP` on others) | I | `runtime.advisory_lock_key`; one `SELECT current_database()` |

Stage dependencies: 1 → 2 → 3 (per scope), 4 needs 1 (project) and imports code, 5 needs 1–2. A failed prerequisite makes dependent checks `SKIP` with `"requires MC-…"`.

### 2.4 Output
Human (consistent with `health`/`migrate:status` style):
```
Migration Check
Framework migrations
  [OK]   MC-CHN: 7 revisions, single head 0007_create_notifications_table
  [INFO] MC-CHN-7: not reversible below 0003_hash_plaintext_passwords
Project migrations
  [FAIL] MC-X-1  0002_x.py: down_revision names framework revision … -> use framework_requires
  [SKIP] MC-DB-2 requires MC-CHN
Result: 1 error, 0 warnings  (exit 1)
```
JSON (Q-1):
```json
{"ok": false, "summary": {"errors": 1, "warnings": 0, "info": 3, "skipped": 1},
 "scopes": ["framework", "project"],
 "findings": [{"id": "MC-X-1", "scope": "project", "severity": "error", "message": "...", "fix": "...", "file": "migrations/versions/0002_x.py"}]}
```
`file` is project-relative; message/fix never contain URLs, credentials, absolute paths or driver text. Key set is pinned by a test (stable contract).

### 2.5 Read-only and safety guarantees (all tested)
* Zero write statements (Recorder); SQLite file byte-identical; no lock SQL; no `command.*` import use; no `ScriptDirectory`; revision modules are **not imported** (a module-level side-effect sentinel in a test revision must not fire).
* Works in production, under a read-only role (P10 reserved for 3.6), and with the database stage skipped.
* Phase 3.4 rollback/reset protections untouched: the check only *reports* them (MC-CHN-7); the production framework-rollback block, typed confirmation, expected-current guard and irreversible/requirement pre-flights are not edited.

---

## 3. Files and modules

### 3.1 New
| File | Purpose |
|---|---|
| `cli/services/revision_graph.py` | stdlib-only static revision graph (`parse_revision_file`, `build_graph(directories)` ⇒ ids, parents, heads, cycles, duplicates, errors) |
| `cli/services/migration_validation.py` | `Finding`, `ValidationReport`, `validate(root, scope, *, models, offline)`, per-stage functions, stage dependency/skip logic |
| `cli/commands/migrate_check.py` | thin command: `--scope`, `--models`, `--offline`, `--json`; prints via the report module |
| `tests/phase35_helpers.py`, `tests/test_phase35_{graph,validation,cli,models,regression}.py` | tests (see test plan) |
| `docs/versioning.md` section, `docs/migration-packaging.md` section | docs |
| `STEP_9_PHASE_3_5_REPORT.md`, `docs/phase-3-5/*` | delivery |

### 3.2 Modified (expected)
| File | Change |
|---|---|
| `cli/registry.py` | register `migrate_check:SPEC` after `migrate_reset` |
| `cli/services/migration_preflight.py` | add `operated_tables`, non-raising `collect_collisions` (the existing raising API delegates to it, same messages), `raw_sql_mentions`; **no behaviour change** to existing functions |
| `cli/utils/migration_report.py` | check printer + `report_dict` (JSON), shared severity labels |
| `cli/services/health.py` (**only if Q-5 = yes**) | migration status of both scopes (read-only) |
| `README.md` | fix "`0001`–`0004`", rewrite the Database section for project migrations, command table (`migrate:check`) |
| `docs/versioning.md` | framework additive-migration policy (AD-10) + irreversible-revision note |
| `docs/migration-packaging.md` | `migrate:check`, finding catalogue, CI example, FK-safe contract table (§5.4) |
| `tools/verify_packaging.py` | `migrate:check` steps in the `project-migrations` scenario |
| `tests/test_phase34_cli.py::test_cl10_…` | the "`migrate:check` is not registered" guard flips to "registered" (planned, reported with reason) |

### 3.3 Must not change
Migrations 0001–0007; Phase 3.4 rollback/reset/production logic and runtime guard; lock derivation and settings; ownership rules; FK contract; the existing raising pre-flight APIs' messages and behaviour; `make:migration`, generation, `rollback`, `migrate`.

---

## 4. Implementation sequence and dependencies
| # | Task | Depends on |
|---|---|---|
| T0 | Baseline: full suite (last: 2577 passed / 26 skipped), hashes, packaging counts saved; no source edits until finished | — |
| T1 | Tests first (all new test files), run, record the expected failures | T0 |
| T2 | `revision_graph.py` (static graph, all-errors) | T1 |
| T3 | `migration_preflight` additions: `operated_tables`, `raw_sql_mentions`, non-raising collision collector (existing API delegates; its tests must stay green) | T1 |
| T4 | `migration_validation.py` stages 1–3 (static) | T2, T3 |
| T5 | Stage 5 (database, read-only) incl. requirement and collision findings; `--offline` | T4 |
| T6 | Stage 4 + `--models` extras (imports, ownership, dry-run autogenerate, unknown tables, lock-key diagnostic) | T4, T5 |
| T7 | Report/JSON rendering; `migrate_check.py`; registry | T4–T6 |
| T8 | Docs (README fix, versioning policy, packaging doc, FK contract) | T7 |
| T9 | Additive-policy static test for framework revisions after 0007 (guard; vacuous today) | T2 |
| T10 | Optional: `health` shows both scopes (Q-5) | T4, T5 |
| T11 | Packaging scenario steps | T7 |
| T12 | Full regression, compileall, build, twine, packaging, hash comparison, report, clean ZIP | all |

Parallel after T1: T2 ‖ T3; after T4: T5 ‖ T6.

## 5. Risks and mitigations
| ID | Risk | Mitigation |
|---|---|---|
| R-1 | Static analysis misses dynamic constructs ⇒ false negatives | warnings (MC-X-7/8), never silent pass; the database stage and the runtime still enforce; documented |
| R-2 | False positives block CI (e.g. legitimate `op.execute` mentioning a table name) | raw-SQL heuristic is **warning only**; every error check has positive and negative tests; each message names the rule and fix |
| R-3 | A second chain parser (`revision_graph`) could disagree with Alembic | conformance test: for every fixture the static graph's ids/parents/heads equal Alembic's `ScriptDirectory` (offline comparison), including the installed framework chain |
| R-4 | `--models` imports project code (side effects, shared `Base` pollution) | opt-in; runs in the CLI process only; import errors reported by module name; the default run executes no project code |
| R-5 | A check that needs the database could become a silent skip in CI | unreachable database without `--offline` is an error; `--offline` is explicit and printed in the report header |
| R-6 | Dry-run autogenerate must never write | uses `compare_metadata` on a read-only connection (no `command.revision`); Recorder test; refused/`SKIP` when the project has pending revisions |
| R-7 | Refactoring `run_preflight` into collector + raiser could change Phase 3.4 behaviour | the raising API keeps its messages (pinned by all `test_phase33_*`/`test_phase34_*` tests, run unchanged); refactor is mechanical and last in T3 |
| R-8 | New command changes `list` output and docs; hidden tests pin command lists | grep before implementation; update only with reason (reported) |
| R-9 | Scope creep into 3.6 | no PostgreSQL/PgBouncer execution; PG-only findings (MC-DB-8, P10) are stub-tested and listed as 3.6 gates |
| R-10 | Printing database identity (name) | diagnostic only under `--models`, PostgreSQL only, name not URL; owner to confirm (Q-9) |

## 6. Acceptance criteria
1. `migrate:check` exists, is registered, read-only in every environment, and exits `0/1/2` as specified; warnings never change the exit code.
2. Each finding id of §2.3 has at least one failing-fixture test (exit 1 or the stated severity) and one clean-fixture test; messages contain no secrets/URLs/absolute paths.
3. The default run imports **no revision module and no project code**, takes **no lock**, issues **no write statement**, and leaves a SQLite database byte-identical.
4. Framework and project chains are validated independently; a project file naming a framework revision is an error (MC-X-1) while `framework_requires` is accepted (L-1 preserved).
5. Duplicate ownership, unsupported foreign keys, version-table and directory configuration problems are all reported in one run (all-errors behaviour), with dependent checks `SKIP`ped, not duplicated.
6. `--offline` needs no database and no SQLAlchemy/Alembic import (design goal verified by a subprocess import guard); without it an unreachable database is an error.
7. JSON (if Q-1 approved) has the pinned key set and equals the human result in content.
8. Static graph conforms to Alembic on all fixtures and on the installed framework chain.
9. Regression: all pre-existing tests pass except the one planned flip (`test_cl10`); 0001–0007 hashes identical; Phase 3.4 protections untouched; build/twine/packaging pass; clean ZIP verified; the report states plainly that PostgreSQL and PgBouncer were **not** tested.

## 7. Non-goals
PostgreSQL/PgBouncer execution (3.6); changes to rollback/reset/migrate behaviour; auto-fixing findings; `--fix`; an `--strict` warnings-as-errors flag (deferred, Q-7); `alembic stamp` adoption; changes to revisions 0001–0007; changes to the approved architecture.

## 8. Decisions requested
| ID | Question | Recommendation |
|---|---|---|
| Q-1 | JSON output for `migrate:check` (not specified by the approved design; 3.4 approved JSON for status/history only) | Yes, same family as status/history |
| Q-2 | `--offline` flag; unreachable database without it = error | Yes |
| Q-3 | Default run imports no project code; `--models` opts in (as §5.2) | Confirm |
| Q-4 | Static revision graph (no Alembic `ScriptDirectory`) for chain validation | Yes (safer, all-errors) |
| Q-5 | Include `health` showing both scopes (roadmap §13 lists `health` under 3.5; not in your objectives) | Yes, minimal and read-only |
| Q-6 | Documentation package (README fix, versioning policy, FK contract) in 3.5 | Yes (roadmap) |
| Q-7 | Warnings never fail the command; `--strict` deferred | Yes |
| Q-8 | Pending autogenerate operations under `--models` are an **error** (§7.2 "no pending autogenerate operations") | Yes |
| Q-9 | Print database name and derived lock key under `--models` on PostgreSQL | Confirm (approved in 3.1; name disclosure) |
