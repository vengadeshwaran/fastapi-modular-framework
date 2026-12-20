# STEP 9 – Phase 3.5: Migration Validation & Safety Checks — Test Plan

Status: **PLAN ONLY.** No test has been written or run for Phase 3.5. Companion of `STEP_9_PHASE_3_5_IMPLEMENTATION_PLAN.md` (finding ids `MC-*`, questions `Q-*`).

## 0. Scope, categories and honesty rules
* Categories: **U** unit (pure functions, no DB), **I** integration (real SQLite, in-process Alembic/SQLAlchemy), **C** CLI (Typer `CliRunner` / subprocess), **R** regression (existing suites), **K** packaging (`tools/verify_packaging.py`, built wheel), **G** guard (source-grep / structural).
* **PostgreSQL / PgBouncer rows (section 9) are specifications for Phase 3.6 only. They are NOT run in 3.5 and the Phase 3.5 report must not claim them verified.** The developer's PostgreSQL (127.0.0.1:5432) is never contacted; databases are fresh temporary SQLite files; the unreachable-database test uses `127.0.0.1:1` (nothing listens).
* Order: all new tests are written first and must fail for the right reason before implementation (failing-first log kept). Fixture helpers in `tests/phase35_helpers.py` (project builder reusing the Phase 3.3/3.4 helpers, revision-file writer, `Recorder`, SQLite byte snapshot).
* Common fixture names: *clean* = valid framework + valid project scope (the generated skeleton plus one generated revision); each failing fixture mutates exactly one thing.
* Findings are asserted by **id, severity, scope** and by presence of a non-empty `fix`; message text is asserted only for key phrases and for the *absence* of secrets/URLs/absolute paths.

## 1. Static revision graph (U) — `revision_graph.py`
| ID | Scenario | Expected |
|---|---|---|
| G1 | single linear chain of 3 files | ids in order, one head, no errors |
| G2 | two files with the same `revision` id | `MC-CHN-2` error naming both files |
| G3 | `down_revision` names a non-existent id | `MC-CHN-3` error |
| G4 | two heads (two files share a parent) | `MC-CHN-4` error listing both heads |
| G5 | cycle A→B→A | `MC-CHN-4` cycle error; no hang/recursion error |
| G6 | file with a syntax error | `MC-CHN-1` error for that file; other files still analysed |
| G7 | file without `revision`/`down_revision` assignments | `MC-CHN-1` error |
| G8 | `down_revision` as tuple (merge) / `None` / string / annotated assignment (`revision: str = "x"`) | all parsed correctly; merge reported `MC-CHN-5` info |
| G9 | `__init__.py`, `__pycache__`, non-`.py` files in `versions/` | ignored |
| G10 | **Side-effect sentinel**: revision file whose module body writes a marker file / raises | marker never created, no exception — modules are never imported |
| G11 | **Conformance with Alembic**: for the bundled framework chain and every valid fixture, static ids/parents/heads equal `ScriptDirectory` results | identical |
| G12 | empty `versions/` | zero revisions, no head, reported (framework: error; project: info "no revisions yet") |
| G13 | non-literal `revision = make_id()` | `MC-CHN-1` error (cannot be determined statically) |

## 2. Configuration stage (U/I) — `MC-CFG-*`
| ID | Scenario | Expected |
|---|---|---|
| V1 | clean project | no CFG findings |
| V2 | no `[tool.fastapi-modular.migrations]` at all | project scope not configured: info; framework only checked; exit 0 |
| V3 | `enabled = true` but marker missing | `MC-CFG-1` error, fix mentions the generator; project later stages `SKIP` |
| V4 | marker JSON invalid / wrong `schema` | `MC-CFG-1` |
| V5 | `env.py` first line not `SHIM_HEADER` | `MC-CFG-1` |
| V6 | configured directory missing (A22) | `MC-CFG-1`, exit 1, explicit message |
| V7 | `versions/` missing | `MC-CFG-5` error |
| V8 | `version_table` = `alembic_version` (equals framework) | `MC-CFG-2` error |
| V9 | `version_table` has illegal characters / too long | `MC-CFG-2` error |
| V10 | stored version table differs from generated name after package rename (A23) | `MC-CFG-3` warning; exit 0; stored value still used |
| V11 | `script.py.mako` missing | `MC-CFG-4` warning |
| V12 | several config problems at once | the first (fail-fast) problem reported, dependent checks `SKIP`; framework checks still run |
| V13 | `models_module` missing key | `MC-CFG-1` |
| V14 | legacy `alembic.ini` layout present | `MC-CFG-6` info; no error |

## 3. Cross-scope and ownership, static (U/I)
| ID | Scenario | Expected |
|---|---|---|
| X1 | project revision `down_revision = "0007_…"` (framework id) | `MC-X-1` error; fix says use `framework_requires` |
| X2 | project revision `depends_on` framework id | `MC-X-1` error |
| X3 | `framework_requires = "0004_rbac_refresh_tokens"` | no finding (L-1 preserved: not an edge) |
| X4 | `framework_requires` names unknown id / is not a string | `MC-X-2` error |
| X5 | project revision `create_table("users")` | `MC-X-3` error |
| X6 | project creates `alembic_version` or its own version table | `MC-X-3` error |
| X7 | same table created by a project revision and by the framework chain (duplicate ownership), revision already applied | `MC-X-3` error (not only pending) |
| X8 | project revision `op.add_column("users", …)` | `MC-X-4` error |
| X9 | `op.drop_table("roles")`, `alter_column`, `create_index`, `rename_table("users", …)`, `batch_alter_table("notifications")`, `create_foreign_key(…, "users", …)` as source | each `MC-X-4` error |
| X10 | operations on a project table only | no finding |
| X11 | project revision imports `fastapi_modular_framework.models` / `.services` / `.repositories` (O8) | `MC-X-5` error, each import form (`import`, `from … import`) |
| X12 | import of `fastapi_modular_framework.migrations` or unrelated package | no finding |
| X13 | FK to `users.id` with `ondelete` | none |
| X14 | FK to `users.id` without `ondelete` | `MC-X-6` warning |
| X15 | FK to `jobs`/`failed_jobs`/other framework table | `MC-X-6` error |
| X16 | FK to project table | none |
| X17 | `op.execute("DELETE FROM users")` | `MC-X-7` warning; exit 0 |
| X18 | dynamic table name `create_table(name)` | `MC-X-8` warning (not silent) |
| X19 | project `drop_table` of a **project** table in upgrade | `MC-X-9` info only |
| X20 | Phase 3.4 preflight/rollback functions called with the same fixtures | behaviour and messages unchanged (see R-section) |
| X21 | multiple problems in one fixture (X1+X5+X11) | all three reported in one run, deterministic order |

## 4. Models stage (`--models`) (I)
| ID | Scenario | Expected |
|---|---|---|
| M1 | clean project, `--models` | no findings; project code imported once |
| M2 | **without** `--models`, models module contains a side effect (writes marker) | marker not created — project code not imported by default |
| M3 | models module raises on import | `MC-MOD-1` error with module name; no traceback/secret in output |
| M4 | same table mapped twice | `MC-MOD-2` error |
| M5 | project class maps `users` | `MC-MOD-3` error |
| M6 | model FK to unsupported framework table / missing `ondelete` | `MC-MOD-4` |
| M7 | models module has no tables | `MC-MOD-5` warning |
| M8 | table in DB not mapped by any class | `MC-DB-7` / `MC-MOD-6` warning, listed by name |
| M9 | model added but no revision (pending autogenerate op) | `MC-DB-6` error, fix names `make:migration --autogenerate` |
| M10 | pending autogenerate output never contains `drop_table` and never lists framework tables | asserted |
| M11 | project has pending (unapplied) revisions | `MC-DB-6` `SKIP` with reason |
| M12 | `--models` on SQLite | lock-key diagnostic `SKIP` (not PostgreSQL) |
| M13 | `--models` lock-key diagnostic with a stub PostgreSQL dialect/`current_database()` result | prints name and derived key; **stub only, real PG deferred to 3.6** |
| M14 | database state after `--models` | byte-identical (no `create_all`, no writes) |

## 5. Database stage (I) — read-only
| ID | Scenario | Expected |
|---|---|---|
| D1 | database at head both scopes | no errors; `MC-DB-5` info "0 pending" |
| D2 | fresh empty SQLite | pending counts reported (framework 7, project n); exit 0 |
| D3 | DB `alembic_version` holds an id unknown to the scripts | `MC-DB-2` error, scope named |
| D4 | multiple rows in a version table | `MC-DB-2` error |
| D5 | project applied revision requires a framework revision not yet reached | `MC-DB-3` error |
| D6 | pending project revision whose requirement is unmet by framework state | `MC-DB-3` warning (will be satisfied by `migrate --scope all`?) — exact severity pinned by Q-decision; test asserts the chosen one |
| D7 | pending project revision creates a table that already exists (CF-5) | `MC-DB-4` error |
| D8 | pending project `create_table` collides with a framework table (CF-2) | `MC-DB-4` error |
| D9 | CF-3 (both chains pending, `--scope all`) | error only for `all`; not for `--scope project` |
| D10 | irreversible range | `MC-CHN-7` info "not reversible below 0003…" |
| D11 | unreachable DB (`127.0.0.1:1`), no `--offline` | `MC-DB-1` error, exit 1; message contains no URL, user, password |
| D12 | same with `--offline` | DB stage `SKIP`, header says offline, exit 0 if static checks pass |
| D13 | `--offline` imports | subprocess proves `sqlalchemy` and `alembic` are **not imported** (core-only install path) |
| D14 | **Read-only proof (Recorder)** over D1–D9 and M9 | only `SELECT`/`PRAGMA`; no `INSERT/UPDATE/DELETE/CREATE/DROP/ALTER`, no lock SQL, no `SET` |
| D15 | SQLite file bytes and mtime-independent hash before/after every check | identical |
| D16 | **Never executes migrations**: revision whose `upgrade()`/`downgrade()` raises or writes a marker | not called; also module not imported (G10) |
| D17 | check with a database containing legacy (pre-marker) project tables | unaffected, tables only reported |
| D18 | production environment (`APP_ENV=production`) | check runs, no production refusal |

## 6. CLI (C)
| ID | Scenario | Expected |
|---|---|---|
| CL1 | `migrate:check` registered; appears in `list`; help shows `--scope --models --offline --json` | yes |
| CL2 | clean project | exit 0, "Result: 0 errors" |
| CL3 | any error finding | exit 1 |
| CL4 | warnings only | exit 0 |
| CL5 | invalid `--scope foo` | exit 2, usage message, nothing executed |
| CL6 | `--scope framework` ignores a broken project scope | exit 0; project not loaded |
| CL7 | `--scope project` with project not configured | exit 1 with explicit "project migrations not configured" (A22) |
| CL8 | `--scope all` default when project configured; framework-only when not | per V2 |
| CL9 | JSON (Q-1): `--json` output parses; keys exactly `ok, summary, scopes, findings`; finding keys `id, scope, severity, message, fix` (+`file` optional) | pinned |
| CL10 | JSON equals human result (same ids, counts) | yes |
| CL11 | JSON contains no ANSI codes, no tracebacks, no absolute paths, no URLs | asserted |
| CL12 | JSON on usage error | exit 2, no JSON on stdout |
| CL13 | stdout/stderr separation: JSON only on stdout | yes |
| CL14 | deterministic ordering (run twice, diff) | identical |
| CL15 | redaction: DB URL with credentials in settings, unreachable DB | output contains neither password nor URL |
| CL16 | **Changed existing test** `test_phase34_cli.py::test_cl10_migrate_check_is_not_registered_in_this_phase` | flipped to assert registered; reported as a justified change |
| CL17 | `migrate:status`, `migrate:history`, `rollback`, `migrate:reset`, `migrate` still work as before | covered by R |
| CL18 | if Q-5 approved: `health` shows both scopes read-only; project-scope config error ⇒ health non-zero with explicit message (A22); framework-only projects unchanged | asserted; if Q-5 declined these rows are dropped |
| CL19 | text mentions `--offline` hint when DB unreachable | yes |

## 7. Guards and safety (G)
| ID | Scenario | Expected |
|---|---|---|
| S1 | no session-level advisory lock anywhere (existing guard extended to new modules) | passes |
| S2 | new validation modules contain no `command.upgrade/downgrade/stamp/revision`, no `ScriptDirectory`, no `exec`, no `importlib` of revision files, no `create_all` | grep guard |
| S3 | `migration_validation.py` imports no `sqlalchemy`/`alembic` at module import time (lazy in DB stage) | import-time subprocess check |
| S4 | additive-policy static test for framework revisions after `0007` (none exist) | passes vacuously; negative fixture with `drop_column` is flagged (policy test is self-tested) |
| S5 | migrations 0001–0007 SHA-256 identical to the Phase 3.4 baseline (`docs/phase-3-4/revision_hashes_before.txt`) | identical |
| S6 | check does not write into the project tree (directory snapshot before/after) | identical |
| S7 | no `app` namespace reintroduced | grep guard |
| S8 | messages never contain `postgresql://`, `password`, absolute home paths | asserted over the whole finding catalogue |

## 8. Regression, packaging and release (R / K)
| ID | Scenario | Expected |
|---|---|---|
| R1 | full existing suite (baseline 2577 passed / 26 skipped) | all pass except the one planned flip (CL16); counts reported honestly |
| R2 | Phase 3.2/3.3/3.4 suites unchanged and green, incl. all `run_preflight`/`prepare_rollback` messages | pass |
| R3 | `compileall` | rc 0 |
| R4 | `python -m build`, `twine check` (wheel+sdist) | OK / PASSED |
| R5 | wheel contains `migration_validation.py`, `revision_graph.py`, `migrate_check.py` | yes |
| K1 | `verify_packaging.py` core scenario: `migrate:check --offline` in a core-only install (no SQLAlchemy/Alembic) runs static checks | exit 0 |
| K2 | database/auth scenario: fresh project, `migrate:check` before and after `migrate`, then after adding a bad revision | 0 / 0 / 1 |
| K3 | project-migrations scenario: `--models`, pending autogenerate detected, then fixed | 1 then 0 |
| K4 | cache, scheduler, storage scenarios | unchanged PASS |
| K5 | ZIP: single clean tree, `testzip()` None, `unzip -tq` clean, entry counts reported | verified |
| R6 | docs lint tests (if present) and README assertions: no "`0001`–`0004`", mentions seven revisions and irreversible `0003` | pass |

## 9. PostgreSQL / PgBouncer — **reserved for Phase 3.6, not executed in 3.5**
| ID | Scenario (specification only) | Phase |
|---|---|---|
| P10 | `migrate:check` and `migrate:status` under a read-only role | 3.6 |
| C6f | same through PgBouncer (transaction pooling); check takes no lock and cannot queue behind a migration | 3.6 |
| P-L1 | `--models` database identity/lock-key equals the key used by a real migration | 3.6 |
| P-D1 | reflection/`compare_metadata` against real PostgreSQL types produces no false pending operations | 3.6 |
| P-R1 | `current_revisions` read under pooler | 3.6 |
In 3.5 these exist at most as unconditionally skipped skeleton tests (as in Phase 3.4) and are reported as **NOT TESTED**.

## 10. Traceability
| Objective | Tests |
|---|---|
| 1 `migrate:check` | CL1–CL8, CL14 |
| 2 config validation | V1–V14 |
| 3 independent chains | G1–G13, CL6, X20 |
| 4 cross-scope deps | X1–X4, D5, D6 |
| 5 duplicate ownership | X5–X9, M4, M5, D8 |
| 6 foreign keys | X13–X16, M6 |
| 7 directory / version table | V6–V11, S6 |
| 8 actionable errors | every "fix non-empty" assertion, S8, CL15 |
| 9 JSON | CL9–CL13 (conditional on Q-1) |
| 10 read-only | D14–D18, G10, S2, S6, M2, M14 |
| 3.1 tests | A14 → V*/G*/X*/M9; A22 → V6, CL7, CL18; A23 → V10; O8 → X11; P10/C6f → section 9 |

## 11. Exit criteria
All rows in sections 1–8 pass; section 9 listed as not tested; failing-first log kept in `docs/phase-3-5/`; final logs in `docs/phase-3-5/final/`; report states counts exactly as produced.
