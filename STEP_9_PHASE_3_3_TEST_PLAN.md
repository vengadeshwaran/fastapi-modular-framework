# STEP 9 – Phase 3.3: Project Migration Generator (test plan, revision 2)

**Status: PLAN ONLY – no test was written or run for Phase 3.3.** Companion of `STEP_9_PHASE_3_3_IMPLEMENTATION_PLAN.md` (revision 2; `§` points there).
Alembic integration runs on **SQLite only**; no PostgreSQL, PgBouncer or Docker is used and nothing is claimed about them (they stay the Phase 3.6 gates of the approved Phase 3.1 test plan).
Revision 2 adds: `create:project` skeleton (CP, SI), framework collision pre-flight (CF), explicit mapping to the Phase 3.1 test ids (§12).

## 0. Rules
* Tests are written **first** and shown failing before implementation; baseline (Phase 3.2: 2357 passed, 15 skipped) and post-implementation results are reported separately.
* Fresh interpreter (`subprocess`) for anything that touches the global `Base` (import order, autogenerate, duplicate registration); never leave project models on the shared `Base` of the test process.
* Alembic `fileConfig` disables loggers: in-process Alembic tests use the restoring fixture of `test_phase32_scopes.py`.
* Projects come from the **real generator** (`create:project` in `tmp_path`: `database`, `database,auth`, `queue` (implies database), core-only) plus hand-built edge cases.
* **Framework `0008` fixture:** a test-only extra version directory whose `0008_*.py` has `down_revision = "0007_create_notifications_table"` and creates a named table; supplied through a test `Config` (`version_locations`), never by editing the package.
* **DDL recorder:** a SQLAlchemy engine event listener that records every statement; "before any DDL" means the recorded list contains no `CREATE/ALTER/DROP`, no `INSERT/UPDATE/DELETE` on a version table, and no version-table creation.
* Secrets: `DATABASE_URL` in tests is SQLite, or contains a sentinel password that must never appear in any output.
* Revision files 0001–0007: the hash test of `test_phase32_env_compat.py` and `test_project_requirements.py` stays and must pass unchanged.

Ids: **CP** create:project, **SI** shared initializer, **I** first-make initialisation, **P** pyproject preservation, **F** foreign directory, **CF** collision pre-flight, **M** models, **O** ownership/autogenerate, **G** generation/naming, **L** lifecycle, **E** errors, **C** compatibility, **K** packaging.

## 1. `create:project` skeleton (§2.4)
| Id | Case | Expected |
|---|---|---|
| CP1 | `create:project Blog --modules database` | tree contains `migrations/{.fastapi-modular-migrations,env.py,script.py.mako,versions/.gitkeep,README.md}`; `pyproject.toml` has `[tool.fastapi-modular.migrations]` with `enabled=true`, `directory="migrations"`, stored `version_table`, `models_module="<package>.models"` |
| CP2 | `--modules database,auth` | same skeleton once (no duplicates) |
| CP3 | `--modules queue` (implies `database`) | skeleton present (resolved module list decides) |
| CP4 | `--modules` core-only (no `database`) and the default core project | **no `migrations/` directory and no migrations table**; `pyproject.toml` has only `[tool.fastapi-modular] package` |
| CP5 | The generated project is immediately valid | `load_project_scope(root)` returns a project scope; marker `{"schema":1,"package":…}`; `env.py` first line equals `SHIM_HEADER`; `script.py.mako` byte-identical to the packaged one |
| CP6 | Stored version table | equals `generate_version_table_name(package)`; long package names (> 47 chars) give ≤ 63 chars with the 8-hex hash suffix; value in `pyproject.toml`, never recomputed after a package rename (U16, A23) |
| CP7 | No `alembic.ini`, no framework revision source copied | asserted (A3) |
| CP8 | Rest of the output unchanged | for core-only: whole tree byte-identical to the Phase 3.2 generator output (golden hash of file list + contents); for database projects only the new paths, `pyproject.toml` (appended table), README/summary/`models/__init__.py` wording differ |
| CP9 | Staging/atomicity | a template error in a skeleton template leaves **no** target directory (existing guarantee extended); `--force` behaviour unchanged |
| CP10 | The new project works end to end | `make:migration first --empty` creates a revision without initialising anything (row 2); on a fresh SQLite database: `migrate --scope framework`, then `make:model Post` + `make:migration create_posts` + `migrate` succeed (framework head is required before `make:migration`) |
| CP11 | Skeleton file set | exactly the set of `skeleton_files(package)`; no stray files; all paths relative; no absolute path or secret inside any generated file |
| CP12 | README/summary text | database summary documents project migrations; no remaining statement that project migrations are unsupported |

## 2. Shared initializer parity (§2.1)
| Id | Case | Expected |
|---|---|---|
| SI1 | Same package: files from `create:project` vs files written by first `make:migration` on a project generated **without** the skeleton (simulated pre-3.3 project) | byte-identical for every skeleton file |
| SI2 | The `pyproject` table text from both paths | identical modulo the existing file's newline style; parses to the same dictionary |
| SI3 | `validate()` | accepts both outputs; rejects mutated skeletons (missing marker, wrong package, foreign `env.py`, missing `versions/`) with the loader's messages |
| SI4 | `version_table` generated exactly once (call count = 1 per initialisation) and stored; loading never calls the generator |
| SI5 | `skeleton_files` / `pyproject_table` are pure (no filesystem, no database, no SQLAlchemy import) | import-time and call-time assertions |
| SI6 | Only one implementation | static test: the strings `SHIM_HEADER`, the marker JSON and the table keys are produced only inside `project_migration_skeleton.py` (no copy in `generators/project.py` or `make_migration.py`) |
| SI7 | Decision table (`decide`) | all eight rows of §2.2 return the specified plan (parametrised) |
| SI8 | Package validation | invalid/legacy package names refused identically by both callers |

## 3. First `make:migration` in an existing project (§2.2–2.3)
| Id | Case | Expected |
|---|---|---|
| I1 | Pre-3.3 generated project (no skeleton), `make:migration create_posts --empty` | creates the skeleton + revision; prints created paths; `load_project_scope` valid |
| I2 | Second run | no skeleton change (row 2), no second table appended |
| I3 | Skeleton content parity | = SI1 |
| I4 | No `alembic.ini` created; checkout's `alembic.ini` untouched |
| I5 | Messages | project-relative paths only; no absolute path, URL, password |
| I6 | Core-only project | `make:migration` not registered (module off) – unchanged |
| I7 | Two concurrent first runs | exactly one initialises; the other exits non-zero without a partial tree |
| I8 | Failure before a revision exists (forced error in step 5–11) | new `migrations/` removed, `pyproject.toml` bytes restored, "nothing was changed" |
| I9 | Failure after a revision exists | skeleton kept |

## 4. `pyproject.toml` and file preservation (§2.3)
| Id | Case | Expected |
|---|---|---|
| P1 | Existing file with comments, ordering, extra tables, odd spacing | every original byte unchanged; only the new table appended (byte-prefix comparison) |
| P2 | No trailing newline | exactly one newline added before the table |
| P3 | CRLF file | appended text uses CRLF; original bytes unchanged |
| P4 | Unicode content | preserved |
| P5 | `pyproject.toml` missing / unparsable / no `[tool.fastapi-modular] package` | refuse, **nothing written** (A24) |
| P6 | Existing migrations table with `enabled=false` | refuse; bytes identical |
| P7 | Existing configuration with different values / unknown keys | loader error surfaced; no re-initialisation, no write (A24) |
| P8 | Write failure while replacing (read-only file, simulated `OSError`) | `migrations/` removed, original bytes intact |
| P9 | Result re-parses with `tomllib` and passes the loader | for P1–P4 |
| P10 | All other project files (README, `.env`, `manage.py`, other tables, `models/`) | whole-tree hash comparison before/after: only the new paths and the appended table differ |

## 5. Foreign directory protection (§2.2 rows 5–7)
| Id | Case | Expected |
|---|---|---|
| F1 | Existing `migrations/` with a user's own Alembic env | refuse, tree hash unchanged, exit ≠ 0 (A21, X7) |
| F2 | Existing empty `migrations/` | refuse |
| F3 | `migrations` is a file / symlink (inside and outside the root) | refuse |
| F4 | Marker present, no configuration | refuse (marker never activates) |
| F5 | Configuration enabled, directory missing | `ScopeConfigurationError`, no re-initialisation (A22, X6, W8) |
| F6 | Configuration enabled, `env.py` replaced by foreign code | refused; the foreign file is **not executed** (side-effect file must not appear) |
| F7 | Marker/configuration package mismatch | error |
| F8 | Project with its own `alembic.ini` and no project configuration | legacy path unchanged (row 1) |
| F9 | `directory` outside the root / `..` / absolute | loader error |
| F10 | `create:project` target that already exists | existing refusal unchanged; never merges into an existing tree |

## 6. Framework collision pre-flight (§4; Arch §3.4; AD-3)
Uses the `0008` fixture and the DDL recorder. Every refusal asserts: exit ≠ 0, message names table + revision (+ kind), both version tables and all tables unchanged, **zero DDL recorded**, no URL/password in output.

| Id | Case | Expected |
|---|---|---|
| CF1 | Database built outside migrations: framework table `users` exists, no `alembic_version`; `migrate` | CF-1 refusal listing the pending revision that would create it; no DDL (today: late "already exists") |
| CF2 | Database at 0007 with a **foreign table** `orders`; `0008` fixture creates `orders` | refusal before DDL; `0008` not applied (P20, X9, F3) |
| CF3 | Same with a **project-owned** table `orders` (created earlier by a project revision) | refusal before DDL; message says the name collides with a pending framework revision |
| CF4 | `0008` creates a name that does **not** exist | passes; `migrate` applies `0008` (F1) |
| CF5 | Pending revisions between positions: database at 0003, tables `roles` exists (created by 0004) | refusal naming 0004 |
| CF6 | Table created by an **already applied** framework revision exists (normal) | no collision (only pending revisions count) |
| CF7 | Project pending revision creates a reserved framework name (`users`, `notifications`, any of the nine) | CF-2 refusal before DDL, independent of DB content (U8) |
| CF8 | Project pending revision creates `alembic_version` / its own version table | CF-2 refusal |
| CF9 | `migrate` (scope all): pending project revision creates `orders` and pending `0008` also creates `orders` | CF-3 refusal **before the framework step runs** (framework version table unchanged) |
| CF10 | `rename_table(old, "users")` in a pending revision | detected as created name |
| CF11 | Names in comments/strings/`downgrade()` only | not flagged (U8) |
| CF12 | Dynamic table name (`op.create_table(name_var, …)`) in a project revision | warning printed, not a silent pass; in a framework revision the registry cross-check test fails the build (U7) |
| CF13 | `--scope framework` | only CF-1; `--scope project` only CF-2 and the requirement check; `--scope all` all three. CF-3 is evaluated **only** for `--scope all` (Q-1): with `--scope framework` or `--scope project` run on their own, a cross-scope duplicate is not looked for in the other scope's pending revisions (asserted by recorder) |
| CF14 | `make:migration` with a model named like a reserved/pending-framework table | refused before writing a revision (CF-4, O4, U4) |
| CF15 | Pre-flight is read-only | recorder shows only catalog/`SELECT` statements; database file hash unchanged on refusal |
| CF16 | Runs outside the migration transaction/lock | no `pg_advisory_xact_lock` emitted by the pre-flight (stub dialect assertion) |
| CF17 | Framework checkout (`alembic.ini`) and project with own `alembic.ini` | pre-flight applies (Arch §11); output of a non-colliding `migrate` identical to baseline |
| CF18 | Existing ownership protections not weakened | `test_phase32_ownership.py` (classification, pinned set, reserved registry, FK contract, filter, drop hook) passes **unmodified** |
| CF19 | Reserved registry vs chain | regenerated from AST of the installed chain equals `RESERVED_FRAMEWORK_TABLES` (U7) and CF-4 uses the union with the fixture `0008` |
| CF20 | Race (table created by another connection between pre-flight and DDL) on SQLite | upgrade fails with the redacted error; documented as R-10; not claimed atomic on SQLite |

## 7. Project model discovery and `make:model` (§5; OD-B)
| Id | Case | Expected |
|---|---|---|
| M1 | `make:model Post` then `make:migration create_posts`, **no manual import** | revision creates `posts` |
| M2 | Scaffold `models/__init__.py` with the marker: `make:model Post` | import line appended once; `make:model Post --force` again does not duplicate it (OD-B) |
| M3 | `models/__init__.py` without the marker (user-edited) | file byte-identical; note printed (OD-B) |
| M3b | No `models/__init__.py` at all | not created by this step |
| M4 | Model in a nested subpackage (`models/blog/post.py`) | discovered |
| M5 | Module starting with `_`, helper modules | skipped / harmless |
| M6 | Model module with an import/syntax error | error naming the module only; no traceback; no revision |
| M7 | Generated model file | existing conventions unchanged (generator tests pass unmodified) |
| M8 | Import order (subprocess permutations: project before/after/interleaved with the four framework model packages) | identical classification; framework set = the pinned nine (U2, U14, U15) |
| M9 | Same module imported under two names | `OwnershipError` naming table and module |
| M10 | Two project classes, one `__tablename__` | actionable error |
| M11 | Project model named like a framework table | reserved-name error with the creating revision (U4) |
| M12 | Lazy imports | after importing the CLI entry point, `fastapi_modular_framework.models`, `.queue.models`, `.scheduler.models`, `.notifications.models` are **not** in `sys.modules` |
| M13 | `make:crud` | files unchanged, note updated, no migration side effects |

## 8. Autogenerate ownership and safety (Phase 3.2 rules end to end)
| Id | Case | Expected |
|---|---|---|
| O1 | Model with FK to `users.id` (`ondelete` set) | `create_table` + `ForeignKeyConstraint(['author_id'], ['users.id'], …)`; `framework_requires = "0001_create_users"` (A7) |
| O2 | FK to `roles.id` | requires `0004_rbac_refresh_tokens` |
| O3 | FK to an unsupported target (`notifications.id`, `users.email`) | fails before writing; names source/target (U20/U21) |
| O4 | FK to `users.id` without `ondelete` | refused with the explicit-`ondelete` message |
| O5 | DB with all framework tables, both version tables and an unknown table | revision mentions none of them; no `drop_*` for them (A5, O6, U3) |
| O6 | Model removed after a revision created its table | no `drop_table` in `upgrade()` (A6, A17, O7) |
| O7 | Column/index/constraint changes on a project table | emitted; framework tables never touched |
| O8 | `downgrade()` of the revision creating `posts` | drops exactly `posts` (owner decision) |
| O9 | AST net: forged revision body with an upgrade `drop_table`, a framework table, a version table, or a framework-model import | validator rejects, file deleted (U8, O8) |
| O10 | Zero project tables | refuse unless `--empty` |
| O11 | Pending project revisions | refuse |
| O12 | Framework scope behind head | refuse with the exact command |
| O13 | Multiple project heads | refuse; names heads (A10) |

## 9. Empty migration, naming, duplicates (OD-C, OD-E)
| Id | Case | Expected |
|---|---|---|
| G1 | `--empty` | empty `upgrade()`/`downgrade()`; works with no database reachable |
| G2 | `--empty` in a project without skeleton | initialises, then creates |
| G3 | Same message twice | second refused naming the existing revision; no file written (**OD-E**) |
| G4 | Messages that slug identically (case/spacing) | refused (**OD-E**) |
| G5 | Invalid messages (empty, 101 chars, `../x`, shell metacharacters) | existing validation errors |
| G6 | Revision-id collision (monkeypatched id repeats) | retries ≤ 5, then fails cleanly |
| G7 | Target file appears concurrently | atomic `x`-mode write refuses; nothing overwritten |
| G8 | File name | `YYYY_MM_DD_<rev>_<slug>.py` inside `<directory>/versions/` only |
| G9 | Two revisions in sequence | linear chain |
| G10 | **OD-C:** empty project version table + project tables already in the database | autogenerate refused with the documented procedures; `--empty` still works; no `stamp` command exists |
| G11 | **OD-C:** same database but project history present (applied revision) | normal autogenerate |

## 10. Lifecycle (§6)
| Id | Case | Expected |
|---|---|---|
| L1 | Fresh DB: `migrate` (all) | framework 0001→0007, then project; independent version tables (A8) |
| L2 | `migrate --scope project` before framework migrated | refused by the requirement check (A9) |
| L3 | `migrate --scope framework` | project history untouched |
| L4 | Add a second revision, `migrate` | only the new revision applies |
| L5 | No project scope configured | `migrate` output identical to baseline (golden text), except CF-1 reporting earlier when it fires (A1) |
| L6 | `migrate:status`/`migrate:history` per scope and `all` | one section per scope, counts correct, unknown revisions flagged, read-only (database hash unchanged; A13) |
| L7 | Framework success, project failure (invalid project revision) | framework stays upgraded, project table unchanged, explanatory message, exit ≠ 0 (X1 on SQLite) |
| L8 | `framework_requires` newer than the framework version | refused before DDL |
| L9 | Failed autogenerate (model import error, bad FK, DB unreachable) | no revision; new skeleton removed on the existing-project path; bytes restored |
| L10 | Missing driver (simulated) | existing safe message, no traceback |
| L11 | `create:project` project, first `migrate` | framework then project, no collision |
| L12 | Rollback, `migrate:reset`, `migrate:check`, `health` | **unchanged** (regression only); no new semantics tested (A1, A11/A12/A14 stay Phase 3.4/3.5) |

## 11. Errors, compatibility, packaging
| Id | Case | Expected |
|---|---|---|
| E1 | Every failing path above | exit ≠ 0, `CLIError` text only, no traceback |
| E2 | `DATABASE_URL` with a sentinel password/host | never in stdout/stderr/log (U12) |
| E3 | Paths in messages | project-relative |
| E4 | SQLAlchemy errors | class names only |
| E5 | Lock timeout during autogenerate (stub 55P03) | safe `MigrationLockTimeoutError`, nothing written |
| C1 | Revisions 0001–0007 | hashes, ids, parents unchanged (A2) |
| C2 | Phase 3.2 suites | pass unmodified (only the notice test is replaced, reported) |
| C3 | Framework checkout (`alembic.ini`): `make:migration`, `migrate` | same files/outputs as baseline |
| C4 | Project with its own `alembic.ini` | unchanged |
| C5 | Existing generated projects (pre-3.3) | `migrate`, `migrate:status`, `health`, `check --deploy` identical without project configuration (DC1) |
| C6 | Optional modules / extras | commands of disabled modules not imported; extras unchanged |
| C7 | Ownership | pinned nine, reserved registry, FK contract tests unchanged (= CF18) |
| C8 | Untouched commands' help text and exit codes | unchanged |
| K1 | `compileall src tests tools` | pass |
| K2 | `python -m build`, `twine check dist/*` | pass; wheel contains `project_migration_skeleton.py`, `migration_preflight.py`, `migrations/requirements.py` and the `project_migrations` templates (W4) |
| K3 | `tools/verify_packaging.py` existing scenarios (core, database-auth, cache, scheduler, storage) | all PASS; **core scenario asserts no `migrations/`**, database-auth scenario asserts the skeleton |
| K4 | New scenario on a **fresh SQLite database** (new file per run, `DATABASE_URL` pointing at it; the framework version table is at the packaged head before `make:migration`, as plan §3.2 step 6 requires): clean venv + installed wheel → `create:project` (database,auth) → skeleton present → **`python manage.py migrate --scope framework`** (asserts `alembic_version` at the packaged head `0007_create_notifications_table`, project version table absent) → `make:model Post` → `make:migration create_posts` → `migrate` (applies only the project revision; asserts the project version table and `posts`) → `migrate:status` → `migrate:history` | every step exits 0 in this exact order; the complete sequence is validated (version-table contents after each step, `posts` present, `alembic_version` unchanged by the project step); no `app/`; no checkout path leakage; site-packages tree hash unchanged (W1, W2, A4) |
| K5 | Pre-3.3-style project (skeleton deleted) in the clean venv, fresh SQLite database, `migrate --scope framework` first → first `make:migration` initialises | succeeds |
| K6 | ZIP rules | no `dist/`, `build/`, `.whl`, `.egg-info`, `.pyc`, `.env`, nested `.zip`; counts verified with `zipfile` and `unzip -Z1` |

## 12. Mapping to the approved Phase 3.1 test plan
| Phase 3.1 test | Covered in 3.3 by | Notes |
|---|---|---|
| U1 pinned set; U2/U14/U15 classification | M8, CF18 | reused from Phase 3.2 |
| U3 `include_object` truth table | O5, O6 | end to end via the command |
| U4 reserved name reported before files written | M11, CF14 | |
| U5/U16 version-table validation and stability | CP6, SI4, I-tests | |
| U6/U7 requirement parsing and map = chain | O1, O2, L8, CF19 | |
| U8 AST scan of project revisions | CF7, CF8, CF11, O9 | |
| U9, U17 scope/marker matrix | F1–F9, SI7 | |
| U12 redaction | E1–E4 | |
| U13 CLI parsing (`--scope`) | L1–L6 | only the three commands touched in 3.3 |
| U20/U21 FK contract | O1–O4 | contract unchanged from 3.2 |
| U10, U18, U19, U22 | – | rollback/irreversible/policy/docs: later phases |
| A1 regression | L5, L12, C3–C5 | |
| A2 hashes | C1 | |
| A3 generated structure (database yes / core-only none) | CP1–CP5, CP7, CP8 | |
| A4 writes only into the project | K4, I4 | |
| A5, A6, A17, O6, O7 autogenerate safety | O5–O9 | |
| A7 FK + `framework_requires`; A9 ordering/requirement | O1, L2 | |
| A8 independent version tables | L1 | |
| A10 two heads | O13 | |
| A13 status/history read-only | L6 | |
| A21 foreign directory; A22 configured-but-missing | F1–F6 | |
| A23 stable naming | CP6 | `migrate:check` part deferred |
| A24 first `make:migration` initialises, byte-preserving | I1–I9, P1–P10 | |
| F1/F3 simulated `0008` | CF2–CF5 | |
| P20 / X9 collision pre-flight (PostgreSQL) | CF2, CF3, CF9 on **SQLite**; PostgreSQL variant stays a Phase 3.6 gate | no PostgreSQL claim |
| O1–O5, O8 ownership tests | M8–M11, O-tests | property test O1 of 3.1 stays Phase 3.6 |
| W1–W4, W8 wheel tests | K3, K4, F5 | W5–W7 (sdist, Python matrix, PostgreSQL) later |
| A11, A12, A14, A18–A20, H1, P-series PostgreSQL, C6 PgBouncer | – | out of Phase 3.3 scope |

## 13. Execution and reporting
Order: new tests (fail) → implement per plan §7 → `tests/test_phase33_*.py` → existing migration/CLI/project/packaging tests → full suite → `compileall`/`build`/`twine`/`verify_packaging.py` → hash comparison → ZIP. The report separates baseline from post-implementation results, lists passed/failed/skipped per command, lists every changed existing test with the reason, and states that PostgreSQL and PgBouncer were not exercised.

## 14. Coverage map: risks → tests
R-1 P1–P10; R-2 F1–F10, I7; R-3 O5–O9; R-4 M5, M6; R-5 G10, G11; R-6 E5; R-7 G3–G7; R-8 C3–C8, L5; R-9 stated in report; R-10 CF20; R-11 CF12, CF19; R-12 L5, CF1 (existing tests grepped first); R-13 CP8, CP9; R-14 SI1–SI6.
