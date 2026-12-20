# STEP 9 – Phase 3.1: Architecture review

Review of `STEP_9_PHASE_3_1_ARCHITECTURE.md`, `_TEST_PLAN.md` and `_DECISIONS.md`. The three originals are unchanged.
**Nothing in this review is approved by anyone yet.** No source, test, migration or packaging file was modified; no ZIP content
other than this file changed.

> **Status update (after the owner's decision):** the owner approved Option C *with changes*; the decisions are recorded as AD-1…AD-12 in
> `STEP_9_PHASE_3_1_DECISIONS.md` and applied in revisions 2 and 3 (final answers OD-1…OD-8) of the architecture, test plan and decisions documents. This file is kept
> unchanged as the review record. Where it differs from the final documents, **the final documents win**: the review's suggestion of a prefix
> for future framework tables was not adopted (deferred, DF-1); framework-scope rollback is blocked in production with no flag (as the review recommended);
> real PgBouncer is a mandatory gate (the review listed it as a gate subject to owner decision); the contradiction between the original A6 and O7 is resolved (no `drop_table`, ever).

## Verdict (details in §9)

**Option C (two Alembic environments, two version tables) – approve WITH CHANGES.** The core idea survived every test I could
run against a real PostgreSQL server, but the first design has **three defects that must be fixed before approval is meaningful**
(lock mechanism contradicts "env.py unchanged" and is unsafe under PgBouncer; ownership snapshot is import-order dependent;
the "created-by-project-history" drop rule is fragile) and **six gaps** (§5). Eleven open decisions: 5 safe to approve now,
4 need design changes, 2 should be postponed (§7).

---

## 1. Corrections to my own earlier documents

1. **PostgreSQL *is* available on this machine.** The Phase 3.1 documents (and earlier notes) said no PostgreSQL server exists here.
   That was wrong: PostgreSQL 18.7 server binaries are installed and a server listens on `127.0.0.1:5432`. I did **not** connect
   to it (no credentials, not mine). For this review I created a **throw-away cluster with `initdb` under `/tmp` on port 55432**,
   ran the experiments below, stopped it and deleted it. The user's server on 5432 was not touched.
2. `.github/` exists but contains only unrelated tooling hooks; **there is no CI workflow in this repository** and it is not a
   git repository. The test plan's "CI" gate therefore does not exist yet (Q9 below).
3. The architecture document is internally inconsistent: §5.1 says the bundled `env.py` is *not modified*, while §6 says the
   advisory lock is held "on the same connection used for the run" – impossible without changing `env.py`, because `env.py`
   opens its own connection. Resolved in §3.7.
4. `migrate:reset` is described as "downgrade everything". In reality it **cannot succeed** on any database at or beyond
   revision 0003 (see §3.10).

---

## 2. Experiments (evidence, not opinion)

Environment: PostgreSQL 18.7 (throw-away cluster), Alembic 1.20.1, SQLAlchemy 2.0.59, psycopg 3. Scratch files lived in `/tmp` and
were removed. These were *scratch prototypes*, not implementation; nothing in the repository changed. PgBouncer is **not installed**
here, so PgBouncer behaviour is reasoned from verified PostgreSQL semantics, not tested (flagged where it matters).

| # | Experiment | Result |
|---|---|---|
| E1 | Apply the bundled chain 0001→0007 to an empty PostgreSQL database via `bundled_config()` | works; 9 tables + `alembic_version`, head `0007_create_notifications_table` |
| E2 | Prototype project environment (own versions dir, `version_table="alembic_version_project"`, shared `Base`, model `posts` with `ForeignKey("users.id")`), autogenerate **without** an ownership filter | revision contains `create_table('posts')` **and `op.drop_table('alembic_version')`** (the framework's own version table) and `create_table('alembic_version')` – the other scope's version table is treated as an unknown table |
| E3 | Same, **with** `include_object` (owned tables only) | revision contains only `create_table('posts')` with `ForeignKeyConstraint(['author_id'], ['users.id'])`; nothing for framework tables or `alembic_version` |
| E4 | Run both scopes in one Python process (project upgrade, then framework downgrade call) | works; `alembic.context` state does not leak between invocations |
| E5 | Framework downgrade crossing a revision that drops `roles` while a project table has an FK to `roles` (PostgreSQL) | **refused by the database** (`DependentObjectsStillExist`), whole downgrade rolled back, framework revision unchanged. On SQLite FKs are not enforced by default, so the database is **not** a backstop there |
| E6 | `downgrade base` of the framework chain from 0007 | **fails at 0003** (`NotImplementedError: Irreversible migration`); transaction rolled back, still at 0007 |
| E7 | Ownership by "snapshot of `Base.metadata` taken after importing framework models", when project models were imported **first** | project table `posts` is counted as framework-owned (autogenerate would ignore the project's tables) |
| E8 | Ownership by **mapped class module** (`mapper.class_.__module__.startswith("fastapi_modular_framework.")`) | exactly the nine framework tables, `posts` excluded, independent of import order; no table lacks a mapper |
| E9 | Today's behaviour: 4 processes run the framework upgrade concurrently on an empty PostgreSQL database, no lock | **1 succeeds, 3 fail with `IntegrityError (UniqueViolation)`**; database consistent (transactional DDL) but a rolling deployment would see failing pods |
| E10 | Session advisory lock held by connection A; connection B runs `SET LOCAL lock_timeout='1s'; pg_advisory_xact_lock(k)` | B fails with `LockNotAvailable` after 1.0 s → **`lock_timeout` applies to advisory locks** |
| E11 | `pg_advisory_unlock(k)` issued from a different session than the one holding the lock | returns `false`; the lock **stays held** until the owning session ends; owner closing releases it. This is exactly the failure mode of session locks behind PgBouncer transaction pooling |
| E12 | Prototype `env.py` that takes `pg_advisory_xact_lock(k)` **inside** `context.begin_transaction()` before `run_migrations()`; 4 concurrent framework upgrades on an empty database | **all 4 exit OK**, one applied the revisions, the others waited then found nothing to do; `alembic_version` correct |

Not tested (no tooling): PgBouncer itself, SQLite `BEGIN IMMEDIATE` through Alembic/pysqlite, MySQL, a read-only standby,
Windows.

---

## 3. Critical areas

### 3.1 Two independent Alembic environments – **sound**
E1/E3/E4/E12 show it works mechanically and in one process. The architecture's central claim ("project revisions never name
framework revisions, so framework releases cannot create a second head in the project chain") is true by construction.
Risks that the first design did not state:
* **Discovery of "project scope exists" by directory presence is unsafe** (§5, G1): a directory named `migrations/` may belong to
  the developer's own Alembic setup (the docs told them to run "your own Alembic setup"). Running a foreign `env.py` under our
  CLI would bypass ownership, locking and the version-table rules, and if that setup used the default `alembic_version` it
  would be writing into the **framework's** table.
* **A configured-but-missing project scope must be an error, never "nothing to do"** (G2): a container image that omits
  `migrations/` would otherwise report success while project revisions stay unapplied.

### 3.2 Separate version tables – **sound, with changes**
* Both tables in the same schema and DB: verified (E1/E3).
* **Each scope must exclude the other's version table from autogenerate** (E2 proves the hazard; the original document
  mentioned it only in passing). The framework checkout's own `env.py` has no `include_object`: a framework developer running
  `revision --autogenerate` against a database that also contains project tables and `alembic_version_project` would be
  offered `drop_table` for them. Mitigate: ownership-aware `include_object` also in the framework environment (backward-compatible
  addition to `env.py`, see §3.7), or a documented rule that framework autogenerate runs only against a framework-only database.
* **Default name `alembic_version_project` collides when two applications share one database** (R8). Fix: the generator writes an
  explicit, **stable** name into the project (e.g. `alembic_version_blog_api`) – not derived at runtime from the package name
  (renaming a package would silently orphan the history). The bare default remains only as a fallback.

### 3.3 Shared `Base` and metadata ownership – **needs a design change**
The shared `Base` is correct (FK-by-name needs one `MetaData`; the shipped template already tells users to use it).
But the proposed *snapshot-by-import-order* classification is fragile (E7): any code path that imports project models before the
snapshot (a settings factory, a provider factory, a plugin) silently reclassifies project tables as framework tables.
**Replace with a static, verified classification:** framework tables = tables mapped by classes whose module starts with
`fastapi_modular_framework.` (E8), *and* a pinned expected set in a unit test (U1) so a new framework table is a reviewed change.
Additional metadata edges:
* No `naming_convention` on `Base.metadata`: autogenerate emits unnamed FK/unique constraints, which cannot be reliably dropped
  later (and SQLite batch mode needs names). Changing the convention on the shared `Base` would alter how existing framework
  constraints compare, so it is **not** safe to add casually; recommend a project-side convention recipe in docs and evaluate in
  Phase 3.3 testing (postpone).
* Framework tables exist **for all nine names regardless of enabled modules** (the chain is always applied). A project cannot own
  a table named `users`, `roles`, `notifications`, `queued_jobs`, … ever.

### 3.4 Autogenerate `DROP TABLE` protection – **needs a design change (simplify)**
The filter itself works (E3). The original rule for dropping project tables ("only if `op.create_table("name")` appears in project
history, found by parsing scripts") is the weakest part: textual, easy to evade, and it makes a *destructive* operation depend
on a parser. **Recommended rule: autogenerate never emits `drop_table`.** Removal of a project table is a hand-written,
reviewed revision (`--empty`). Autogenerate keeps emitting column/index/constraint changes **for owned tables only**; `drop_column`
remains possible (document: review every autogenerated revision, it is data-loss capable). This is simpler, safer, and removes the
history parser (R5 disappears).

### 3.5 Foreign keys project → framework tables – **sound, with gaps**
Rendered correctly (E3). Database refuses violating framework downgrades on PostgreSQL (E5) – a real backstop, but not on SQLite.
Gaps:
* **No stable-surface contract.** `framework_requires` is table-level, but a framework revision may change a referenced column
  (type, rename, PK). Needed: a documented, tested list of **FK-safe framework columns** (`users.id`, `roles.id`, …) that framework
  migrations promise not to retype/rename within a major version.
* The proposed static "table → minimum revision" map must be a **package resource with a test that regenerates it from the
  chain** (otherwise it rots).
* Project **data** migrations must not import framework models/services (`from fastapi_modular_framework.models import User`):
  such code changes with framework releases and silently changes old project revisions. Rule + `migrate:check` AST rule: use
  lightweight `sa.table(...)` constructs. (Framework's own 0003 imports `core.security` – a pre-existing precedent worth
  not copying.)

### 3.6 Framework upgrade and project failure recovery – **mostly sound**
* "Framework succeeded, project failed" is safe because the scopes are independent; re-run resumes at the project step (X1).
* **Missing:** a policy for **rolling deployments**. During a deploy, old application instances (old framework package) run against
  a schema already migrated by the new package. Framework migrations must therefore be **additive/expand-only within a major
  version** (destructive changes only across majors, via expand → migrate → contract). Not stated anywhere today; add to
  `docs/versioning.md` and as a test (F5).
* **Missing:** DDL takes `ACCESS EXCLUSIVE` locks; a migration can **block production traffic** or be blocked indefinitely by a
  long-running transaction. Add `SET LOCAL lock_timeout` (and optionally `statement_timeout`) for DDL, configurable, default
  conservative (E10 shows `lock_timeout` is honoured for advisory locks as well).
* Failure matrix for one-transaction-per-upgrade is correct for PostgreSQL (E5/E6 show whole-transaction rollback); SQLite/MySQL
  partial states remain (R3). `alembic stamp` as recovery is acceptable only as documented, never as a CLI default.

### 3.7 PostgreSQL advisory locking – **needs a design change**
Evidence: concurrent upgrade today fails (E9) – the gap is real. The proposed mechanism ("session lock on the run's connection")
cannot be implemented without editing `env.py` and is unsafe behind PgBouncer (E11). **Recommended mechanism (verified by E12):**
`pg_advisory_xact_lock(k)` taken **inside the migration transaction**, after `begin_transaction()` and before `run_migrations()`,
with `SET LOCAL lock_timeout`. Properties:
* waiters re-read the version table *after* acquiring the lock, so they correctly find nothing to do (E12: 4/4 OK);
* released automatically at commit/rollback/connection loss – no leaked locks;
* **safe under PgBouncer transaction pooling** because the lock lives inside one transaction that stays on one server connection;
* needs no second connection and no keep-alive.
Consequences that must be recorded as decisions:
* **D7 and D5 are coupled:** per-migration transactions (`transaction_per_migration=True`) would release the lock between
  revisions. Keep one transaction per scope upgrade (the recommended D5 anyway). Two scopes = two transactions; the gap between them
  is harmless because each re-checks state under its own lock.
* **`migrations/env.py` must change** (a small, backward-compatible edit: honour a lock hook / `include_object`), or the framework
  scope gets a new environment directory. The SHA-256 pins cover the **revision files only**, so editing `env.py` is allowed
  by the "do not modify migrations 0001–0007" rule, but it is a visible package change and must be called out. Decision needed (Q-A).
* SQLite: `BEGIN IMMEDIATE` through Alembic/pysqlite is **unverified**; treat SQLite concurrency as best-effort until tested (A-tests).
* A read-only standby or a role without DDL rights must fail with a clear message, not a traceback (P9/P10 extended).

### 3.8 PgBouncer transaction pooling – **compatible only with the xact-lock design**
* Session locks (`pg_advisory_lock`) behind transaction pooling: lock and unlock can run on different server connections;
  E11 shows the unlock then returns `false` and the lock **stays held on the pooled server connection indefinitely**, blocking
  every later migration until that backend dies. Therefore the original design is **incompatible** with transaction pooling.
* Transaction locks (E12 design) are compatible. Other PgBouncer caveats still to be tested with the real tool: `SET LOCAL` is fine
  inside a transaction; server-side prepared statements with psycopg3 (`prepare_threshold`) can fail in transaction mode –
  the migration connection should disable prepared statements or use a direct connection; document "use a direct connection or
  session pooling for migrations" as the recommendation regardless.
* Test requirement: a **negative test** proving the leak with a session-lock implementation and a **positive test** proving the
  xact-lock implementation under a real PgBouncer in transaction mode (C6 rewritten, §6).

### 3.9 Rollback execution order – **sound with one addition**
Upgrade: framework → project. Downgrade/reset: project → framework. Added rules: (1) `rollback` default scope = project when a
project scope is configured; (2) framework-scope rollback refuses while an applied project revision requires the revision that
would be undone, **checked by the tool** (SQLite has no FK enforcement; PostgreSQL's refusal in E5 is a backstop, not the plan);
(3) a requirement check must also run for **`migrate:reset`**: project first, always.

### 3.10 Existing framework migrations 0001–0007 – **untouched, but two facts the design must respect**
* The four versioned scripts in `migrations/versions/` and 0005–0007 in the module directories are untouched by the design; the
  pins in `tests/test_project_requirements.py` stay.
* **0003's downgrade always raises** (E6). Consequences: `migrate:reset` fails on every database at ≥ 0003 (it rolls back
  nothing, because the single transaction aborts); a framework rollback can never go below 0003. The design must say so, fix the
  `migrate:reset` help/README wording ("downgrade everything"), and `migrate:check` should report "framework scope not
  reversible below 0003". This is existing behaviour, not a regression.
* 0003 imports `fastapi_modular_framework.core.security.hash_password` – Phase 2 changed that module. Hash behaviour for
  migrations uses defaults and still runs (E1 applied the chain on PostgreSQL after the Phase 2 changes), but it demonstrates the
  general rule in §3.5: migrations importing application code is fragile.
* **Collision surface already exists for current users:** the chain always creates `users`, `roles`, `notifications`, …; a project that
  followed the interim "own Alembic setup" advice and created a table with one of those names will already fail at `migrate`
  with "relation already exists". The adoption path (A16) needs a test and documentation (stamp-based adoption of a conflicting
  table is not supported; rename needed).

---

## 4. Evaluation of the 11 open decisions

Legend – Class: **Safe** (approve now) · **Change** (needs design change first) · **Postpone** (decide after implementation testing).

### Q1 – Architecture (Option C) → **Change** (approve in principle, conditional)
* **Recommended:** Option C with the changes in §3 (ownership via mapper module, xact lock inside the transaction, never auto-drop tables, scope existence rules).
* **Justification:** the only option that stays correct when the framework ships `0008` after project revisions exist; verified E1/E3/E4/E12. A shared chain (A) guarantees two heads; one-table branch labels (B) couple failure domains.
* **+** independent histories; `alembic_version` and 0001–0007 untouched; unambiguous rollback. **−** cross-scope ordering enforced by our tooling; two tables to inspect; more code.
* **Backward compatibility:** none broken while no project scope is configured.
* **Security / data loss:** main risks are accidental `DROP` (mitigated by filter + no auto-drop) and lock leakage (mitigated by xact lock).
* **Reversible?** Before the first project migration ships: yes, cheaply. **After users have project revisions and an `alembic_version_project` row: practically one-way** (migrating histories between tables is possible but costly and risky). This is the decision that deserves the most scrutiny.

### Q2 – Project version-table name → **Change**
* **Recommended:** generator writes an explicit stable name into the project (`alembic_version_<package>`), default `alembic_version_project` only as fallback; validation: ≠ `alembic_version`, not a framework table, ≤ identifier limit, safe characters.
* **Justification:** avoids the shared-database collision (R8); not derived at runtime.
* **+** collision-free, discoverable. **−** longer name; manual rename required if a project is renamed (documented).
* **Compatibility:** none (new table). **Risk:** wrong name in config → project scope looks "fresh" and re-runs revisions → duplicate-table errors (PostgreSQL rolls back; SQLite may not) → `status` must warn when the table is absent but project tables exist.
* **Reversible?** Renaming = moving one row (`ALTER TABLE … RENAME`), possible but manual; before release trivial.

### Q3 – Table-name prefix policy → **Change**
* **Recommended:** **no mandatory prefix for projects** (would break existing models/FKs and is hostile), but (a) publish the nine reserved names (they exist in every database), (b) reserve a prefix for **all future framework tables**, (c) pre-flight refusal when a pending framework revision would create an existing non-framework table, (d) `migrate:check` flags project models whose names collide.
* **+** no breaking change for projects; future-proof. **−** the nine existing generic names stay reserved forever; prefix is a policy that must be honoured by every framework contributor.
* **Compatibility:** existing projects with colliding tables already fail today (§3.10); this adds a clear message, not new failures. **Risk:** a framework release that adds `posts`-like generic names would break projects → the prefix rule prevents it. No data loss (pre-flight stops before DDL).
* **Reversible?** The prefix rule: forward-only once a table ships. Pre-flight check: fully reversible.

### Q4 – CLI surface → **Safe**
* **Recommended:** `--scope all|framework|project` on `migrate`, `migrate:status`, `migrate:history`, `rollback`, plus new `migrate:check`; **no** `migrate:framework`/`migrate:project`/`migrate:init` aliases now.
* **Justification:** adding an alias later is free; removing a shipped command is a breaking change. `make:migration` is project-scope only by definition.
* **+** small surface, one help page. **−** slightly longer commands in deployment scripts. **Compatibility:** existing commands unchanged without a project scope. **Risk:** typo-ing `--scope` – use a strict enum, refuse unknown values. **Reversible:** yes (add aliases any time).

### Q5 – `rollback` default scope → **Safe** (with a clarification)
* **Recommended:** default = project when a project scope is configured, otherwise framework (today's behaviour). Always print the scope and the target revision before the prompt; `--scope framework` is the only dangerous path (and is blocked in production, Q6).
* **Justification:** the default must be the less destructive scope; framework rollback below 0003 is impossible anyway (§3.10).
* **+** protects framework data (users, tokens). **−** changes meaning of `rollback` for projects that adopt a project scope; scripts relying on the old meaning would roll back project revisions instead. **Compatibility:** only projects that opt in (create `migrations/`). **Security/data loss:** moves risk to the developer's own tables; backup warning retained. **Reversible:** yes (flag default).

### Q6 – Framework-scope rollback in production → **Change**
* **Recommended:** **block entirely in production** (no `--allow-production` flag): a flag a script can always pass adds little protection. Project-scope rollback in production stays allowed with `--yes`. The documented path for undoing a framework upgrade is restore-from-backup + previous package version.
* **+** prevents the most data-destructive command (drops auth tables) in production. **−** operators lose an escape hatch; the `0003` irreversibility already makes deep framework rollbacks impossible. **Compatibility:** `rollback` has no production block today, so this is a **new restriction** for framework scope – only matters for a framework rollback in production (rare). **Risk:** none added; reduces data loss.
* **Reversible:** yes (can be relaxed later; tightening later would be the breaking direction).

### Q7 – Existing projects: auto-create the skeleton on first `make:migration` → **Change**
* **Recommended:** keep auto-creation, but only when **safe**: refuse if `migrations/` exists without our marker (a marker line in `env.py` and a `[tool.fastapi-modular] project_migrations = true` key written together); print every created path; never overwrite; the project scope is **active only when marked**, and **configured-but-missing is an error** (G1/G2).
* **+** zero-ceremony adoption for existing projects. **−** implicit file creation by a "make" command. **Compatibility:** `make:migration` currently *refuses* in installed projects, so no existing behaviour changes. **Security:** only the shim/mako/versions files are created, inside the project root (existing path guard); no framework code copied. **Data loss:** none. **Reversible:** yes (delete the directory/marker) as long as no revisions exist.

### Q8 – Transactions → **Safe**
* **Recommended:** keep one transaction per scope upgrade (status quo).
* **Justification:** E5/E6/E12: all-or-nothing on PostgreSQL, and the xact lock design requires it (§3.7). Per-migration transactions can be offered later as an opt-in **project-scope** setting for very long data migrations.
* **+** atomicity, lock coverage, simple recovery. **−** long transactions hold DDL locks longer; a failure in revision N discards revisions 1..N-1 of that run. **Compatibility:** none. **Risk:** lock contention on production (mitigated by `lock_timeout`). **Reversible:** yes.

### Q9 – PostgreSQL as a mandatory gate → **Safe** (approve, but redefine how)
* **Recommended:** approve the principle; replace "CI" (no CI exists) with: PostgreSQL tests marked `postgres`, run against a **dedicated throw-away cluster created with the installed `initdb` under a temp directory** (or `TEST_POSTGRES_URL` if the owner prefers their own server), never against the owner's real databases; the report must state server version and number of PG tests executed; skipped PG tests block acceptance. Real PgBouncer is required for the PgBouncer tests – **owner decision**: may I install/run it (`apt`) for tests, or will you provide one?
* **+** the experiments above were only possible because a server was available. **−** requires local tooling. **Compatibility:** none. **Risk:** tests must never touch non-test databases (guard by database-name prefix and `scratch`-style role). **Reversible:** yes.

### Q10 – README correction (`0001`–`0004` → seven revisions) → **Safe**
* **Recommended:** approve; docs-only; do it in Phase 3.5 or earlier together with the `migrate:reset` wording (0003 irreversibility, §3.10).
* **+** removes a factual error. **−** none. **Compatibility/Security/Data loss:** none. **Reversible:** yes.

### Q11 – License → **Postpone**
* Independent of migrations; must be decided **before any publication** (Phase 1 open question). Not an approval item for Phase 3.x. **Reversible:** adding a license later is easy for you as sole owner, but versions already distributed under no license cannot be retroactively re-licensed by recipients' expectations – decide before the first public release.

### Additional decisions the review adds (not in the original 11)

| ID | Decision needed | Recommendation | Class |
|---|---|---|---|
| Q-A | May `migrations/env.py` (not revisions) receive a small backward-compatible change (lock hook, `include_object`), or should the framework scope get a new environment directory? | edit `env.py` backward-compatibly; revision hashes unaffected; add a test that framework behaviour is unchanged without options | Change |
| Q-B | Lock mechanism | `pg_advisory_xact_lock` inside the migration transaction + `SET LOCAL lock_timeout` (replaces session lock) | Change |
| Q-C | Framework migration compatibility policy (additive within a major version; FK-safe column contract) | adopt, document in `docs/versioning.md` | Change |
| Q-D | `drop_table` autogeneration | never emit | Change |
| Q-E | Project scope detection | marker + configuration; configured-but-missing = error | Change |

---

## 5. Missing edge cases and risks not covered by the original documents

| ID | Gap | Why it matters | Mitigation |
|---|---|---|---|
| G1 | Foreign `migrations/` directory treated as the project scope | runs unknown `env.py`; may write to the framework's `alembic_version` | marker + explicit configuration (Q7/Q-E) |
| G2 | Project scope silently absent in deployment (directory not in image, no `pyproject.toml`) | `migrate` reports success, schema incomplete | explicit configuration; configured-but-missing = error; `status`/`health` WARN/FAIL; env var `PROJECT_MIGRATIONS_DIR` |
| G3 | Session-lock leak under PgBouncer (E11) | stuck migrations for everyone | xact lock (Q-B) |
| G4 | Lock lost if its separate connection drops while migration continues | two concurrent migrators | solved by xact lock |
| G5 | Import-order dependent ownership (E7) | project tables ignored or framework tables mis-owned | mapper-module classification (E8) |
| G6 | Other scope's version table proposed for `DROP` (E2) | autogenerate would drop `alembic_version` | filter excludes both version tables; test O6 |
| G7 | Rolling deployment against newer schema | old pods break | additive-only framework migrations (Q-C) |
| G8 | DDL lock contention / blocking production traffic | outage | `SET LOCAL lock_timeout`, `statement_timeout`, off-peak guidance |
| G9 | Project data migrations importing framework models/services | old revisions change behaviour on upgrade | `sa.table` rule + AST check |
| G10 | FK to framework columns that later change type/name | broken FK or failing framework migration | FK-safe column contract + test regenerating the contract |
| G11 | Framework tables exist for all nine names even for disabled modules | project name collisions today and tomorrow | reserved list, pre-flight, prefix policy (Q3) |
| G12 | `migrate:reset` / framework rollback below 0003 impossible | misleading docs, failed resets | wording fix, `migrate:check` message (§3.10) |
| G13 | Naming conventions absent on `Base.metadata` | unnamed constraints undroppable | docs recipe; evaluate in 3.3 |
| G14 | `health`, `db:check`, `check --deploy` must understand two scopes | health reports only the framework scope | extend health (read-only); keep `check --deploy` config-only (no DB) |
| G15 | Running the raw `alembic` binary bypasses lock/ownership | unprotected path | document unsupported; project `env.py` shim refuses to run unless invoked via the CLI marker (`config.attributes["fmf_cli"]`) |
| G16 | psycopg-specific behaviour (prepared statements, `search_path`, schemas) | PgBouncer/schema surprises | tests P6 + PgBouncer suite |
| G17 | Standby / read-only / missing-privilege databases | tracebacks | clear errors; tests P9/P10 |
| G18 | SQLite concurrency & batch mode untested | false confidence | label SQLite concurrency best-effort until tested |
| G19 | Two applications sharing one database | collisions | unique per-project version table (Q2) |
| G20 | Adopting an existing separate Alembic history | duplicate tables, wrong version table | adoption guide + test A16 expanded |

---

## 6. Does the test plan verify every important risk? – No. Required additions

The original plan covers the happy paths well but misses the following. Add these (IDs continue the original numbering):

| ID | Scenario | Backing finding |
|---|---|---|
| U14 | Ownership classification is independent of import order (project models imported before/after framework) | E7/E8 |
| U15 | Pinned framework table set equals the set derived from mapped class modules | E8 |
| U16 | Version-table name validation (`alembic_version_<package>` generation, length, characters) | Q2 |
| O6 | Autogenerate (no filter and with filter) never emits an operation on `alembic_version` or the sibling version table | E2 |
| O7 | Autogenerate never emits `drop_table`; column/index changes only on owned tables | §3.4 |
| O8 | Project revision importing `fastapi_modular_framework.models`/services is flagged by `migrate:check` | G9 |
| P11 | Real-PG: 4–8 concurrent `migrate` with the xact-lock environment → all exit 0, one application of each revision (reproduce E9 negative baseline and E12 positive) | E9/E12 |
| P12 | `lock_timeout` honoured: holder blocks, waiter fails with clear message after the timeout, nothing changed | E10 |
| P13 | Waiter blocked by a long-running transaction holding `ACCESS EXCLUSIVE` on a framework table: migration fails after `lock_timeout`, not hangs | G8 |
| P14 | FK protection: framework downgrade crossing a revision whose table a project table references → refused by the **tool** before DDL (both PostgreSQL and SQLite), and by PostgreSQL if the tool check is bypassed | E5 |
| P15 | `migrate:reset` / `rollback --scope framework` below 0003: clean, documented failure; version table unchanged | E6 |
| P16 | Standby / read-only role / role lacking `CREATE` on schema: clear error, no traceback, no credentials | G17 |
| C6a | **PgBouncer (transaction mode, real binary):** positive – xact-lock `migrate` ×4 succeeds | G3 |
| C6b | **PgBouncer negative test:** a session-lock implementation leaks the lock (prove E11 through the pooler) – guards against regressions to session locks | G3 |
| C6c | PgBouncer with psycopg3 prepared statements: migration connection works (or documented direct-connection requirement is enforced) | G16 |
| X6 | Missing/misplaced project scope: configured directory absent → command fails (non-zero) instead of "nothing to migrate" | G2 |
| X7 | Foreign `migrations/` directory (no marker) → refused with explanation, nothing written | G1 |
| X8 | Rolling-deploy simulation: schema at new framework head, old-package code path performs its normal queries (CRUD on auth tables) successfully | G7 |
| X9 | Project table whose name equals a table a *future* framework revision creates → pre-flight refusal, DB unchanged (F3 extended with a real PG run) | G11 |
| X10 | Package renamed after project revisions exist: status warns (version table not found), does not re-run revisions blindly | Q2 |
| X11 | Adoption: existing separate Alembic history/table, plus existing table clashing with a framework name | G20/§3.10 |
| H1 | `health` reports both scopes; pending project revisions → WARN; configured-but-missing → FAIL | G14 |
| D1 | `check --deploy` still needs no database or auth import (Phase 2 contract) after the changes | Phase 2 |
| V1 | `env.py` backward compatibility: without options, framework upgrade produces byte-identical SQL (offline `--sql` is refused by 0003, so compare executed statements on a recorded PG log or compare resulting schema dump) | Q-A |

Also tighten two existing items: **C6** becomes C6a–c above; **P7** must assert the exit code and that **both** version tables are unchanged after a timeout.

All PostgreSQL items run on a real server (a throw-away `initdb` cluster works here; E1–E12 prove it is practical), PgBouncer items need a real PgBouncer (not installed – owner decision, Q9).

---

## 7. Approve now / change first / postpone

| Class | Decisions |
|---|---|
| **Safe to approve now** | Q4 (CLI surface), Q5 (rollback default; add the printing rule), Q8 (single transaction), Q9 (PG gate – with the redefinition above and the PgBouncer question), Q10 (README correction) |
| **Need design changes before approval** | Q1 (Option C – with the changes of §3), Q2 (explicit generated name), Q3 (reserved names + future prefix, no project prefix), Q6 (block framework rollback in production), Q7 (marker-based adoption); plus the new Q-A, Q-B, Q-C, Q-D, Q-E |
| **Postpone until implementation testing** | Q11 (license – before publication, unrelated); naming conventions for `Base.metadata` (G13); SQLite lock strategy (G18); per-migration-transaction opt-in for project scope; PgBouncer prepared-statement settings (G16, after C6c) |

*(Q1/Q2/Q3/Q6/Q7 are listed under "change" because the review found concrete defects, not because the direction is wrong.)*

---

## 8. Backward-compatibility confirmation
* Revisions 0001–0007: files, ids, parents and hashes unchanged by every recommendation here; `alembic_version` untouched.
* The only package change implied is a **backward-compatible edit of `migrations/env.py`** (not a revision) – requires owner approval (Q-A) and an equivalence test (V1).
* Projects without a marked project scope: every existing command behaves as today, except the new, *additive* safety rules (lock, `lock_timeout`) that apply to everyone and therefore need their own regression tests and a changelog entry. The `lock_timeout` default must be conservative enough not to break slow but legitimate framework migrations.
* Module activation, optional dependencies, `check --deploy`: unaffected (D1).

## 9. Final recommendation

**Approve Option C with changes. Do not approve the documents as written.**

Conditions for approval (must appear in a revised design before Phase 3.2 starts):
1. Lock = `pg_advisory_xact_lock` inside the migration transaction + `SET LOCAL lock_timeout`; session locks rejected (E11, G3, G4).
2. Ownership = mapped-class-module classification with a pinned set; no import-order dependence (E7/E8).
3. `include_object` excludes **both** version tables and all non-owned objects; autogenerate **never** emits `drop_table` (E2, E3).
4. Project scope activates only with an explicit marker/configuration; configured-but-missing is an error (G1, G2).
5. Explicit, generated, stable project version-table name (Q2).
6. Policy documents: additive framework migrations within a major version, FK-safe column contract, project data migrations must not import framework models (G7, G9, G10).
7. Framework-scope rollback blocked in production; `migrate:reset` and rollback wording corrected for the irreversible `0003` (Q6, §3.10).
8. Test plan extended with the §6 scenarios; PostgreSQL (and, for the pooler tests, PgBouncer) as a hard gate (Q9).
9. Owner decision on the small `env.py` change (Q-A).

If you prefer the lower-risk path, the review would rank the options **C (with changes) > B > A**; A should be rejected (it breaks on the framework's first release).

Estimated phases from the original plan remain valid; Phase 3.2 gains the xact-lock environment hook and the ownership classification, and Phase 3.6 gains the PgBouncer suite.

**Stopped. Waiting for your explicit approval (or revisions). Phase 3.2 has not been started, nothing was implemented or published.**
