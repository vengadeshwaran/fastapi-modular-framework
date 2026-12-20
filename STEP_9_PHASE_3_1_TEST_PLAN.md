# STEP 9 – Phase 3.1: Test plan for project-owned migrations (revision 3)

**Status: FINAL OWNER APPROVAL RECEIVED – the Phase 3.1 architecture and this test plan are fully approved (AD-1…AD-12; OD-1…OD-8 resolved in `STEP_9_PHASE_3_1_DECISIONS.md`). The plan is executed incrementally; each phase report states which test IDs ran (Phase 3.2: see `STEP_9_PHASE_3_2_REPORT.md`). The PostgreSQL and PgBouncer gates remain reserved for the later testing phase.**
Revision 3 applies the owner's final answers: PgBouncer and PostgreSQL gates run in **isolated disposable Docker containers** (no host-level installs, never the owner's PostgreSQL), database-scoped lock-key tests, the verified FK-target contract tests, and a single consistent PgBouncer test range **C6a–C6f** (the six tests C6a, C6b, C6c, C6d, C6e, C6f form the complete set).
Resolved contradictions: **A6, A17 and O7 all state that autogenerate never emits `drop_table`.** IDs are stable; "(new)" marks additions since revision 1.
Terminology matches `STEP_9_PHASE_3_1_ARCHITECTURE.md` (revision 3).

## 0. Gates, infrastructure and safety rules

1. **Real PostgreSQL** (`@pytest.mark.postgres`): every such test runs against a real PostgreSQL server. No SQLite substitute, no mocks.
2. **Real PgBouncer in `pool_mode = transaction`** (`@pytest.mark.pgbouncer`, tests **C6a–C6f** and **P22**): mandatory gate.
3. **Missing tools are failures, not skips.** If Docker or the pinned images are unavailable, the gate reports FAILED and the phase cannot be accepted. A skipped gate test never counts as passed.
4. **Isolation (owner decision OD-2).**
   * PostgreSQL and PgBouncer run in **disposable Docker containers** created by the test fixtures on a **dedicated Docker network**; the PgBouncer container reaches only the test PostgreSQL container.
   * Host ports are bound to `127.0.0.1` on random free ports; **never** the host network, never port 5432, no host directory or socket mounts, no privileged mode.
   * Container, network and label names are prefixed `fmf_test_`; roles and databases are prefixed `fmf_test_`; `trust` authentication inside the isolated network only.
   * Client tools used by tests (`psql`, `pg_dump`, `pgbouncer` admin console) are executed **inside** the containers; the host needs only Docker.
   * **No host-level package installation. The owner's existing PostgreSQL service is never modified and never connected to.** Fixtures refuse to run against any host/port/database that is not one of their own containers; a guard test (I1) proves the refusal.
   * Containers and the network are removed **by id** after the run, also on failure (I2).
   * `TEST_POSTGRES_URL` is not supported for gate tests (it would allow pointing at a real server); an alternative server may be introduced only by a later explicit owner decision.
5. **Image pinning and downloads:** the PostgreSQL and PgBouncer images (name and exact tag/digest) are listed in the Phase 3.6 plan **before** anything is pulled; pulling is a download and needs the owner's explicit permission at that time (Decisions IP-2).
6. **Reporting (required in every phase report):** `SELECT version()` of PostgreSQL, the PgBouncer version (`SHOW VERSION` on its admin console), image tags/digests, Docker version, Alembic/SQLAlchemy/psycopg versions, and the **number of executed, passed, failed and skipped tests per marker** (`postgres`, `pgbouncer`, default suite). Zero executed gate tests = gate failed.
7. Existing suites run unmodified and stay green (baseline: 2234 passed, 15 skipped at the end of Phase 2); revision hashes unchanged; `tools/verify_packaging.py` scenarios extended and green.
8. Preconditions the owner must provide before the gates can run: a working Docker daemon (IP-1). Nothing is installed on the host.

### 0.1 Infrastructure tests
| ID | Test |
|---|---|
| I1 (new) | Guard: the fixtures refuse targets on port 5432, hosts other than their own containers, database/role names without the `fmf_test_` prefix, and the host network |
| I2 (new) | Teardown: after a test run (success, failure and interruption) no `fmf_test_` container or network remains (by id) |
| I3 (new) | The tests use no credentials or connection data of the owner's environment (environment variables such as `DATABASE_URL` are cleared inside gate fixtures) |

## 1. Unit tests (no database)

| ID | Test |
|---|---|
| U1 | Pinned framework table set = `users, roles, user_roles, refresh_tokens, queued_jobs, failed_jobs, scheduler_runs, scheduler_locks, notifications`; adding a table without updating the pin and the reserved list fails |
| U2 | Project tables = metadata tables minus framework tables (derived by mapper class module); stable for any import order |
| U3 | `include_object` truth table: owned table (in), framework table (out), reflected unknown table (out), reflected table absent from models (out), index/constraint/column of framework table (out), `alembic_version` (out), project version table (out) |
| U4 | A project table named like a framework table is reported with an actionable message before any file is written |
| U5 | Version-table validation: pattern, length ≤ 63, ≠ `alembic_version`, not reserved, same schema |
| U6 | `framework_requires` parsing, ordering by chain position, unknown/missing revision |
| U7 | Requirement map (table → creating revision) equals the map regenerated from the chain |
| U8 | AST scan of project revisions flags `op.*` on reserved/framework tables; ignores comments and strings |
| U9 | `MigrationScope` construction: no configuration → no project scope; directory outside the project root rejected |
| U10 | Rollback target resolution counts steps within one scope only |
| U11 | Lock key derivation (OD-8): stable across processes and Python versions; same database name → same key for both scopes; different database names → different keys; namespace/version string is part of the key; value fits signed 64-bit; timeout settings bounded and validated |
| U12 | Error redaction: no URL/password in any scope's messages |
| U13 | CLI parsing: `--scope` enum strict; `rollback --scope all` rejected; defaults per command |
| U14 (new) | Ownership classification independent of import order (project models imported before, after and during framework imports) |
| U15 (new) | Pinned framework table set equals the set derived from mapped class modules |
| U16 (new) | Generated version-table name for names such as `BlogAPI`, `blog-api`, very long names (hash suffix), non-ASCII rejection; value is read from configuration, **never recomputed** (renaming the package does not change it) |
| U17 (new) | Marker/configuration validation matrix: enabled+marker+shim OK; enabled but marker missing → error; marker without configuration → ignored; foreign `env.py` → refused; `package` mismatch → error |
| U18 (new) | Irreversible-revision list contains `0003_hash_plaintext_passwords`; reset/rollback pre-flight computes ranges correctly |
| U19 (new) | Framework revision policy test: revisions after `0007` contain no forbidden operations (drop/rename/retype/NOT NULL without default); `0001`–`0007` are exempt baseline |
| U20 (new) | FK-target contract (OD-6): exactly `users.id` and `roles.id` are declared supported and both exist as `Integer` primary keys in the models **and** in the migration definitions (0001, 0004); renaming, retyping or dropping them fails the test; the contract table in the architecture lists no other column as supported |
| U21 (new) | Contract completeness: every primary-key column of every framework table (`users.id`, `roles.id`, `user_roles.id`, `refresh_tokens.id`, `queued_jobs.id`, `failed_jobs.id`, `scheduler_locks.key`, `scheduler_runs.id`, `notifications.id`) is classified supported/not supported in the contract resource; an unclassified new primary key fails the test; each classification matches the actual model column type |
| U22 (new) | Documentation of the 64-bit collision consideration and the `current_database()` identity rule exist in the shipped documentation resource (docs test) |

## 2. Alembic integration tests (SQLite, run in the normal suite)

| ID | Test |
|---|---|
| A1 | Regression: project without migrations configuration – `migrate`, `migrate:status`, `migrate:history`, `rollback`, `migrate:reset`, `make:migration` behave exactly as today (existing test files stay green unmodified) |
| A2 | Revisions 0001–0007: ids, parents and SHA-256 pins unchanged (existing hash test) |
| A3 | Generated project with `database` module contains `migrations/` (marker, shim, mako, versions), `[tool.fastapi-modular.migrations]` with the explicit version table; core-only project contains none; no framework revision source is copied |
| A4 | `make:migration` writes only into `<project>/migrations/versions`; the installed package tree hash is identical before/after |
| A5 | Autogenerate with one project model produces exactly one `create_table`, nothing for framework tables, nothing for either version table |
| A6 (**revised**) | Deleting a project model that earlier created a table: autogenerate emits **no `drop_table`**; the table stays; a hand-written `--empty` revision containing `op.drop_table(...)` applies and downgrades correctly |
| A7 | FK from a project table to `users` renders `ForeignKeyConstraint(... ["users.id"])` and fills `framework_requires` |
| A8 | Two version tables coexist: `alembic_version` holds only framework ids, the project table only project ids |
| A9 | `migrate` order: framework before project; requirement unmet (framework stopped at 0003) blocks the project upgrade with a clear message, nothing changed |
| A10 | Two heads inside the project chain are refused with a merge hint; framework chain unaffected |
| A11 | `rollback` default scope = project; `-1` removes only the last project revision; `--scope framework` refused while a project revision requires it; allowed after that project revision is rolled back |
| A12 | `migrate:reset`: project → framework order; blocked in production; framework/all refused up front when at or beyond 0003 **before changing either scope** (both version tables and all project data unchanged); `--scope project` works |
| A13 | `migrate:status`/`history` per scope; read-only (both version tables and `sqlite_master` unchanged) |
| A14 | `migrate:check` exit codes for each problem class (unknown revision, two heads, reserved-table operation, framework model import in a project revision, pending model changes, configuration/marker problems) and clean pass |
| A15 | SQLite batch mode: add/drop column on a project table via `render_as_batch` |
| A16 | Adoption: an existing separate Alembic history is **not** activated without marker/configuration; adopting it via a documented procedure (moving revisions, setting the version table name) re-runs nothing |
| A17 (new) | Autogenerate output never contains `drop_table` for any input state (also for tables removed from models and for unknown tables) – pairs with O7 |
| A18 (new) | Framework-scope rollback range containing `0003` refused before DDL; project scope unaffected |
| A19 (new) | Production protections (`ENVIRONMENT=production`): framework rollback blocked with no override; project rollback without target confirmation refused; `--yes` alone refused; `--yes --confirm-revision <target>` accepted; wrong id refused |
| A20 (new) | Rollback prints scope, current revision, target revision and data-loss warning before asking confirmation (output asserted) |
| A21 (new) | Foreign/unmarked `migrations/` directory is ignored by every command and `make:migration` refuses to write into it with an explanation; nothing written |
| A22 (new) | Configured-but-missing project scope (directory, marker or shim absent/inconsistent) → non-zero exit with an explicit message for `migrate`, `migrate:status`, `migrate:check`, `health` |
| A23 (new) | Stable naming: package renamed after generation → project scope still uses the stored version table; a changed package with unchanged configuration is flagged by `migrate:check` |
| A24 (new) | First `make:migration` in an existing project without the configuration: creates the skeleton, appends only the `[tool.fastapi-modular.migrations]` table to `pyproject.toml` (all other bytes unchanged), prints paths; refuses with missing/unparsable `pyproject.toml` or conflicting existing table |

## 3. Real PostgreSQL integration tests (`@pytest.mark.postgres`)

| ID | Test |
|---|---|
| P1 | Clean database: `migrate` creates the nine framework tables and the project tables; both version tables correct; catalog shows the FK from the project table to `users` |
| P2 | Upgrade from a database at framework 0007 with real rows (users, roles, refresh tokens): project revisions apply; rows untouched |
| P3 | Transactional DDL: a project revision failing halfway leaves no partial objects, project version table unchanged, framework untouched |
| P4 | Project downgrade drops only project objects; `pg_dump --schema-only` of framework tables identical before/after |
| P5 | Autogenerate against PostgreSQL types (`TIMESTAMPTZ`, `JSONB`, enums, server defaults): no phantom diff for framework tables; no operation on foreign tables created by another application in the same database; never `drop_table` |
| P6 | Named schema (`version_table_schema` equal for both scopes) with non-default `search_path` |
| P7 (**extended**) | A transaction holding `pg_advisory_xact_lock(key)` blocks `migrate`; after `MIGRATION_LOCK_TIMEOUT` the command exits 1, **both** version tables unchanged, clear message; after release it succeeds |
| P8 | `SIGKILL` of a migrating process: transaction rolled back, lock released automatically; next `migrate` proceeds, database consistent |
| P9 | Role separation: runtime role without DDL cannot migrate (clean error, no secrets); migration role can |
| P10 | `migrate:check` and `migrate:status` work under a read-only role |
| P11 (new) | 4 and 8 concurrent `migrate` processes → all exit 0, each revision applied exactly once; **negative baseline** reproduces today's failures without the lock (review E9: UniqueViolation) |
| P12 (new) | `lock_timeout` honoured for the advisory-lock wait (waiter fails after the configured time, nothing changed) – review E10 |
| P13 (new) | A long-running transaction holding `ACCESS EXCLUSIVE` on a framework table: migration fails after `MIGRATION_DDL_LOCK_TIMEOUT` instead of hanging; nothing changed |
| P14 (new) | FK protection: framework downgrade crossing a revision whose table a project table references is refused by the **tool** before DDL; with the tool check bypassed, PostgreSQL refuses (`DependentObjectsStillExist`) and the whole downgrade rolls back (review E5) |
| P15 (new) | `migrate:reset` / `rollback --scope framework` at or beyond 0003: clean documented refusal before DDL; version tables unchanged |
| P16 (new) | Read-only standby (a real streaming replica or `default_transaction_read_only=on`), role without `CREATE` on schema: clear errors, no traceback, no credentials |
| P17 (new) | Transaction-scoped locking is really used: `pg_locks` does not distinguish session from transaction locks, so the test proves it behaviourally – while a scope upgrade runs, an advisory lock (`locktype='advisory'`, `mode='ExclusiveLock'`) is held by the migrating backend inside an open transaction; **after commit/rollback, with the connection still open (kept by a pool), the lock is gone** (a session lock would remain); also after a failing revision |
| P18 (new) | `SET LOCAL` scoping: after a scope upgrade, a new transaction on the same pooled connection does not inherit `lock_timeout` |
| P19 (new) | One transaction per scope upgrade: a failing revision N (N>1) rolls back revisions 1..N-1 of that run in the same scope (PostgreSQL), and `alembic_version*` is unchanged |
| P20 (new) | Collision pre-flight: a table with a name a pending framework revision creates already exists (non-framework) → refusal before any DDL; with a real `0008` test fixture appended to the framework scope |
| P21 (new) | Database-scoped lock (OD-8): two databases in the same PostgreSQL container; a transaction holding the framework lock of database A does **not** delay `migrate` in database B (B finishes within a bound far below `MIGRATION_LOCK_TIMEOUT`); within one database both scopes and several instances serialise |
| P22 (new, `pgbouncer`) | Same database reached through different routes (direct port and PgBouncer alias, different host spellings) yields the **same** key (read from `pg_locks`) and the instances serialise; `current_database()` is read inside the migration transaction |

## 4. Real PgBouncer transaction-pooling tests (`@pytest.mark.pgbouncer`, **mandatory gate**)

PgBouncer runs in its own disposable container (§0): `pool_mode = transaction`, small `default_pool_size` (e.g. 2), `max_client_conn` high, `trust` auth inside the isolated network. The range **C6a–C6f** is the complete set of PgBouncer connection tests; **P22** is the PgBouncer routing test of the lock key.

| ID | Test |
|---|---|
| C6a (new) | Positive: 4 concurrent `migrate` through PgBouncer succeed; each revision applied once; transaction lock path used (P17 assertions through the pooler's backend) |
| C6b (new) | Negative/regression: a deliberately **session-lock implementation** (test-only helper) leaks the lock through the pooler (unlock from another server session returns false, the lock stays held) – proves why session locks are forbidden and guards against regressions (review E11) |
| C6c (new) | psycopg 3 prepared statements through PgBouncer in transaction mode: migration connection works with the configured settings, or the documented requirement (prepared statements disabled / direct connection) is enforced with a clear message |
| C6d (new) | `SET LOCAL lock_timeout` and `pg_advisory_xact_lock` execute on the same server connection (backend pid constant within the transaction) while another client interleaves on a pool of size 2 |
| C6e (new) | Lock timeout through PgBouncer: waiter fails after the timeout, both version tables unchanged |
| C6f (new) | `migrate:status` / `migrate:check` through PgBouncer while a slow migration runs: return without blocking |

## 5. Clean virtual environment and wheel tests

Extend `tools/verify_packaging.py` (fresh venv per scenario, no checkout on `sys.path`, installed wheel):

| ID | Scenario |
|---|---|
| W1 | `create:project BlogAPI --modules database,auth`; install the built wheel; `manage.py migrate` (SQLite) succeeds; framework revisions come from site-packages |
| W2 | `manage.py make:migration create_posts` writes into `<project>/migrations/versions`; site-packages unchanged; `migrate` applies it |
| W3 | Core-only project: no `migrations/`, no database imports, clear message |
| W4 | Wheel content: shared environment helper and the unchanged revisions present; no project-specific files; the marker/shim templates are package resources |
| W5 | Same on the sdist install |
| W6 | Python matrix 3.12 and 3.14 |
| W7 (new) | PostgreSQL variants of W1/W2 from the wheel-installed project (with the `psycopg` extra) – run under the postgres gate (container) |
| W8 (new) | Deployment image simulation: project without `migrations/` but configuration enabled → `migrate` fails (not "nothing to do") |

## 6. Framework upgrade tests

| ID | Test |
|---|---|
| F1 | Simulated framework `0008` (test-only extra version directory): project with applied revisions and an FK to `users` still passes `status`; `migrate` applies `0008`, no merge needed |
| F2 | Framework package older than the database: mutating commands refuse for both scopes; `status`/`history` work |
| F3 | `0008` creates a table whose name exists in the database (not framework-owned): pre-flight refusal, database unchanged (real PostgreSQL: P20) |
| F4 | Upgrade path matrix: database at 0001, 0003, 0004, 0007 × with/without project revisions |
| F5 (new) | Rolling-deploy simulation: schema at the newer framework head, the old code's normal queries on auth tables succeed (additive policy) |
| F6 (new) | Additive-policy static test (U19) wired into the suite for every future framework revision |

## 7. Project rollback tests

| ID | Test |
|---|---|
| R1 | `rollback --steps 2` on the project chain; framework revision unchanged |
| R2 | Rolling back beyond project base refused with the existing message style |
| R3 | A project revision that drops data requires confirmation; non-interactive without `--yes` aborts with nothing changed |
| R4 | Irreversible project revision (`downgrade` raises) stops the process; version table consistent (transaction rolled back on PostgreSQL) |
| R5 (revised) | Production: framework rollback blocked (no flag); project rollback needs target-revision confirmation (A19 on real PostgreSQL) |

## 8. Concurrent migration tests (real PostgreSQL; the pooler variants are section 4)

| ID | Test |
|---|---|
| C1 | Two `migrate` processes on an empty database → both exit 0, each revision once |
| C2 | N = 8 processes → same result, bounded wall time |
| C3 | `migrate:status` during a slow project revision returns without blocking |
| C4 | `migrate` and `rollback` concurrently → serialised, final state is one of the two valid outcomes |
| C5 | Process killed while holding the transaction lock (= P8) then concurrent starters recover |

## 9. Failure recovery tests

| ID | Test |
|---|---|
| X1 | PostgreSQL: failing project revision after a successful framework step: framework stays upgraded, rerun resumes at the project step only |
| X2 | SQLite: partial state after a failing revision; documented recovery (backup restore / `stamp`) verified programmatically |
| X3 | Lock timeout leaves both version tables unchanged (= P7) |
| X4 | Corrupt/foreign row in the project version table: refused naming the table, never the connection URL |
| X5 | Connection terminated server-side (`pg_terminate_backend`) mid-run: clean error, no traceback, no leaked lock |
| X6 (new) | Configured-but-missing project scope → non-zero, never "nothing to migrate" (= A22 plus a CLI-level subprocess test) |
| X7 (new) | Foreign `migrations/` directory → refused with explanation, nothing written (= A21 end to end) |
| X8 (new) | Rolling-deploy simulation (= F5) on real PostgreSQL |
| X9 (new) | Reserved-name collision: a table a pending framework revision will create already exists → pre-flight refusal on real PostgreSQL (= P20) |
| X10 (new) | Package renamed after project revisions exist: `status` warns/`check` fails on configuration mismatch; revisions are not re-run |
| X11 (new) | Adoption: existing separate Alembic history/table and an existing table clashing with a framework name → documented refusals, nothing changed |

## 10. Autogenerate ownership tests (core safety property)

| ID | Test |
|---|---|
| O1 | Property test: for random subsets of framework tables dropped/altered in the database, autogenerate emits no operation on framework tables |
| O2 | Foreign application tables are never in a generated revision (PostgreSQL and SQLite) |
| O3 | Simulated framework model change (extra column in a test copy of `users`): project autogenerate ignores it; framework scope detects it |
| O4 | Project model named like a framework table is rejected before any revision file is written |
| O5 | Two projects sharing one database with different version tables do not treat each other's tables as owned (and, per O7, never drop them) |
| O6 (new) | Autogenerate with and without the filter never emits an operation on `alembic_version` or the project version table (review E2 reproduced as a regression) |
| O7 (new, **authoritative**) | Autogenerate **never** emits `drop_table`, for removed models, unknown tables, reflected tables and framework tables, on PostgreSQL and SQLite; column/index/constraint changes appear only for owned tables |
| O8 (new) | A project revision importing `fastapi_modular_framework.models|services|repositories` is flagged by `migrate:check` |
| O9 (new) | The framework environment's ownership filter: framework autogenerate against a mixed database emits nothing for project tables or `alembic_version_*` |

## 11. Health, deployment check and compatibility

| ID | Test |
|---|---|
| H1 (new) | `health` shows both scopes; pending project revisions → WARN; configured-but-missing → FAIL |
| DC1 (new) | `check --deploy` still needs no database and no auth imports (Phase 2 contract) |
| V1 (new) | `env.py` backward compatibility: without options, a framework upgrade yields the identical schema (`pg_dump --schema-only`) and identical executed DDL statements as the unmodified environment (recorded with `log_statement=ddl`) |
| V2 (new) | `transaction_per_migration=False` is explicit in both environments (one transaction per scope upgrade) |

## 12. Coverage map: risks → tests

| Risk (see Decisions) | Tests |
|---|---|
| Accidental `DROP TABLE` / foreign-table loss | O1, O2, O5, O6, O7, A5, A6, A17, P5 |
| Ownership misclassification | U1, U2, U14, U15, O3, O4 |
| Concurrent migrations | P7, P11, P12, P17, C1–C5, C6a, C6e |
| Lock key scope / stability (OD-8) | U11, U22, P21, P22 |
| PgBouncer incompatibility | C6a–C6f, P18, P22 |
| Session-lock leakage | P17, C6b |
| Framework rollback damage | A11, A12, A18, A19, P14, P15 |
| Project scope mis-detection / silent skip | U17, A21, A22, W8, X6, X7 |
| Version-table misconfiguration | U5, U16, A23, X4, X10 |
| Name collisions with reserved tables | U1, U8, F3, P20, X9, X11 |
| Framework evolution breaking projects / FK targets | F1, F2, F5, U19, U20, U21, O8 |
| Test infrastructure touching real data | I1, I2, I3 |
| Existing history preserved | A2, V1, V2 |
| Failure recovery | P3, P19, X1–X5 |
