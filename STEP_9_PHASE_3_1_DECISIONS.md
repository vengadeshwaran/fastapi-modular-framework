# STEP 9 – Phase 3.1: Decisions, risks and open questions (revision 3)

**Status: FINAL OWNER APPROVAL RECEIVED – the Phase 3.1 architecture is fully approved: AD-1…AD-12 approved, the former open questions U-1…U-8 are resolved (OD-1…OD-8).
Implementation is proceeding phase by phase (Phase 3.2 first; see `STEP_9_PHASE_3_2_REPORT.md`); no technical decision was changed by the approval.**
This file is the single source of truth for approvals. Companion files: `STEP_9_PHASE_3_1_ARCHITECTURE.md` (revision 3),
`STEP_9_PHASE_3_1_TEST_PLAN.md` (revision 3), `STEP_9_PHASE_3_1_ARCHITECTURE_REVIEW.md` (review record, unchanged except a status note).
§ references point into the architecture document.

ID conventions (unambiguous across the documents): **AD-n** approved decision · **OD-n** owner-resolved decision (former U-n) ·
**DF-n** deferred decision · **RK-n** risk resolved/mitigated by design · **NR-n** risk not resolvable by design alone ·
**IP-n** implementation precondition · **FA-n** point for final-approval attention. Test IDs (`U1`, `A6`, `P7`, `C6a`, …) have no hyphen.

## 1. Decision summary

### 1.1 Approved decisions

| ID | Decision | Applied in | Tests |
|---|---|---|---|
| AD-1 | Option C: two independent Alembic environments, two independent version tables; framework history unchanged; project history starts independently | Arch §2 | A2, A8, V1 |
| AD-2 | Stable project-specific version-table name, generated once, stored explicitly in project configuration, never derived at runtime | Arch §4.1–4.2 | U5, U16, A23 |
| AD-3 | No mandatory project table prefix; reserved framework table list; collision checks before migrations | Arch §3.4 | U1, U8, F3, P20, X9 |
| AD-4 | CLI: `--scope all\|framework\|project`, `migrate:check`; no aliases for now | Arch §5.2 | U13, A14 |
| AD-5 | `rollback` defaults to project scope when configured; scope and target shown before confirmation; framework rollback blocked in production; project rollback in production needs explicit confirmation | Arch §5.3 | A19, A20, R5 |
| AD-6 | Project scope only via explicit framework-owned marker plus configuration; arbitrary `migrations/` never activated; configured-but-missing is an error | Arch §4.3 | U17, A21, A22, X6, X7, W8 |
| AD-7 | `pg_advisory_xact_lock` inside the migration transaction with `SET LOCAL lock_timeout`; no session-level advisory locks; one transaction per scope upgrade | Arch §6 | P7, P11–P13, P17–P19, V2, C6a–C6f |
| AD-8 | Keep the shared `Base`; classify framework models by mapped-class module; pinned table-set test; classification independent of import order | Arch §3.1 | U1, U2, U14, U15 |
| AD-9 | Autogenerate excludes both version tables, never generates `drop_table`, changes only project-owned tables; table deletion needs a manually reviewed migration | Arch §3.3 | A5, A6, A17, O6, O7 |
| AD-10 | Framework migrations additive within a major version; supported FK targets documented with a compatibility policy; project data migrations must not import framework application models or services | Arch §5.4, §8 | U19, U20, U21, F5, F6, O8 |
| AD-11 | Revisions 0001–0007 untouched (ids, parents, hashes); `migrate:reset` documentation corrected for irreversible `0003` | Arch §9 | A2, A12, P15 |
| AD-12 | Test plan contains every scenario of the review; A6/O7 contradiction resolved; transaction-scoped locking tested; real PostgreSQL tests; real PgBouncer transaction-pooling tests as mandatory gate; versions and executed counts reported | Test plan §0, §3, §4 | all gates |

### 1.2 Owner-resolved decisions (final answers; formerly open questions U-1…U-8)

| ID | Former | Owner's answer | How it is applied | Reversible? |
|---|---|---|---|---|
| OD-1 | U-1 | **YES** – a backward-compatible edit of the bundled `migrations/env.py` is allowed. Revision files 0001–0007 must not be modified. | Arch §6 (shared helper `migrations/runtime.py`; `env.py` calls it); test V1 proves identical schema and DDL without options; revision hashes pinned (A2) | yes (the helper can be reverted; no data effect) |
| OD-2 | U-2 | **YES** – PgBouncer tests run in an **isolated, disposable Docker container**. No host-level package installation; the existing PostgreSQL service is neither modified nor connected to. | Test plan §0 (infrastructure rules), §4 (C6a–C6f); preconditions IP-1…IP-3 | yes |
| OD-3 | U-3 | **YES** – the first `make:migration` may create the skeleton and append only the required TOML table, preserving every other `pyproject.toml` byte; refuses foreign directories and conflicting configuration. | Arch §5.1 | yes (delete the skeleton and the appended table before any revision exists) |
| OD-4 | U-4 | **YES** – production project rollback requires a typed target-revision confirmation, or `--yes --confirm-revision <target-id>`; `--yes` alone must fail. | Arch §5.3; tests A19, R5 | yes |
| OD-5 | U-5 | **YES** – `alembic_version_<package>`, stable hash suffix for long names, generated value stored once in project configuration. | Arch §4.1–4.2; tests U5, U16, A23 | after release: one-way in practice (renaming a version table in user databases is manual) |
| OD-6 | U-6 | **APPROVED WITH A DOCUMENTATION CORRECTION** – list every intended stable primary-key target explicitly, verify each against migrations and models, and claim stability only where a compatibility policy exists. | Arch §5.4 (verified table): supported targets are **`users.id` and `roles.id` only**; `user_roles.id` and `scheduler_locks.key` (and all other primary keys) are explicitly **not** supported, each with the verified reason; tests U20, U21 | yes (a column can be promoted later with policy + test + owner decision; demoting a promised column would be breaking) |
| OD-7 | U-7 | **YES** – `migrate:reset` pre-flights and refuses a framework/all reset at or beyond irreversible `0003` **before changing either scope**. | Arch §5.2 `migrate:reset`; tests A12, A18, P15 | yes |
| OD-8 | U-8 | **APPROVED WITH A CHANGE** – one advisory lock key for both scopes and all instances sharing a database, **derived from a stable database identity plus the framework lock namespace**; different databases must not block each other; document the 64-bit collision consideration. | Arch §6.1 (`key = signed-int64(sha256("fastapi-modular-framework:migrations:v1:" + current_database())[:8])`, identity taken from the server); tests U11, P7, P21, P22 | key derivation is a framework contract once released (changing it would allow two migrators with different keys concurrently); before release: yes |

### 1.3 Original questions Q1–Q11 and review extras: resolution

| Original | Resolution |
|---|---|
| Q1 Architecture | AD-1 |
| Q2 Version-table name | AD-2, OD-5 |
| Q3 Table prefix | AD-3 (no mandatory prefix); prefix for **future framework tables** not adopted → DF-1 |
| Q4 CLI surface | AD-4 |
| Q5 `rollback` default | AD-5 |
| Q6 Production framework rollback | AD-5 (blocked completely) |
| Q7 Existing projects / skeleton | AD-6, OD-3 |
| Q8 Transactions | AD-7 |
| Q9 PostgreSQL gate | AD-12, OD-2 |
| Q10 README correction | AD-11 (scheduled in Phase 3.5) |
| Q11 License | not part of Phase 3.x → DF-2 |
| Q-A `env.py` | OD-1 |
| Q-B Lock mechanism | AD-7, OD-8 |
| Q-C Compatibility policy | AD-10, OD-6 |
| Q-D Never `drop_table` | AD-9 |
| Q-E Scope detection | AD-6 |

### 1.4 Deferred decisions (not needed for this design)

| ID | Decision | Decide when | Default meanwhile |
|---|---|---|---|
| DF-1 | Reserved naming prefix for **future** framework tables (proposal `fmf_`) | before the first new framework table (a revision after 0007) is designed | no prefix promised; reserved list + pre-flight protect projects |
| DF-2 | License | before any publication | none; nothing is published |
| DF-3 | `naming_convention` on the shared `Base.metadata` | Phase 3.3 testing | documented project-side recipe only |
| DF-4 | Exact defaults of `MIGRATION_LOCK_TIMEOUT` (60 s) and `MIGRATION_DDL_LOCK_TIMEOUT` (10 s) | after P7/P12/P13 measurements | provisional values in the architecture |
| DF-5 | SQLite concurrency strategy | after dedicated SQLite concurrency tests | documented best effort, no lock |
| DF-6 | Optional per-migration transactions for the project scope | after real usage | not offered |
| DF-7 | PgBouncer/psycopg 3 prepared-statement handling | after C6c | tested; documented requirement |
| DF-8 | `migrate:framework` / `migrate:project` aliases | after user feedback | not added (AD-4) |
| DF-9 | MySQL/MariaDB locking statement | when those dialects are supported | documented as unsupported for concurrent runs |
| DF-10 | Promote further framework columns (for example `refresh_tokens.id`, `scheduler_locks.key`, `user_roles.id`) to supported FK targets | only on a concrete need, with a compatibility policy and a U20 test | not supported (OD-6) |

### 1.5 Remaining unresolved questions

**None.** All open questions of the previous revision are resolved (OD-1…OD-8). The items below are not questions; they are implementation
preconditions and points the owner should look at when giving final approval.

**Implementation preconditions (needed before the relevant phase starts, none done now):**
| ID | Precondition |
|---|---|
| IP-1 | A working Docker daemon is available to the user running the gates. (`docker` exists on this machine; the daemon was **not** contacted: nothing was run in this phase, as instructed.) |
| IP-2 | The container images for PostgreSQL and PgBouncer (name, exact tag/digest) are named in the Phase 3.6 plan **before** anything is pulled; pulling an image is a download and needs explicit permission at that time. No host packages are installed. |
| IP-3 | Test containers are disposable and isolated (Test plan §0): own Docker network, ports bound to `127.0.0.1` on random free ports, names/labels prefixed `fmf_test_`, no host mounts, removed by id after the run, never the host network, never port 5432. |

**Points for final-approval attention:**
| ID | Point |
|---|---|
| FA-1 | OD-6 deliberately narrows the supported FK targets to `users.id` and `roles.id`; the other primary keys are rows with a short lifecycle (verified in the code) and carry no promise. Projects referencing `users`/`roles` must set `ondelete` explicitly because the framework hard-deletes users. |
| FA-2 | OD-7 turns a mid-run failure of `migrate:reset` into an up-front refusal (same non-zero exit). |
| FA-3 | The lock key depends on `current_database()` (server-reported name); renaming a database is not supported during a migration. |
| FA-4 | `env.py` is edited (OD-1) – its backward compatibility is guaranteed only by test V1 and the unchanged revision hashes (A2). |

## 2. Risk register

### 2.1 Risks resolved or mitigated by the design
| ID | Risk | Mitigation (where) |
|---|---|---|
| RK-1 | Accidental `DROP TABLE` (framework, foreign or version tables) | ownership filter, both version tables excluded, never generate `drop_table` (Arch §3.3; O1–O7) |
| RK-2 | Ownership misclassification by import order | mapped-class module classification + pinned set (Arch §3.1; U14, U15) |
| RK-3 | Concurrent migrations / duplicate-table failures | transaction-scoped, database-scoped advisory lock (Arch §6, §6.1; P11, C6a) |
| RK-4 | Session-lock leak through PgBouncer | session locks forbidden; regression test C6b |
| RK-5 | Foreign `migrations/` directory activated or project scope silently skipped | marker + configuration; configured-but-missing = error (Arch §4.3; A21, A22, W8) |
| RK-6 | Wrong or colliding project version table | explicit generated name, validation (Arch §4.1; U5, U16, X10) |
| RK-7 | Framework rollback destroying auth data | blocked in production; requirement and irreversible pre-flight elsewhere (Arch §5.3) |
| RK-8 | Project data lost by a failing `migrate:reset` | pre-flight refuses before any scope changes (Arch §5.2; A12, P15) |
| RK-9 | Reserved-name collision | reserved list + pre-flight (Arch §3.4; F3, P20) |
| RK-10 | Framework evolution breaking existing projects | additive policy, narrow FK contract, no framework model imports in project revisions (Arch §5.4, §8) |
| RK-11 | DDL blocking production or waiting forever | `SET LOCAL lock_timeout` for advisory wait and DDL (Arch §6; P12, P13) |
| RK-12 | Different databases or schemas needlessly serialised, or two instances using different keys for one database | database-scoped key from the server-reported name, same for both scopes (Arch §6.1; P21, P22) |
| RK-13 | Project FK onto a short-lived framework row | only `users.id` and `roles.id` supported; contract tested (Arch §5.4; U20, U21) |

### 2.2 Risks that **cannot be resolved by design alone**
| ID | Risk | Why | What reduces it |
|---|---|---|---|
| NR-1 | **PgBouncer and Docker behaviour is unverified** in this environment: nothing was run (as instructed). The transaction-lock design rests on PostgreSQL semantics verified in the review (E10–E12) but not yet run through a pooler. | needs the real binaries in a container and the mandatory gate | gate tests C6a–C6f in a disposable container (IP-1…IP-3); acceptance only when they pass |
| NR-2 | **Non-transactional DDL** on SQLite and other dialects: a failing revision can leave partial state; no lock | database-engine property | backup/stamp recovery documentation, small revisions, PostgreSQL recommended, DF-5 |
| NR-3 | **Project author errors**: hand-written migrations that drop/alter data, import framework models, or touch framework tables | developer-authored code cannot be fully prevented | AST checks in `migrate:check`, code review, backups, documentation |
| NR-4 | **Pre-existing user databases** with reserved-name tables or an old separate Alembic history | their state cannot be known in advance | pre-flight refusals, adoption guide, tests A16/X11 |
| NR-5 | **Unknown real-world lock/DDL timing** (defaults 60 s / 10 s) | depends on production workload | DF-4 measured defaults; configurable |
| NR-6 | **Future framework tables** could collide with project names if DF-1 is never decided | policy, not code | decide DF-1 early; reserved list and pre-flight remain the safety net |
| NR-7 | **Raw `alembic` use or direct SQL** bypasses every protection | outside the CLI's control | shim refusal, documentation, migration-only database role |
| NR-8 | **The owner's own PostgreSQL data**: tests must never touch it | process issue | isolation rules (Test plan §0), `fmf_test_` guards; no migration was or will be run against the owner's server by this work |
| NR-9 | **64-bit lock-key collision with an unrelated application lock** in the same database | probabilistic by nature (≈ n/2⁶⁴) | consequence limited to an unnecessary wait bounded by `MIGRATION_LOCK_TIMEOUT` (Arch §6.1) |

## 3. Constraints observed in this revision
No source, test, migration or package configuration was modified; nothing was installed; neither PostgreSQL nor PgBouncer nor Docker was run;
nothing was run against the owner's PostgreSQL server; no implementation or Phase 3.2 work was started; nothing was published.

## 4. Approval status
Final architecture approval for AD-1…AD-12 and OD-1…OD-8 as recorded, the deferred list DF-1…DF-10 and the points FA-1…FA-4 was **granted by the owner**.
The implementation order is Phases 3.2 → 3.6 (Arch §13), each reported and stopped for review.
