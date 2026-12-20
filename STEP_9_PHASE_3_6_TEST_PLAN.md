# STEP 9 – Phase 3.6: PostgreSQL & PgBouncer Integration Testing — Test Plan

Status: **PLAN ONLY.** No test written or run; no Docker command executed; no database contacted. Companion of `STEP_9_PHASE_3_6_IMPLEMENTATION_PLAN.md` (§ references, Q-ids). Scenario ids of Phase 3.1 (P1–P22, C1–C6f) and of the Phase 3.4 skeleton (PG-*, PB-*) are kept and cross-referenced; new ids are marked *(new)*.

## 0. Ground rules
* **Real servers only:** `@pytest.mark.postgres` = real PostgreSQL in a disposable container; `@pytest.mark.pgbouncer` = real PgBouncer (`pool_mode = transaction`) in front of it; `@pytest.mark.docker_infra` = harness self-tests. No SQLite substitutes, no mocks for the gated behaviour (the pure-Python guard/redactor/reaper-selection tests I1–I4 use fake `docker inspect` JSON and are the only tests that need no Docker; they are still part of the gate).
* **Gate semantics:** missing Docker/daemon/image/health ⇒ the gate **fails** with remedy text; a gate run has **zero skips** (skip/xfail inside markers are converted to failures); zero executed gate tests ⇒ gate failed. `pytest tests` (default) deselects these markers with a printed notice, never a skip.
* **Isolation:** each test gets a fresh database `fmf_test_<run>_<n>` (and, for PgBouncer tests, a fresh pooled alias); the test process env contains only the generated URL for the child; `DATABASE_*`, `PG*`, `TEST_POSTGRES_URL` removed; every connection passes `assert_disposable_target`.
* **Synchronisation** only by observable state with bounded polling (`pg_locks`, `pg_stat_activity`, PgBouncer `SHOW …`, a `ready` row written by a test revision) — never by fixed sleeps. Each polling wait has a timeout (default 30 s) that fails with a state dump (redacted).
* **Test revisions** are hand-written project revisions placed in a throw-away project (fixtures from Phase 3.2–3.5 helpers adapted to PostgreSQL). Helper revisions: `slow` (`SELECT pg_sleep(n)` after writing a `ready` marker row in a side table), `fail_at_N`, `log` (inserts `(revision, pid)` into `fmf_test_log` to prove exactly-once), `alter_locked` (`ALTER TABLE` on a table another test transaction locks).
* **Framework revisions 0001–0007 are never edited**; slow/failing *framework* behaviour is produced by test-only extra version directories (existing `framework_with_0008` approach) or by an external transaction locking framework tables.
* **Every test records** `SELECT version()`, PgBouncer `SHOW VERSION`, image digests once per session into the report.
* **Reporting:** counts of executed/passed/failed/skipped per marker; failing-first log for the initial run; flakiness: concurrency/timeout tests re-run ×10 in S7 with the pass ratio reported (acceptance: 10/10).
* Nothing here is claimed verified until executed in Phase 3.6; until then this document is a specification.

## 1. Infrastructure tests (`docker_infra`)
| ID | Scenario | Expected |
|---|---|---|
| I1 | `assert_disposable_target` against: the developer default (`localhost:5432/fastapi_learning`), host `10.0.0.5`, `0.0.0.0`, port 5432 even if labelled, database without `fmf_test_` prefix, a port not owned by this run, a container without our label | each refused with a clear error; only run-owned `127.0.0.1:<port>` with prefixed names passes |
| I2 | Teardown after (a) success, (b) a failing test, (c) `KeyboardInterrupt`/`SIGTERM` of the pytest process, (d) `SIGKILL` followed by `--reap` | after (a)–(c) `docker ps -a`/`network ls`/`volume ls` filtered by label `fmf_test=1` and run id are empty; after (d) the reaper removes exactly the dead run's objects and nothing else |
| I3 | Environment scrub: with `DATABASE_URL`, `DATABASE_HOST`, `PGHOST`, `PGPASSWORD`, `TEST_POSTGRES_URL` set to canary values (pointing at `127.0.0.1:1`) | none is read by any gate fixture or child process (children's `env` asserted; canary port never contacted) |
| I4 | Redactor: output containing the generated password, user, `postgresql://u:p@h/db`, `postgresql+psycopg://…`, PgBouncer userlist lines | all replaced; applied to captured logs, failure messages, report |
| I5 | Container security profile via `docker inspect`: published ports bound to `127.0.0.1` with non-5432 host ports, no bind mounts, no volumes (tmpfs only), not privileged, caps dropped, `no-new-privileges`, user network (not host), names/labels prefixed | all hold |
| I6 | Docker unavailable (PATH without `docker` / `DOCKER_HOST` to a dead socket) | gate exits 3, message names the problem and the remedy; no test reports passed or skipped |
| I7 | Image missing locally (digest not present) | exit 3, message contains the exact `docker pull <image@digest>` (or `--pull`) line; nothing pulled without `--pull`/approval |
| I8 | Health checks: PostgreSQL ready only after a real `SELECT 1` with generated credentials; PgBouncer ready only after admin `SHOW VERSION` and `SELECT 1` through the alias; deliberately wrong password fails closed | pass/fail as stated; unhealthy ⇒ gate failure with redacted logs |
| I9 | Stale-object TTL reaper at start: pre-create (via harness) an `fmf_test_`-labelled container with dead owner pid and a foreign container without label named `fmf_test_x` | the first is removed; the second (no label) is left alone and reported |
| I10 | Parallel runs: two harness instances (different run ids) started together | different networks/ports/containers; each reaps only its own; neither sees the other's databases |
| I11 | PostgreSQL log hygiene: after bootstrap, `log_statement=ddl`, `log_connections=on`, `log_lock_waits=on`; grep the full server log for the password/user secrets | none found; no `CREATE ROLE … PASSWORD` statement is logged (role creation happens before `log_statement` is enabled) |
| I12 | Default `pytest tests` run | integration items deselected with the printed notice; exit status unaffected; zero skipped from these markers |

## 2. A. Migration execution (`postgres`)
| ID | Scenario | Expected |
|---|---|---|
| MX1 (P1) | Empty DB: `migrate --scope framework` | nine framework tables, `alembic_version`=`0007_…`; indexes/FKs present in catalog; exit 0 |
| MX2 | Empty DB: `migrate --scope project` (project without framework requirement) | project tables + `alembic_version_<pkg>` only; framework tables absent; exit 0 |
| MX3 | Empty DB: `migrate` / `--scope all` with a project FK to `users.id` (`ondelete`) | framework first, then project; catalog shows FK; both version tables correct; execution order proven from the log table timestamps (`clock_timestamp()`/serial) |
| MX4 (P2) | DB at framework 0007 with real rows; project revisions applied | rows untouched; only project objects added |
| MX5 | Existing-database compatibility: DB created at framework 0004 (by a test-only chain stop), populated, then `migrate` | upgrades 0005–0007; data preserved; 0003-hashed passwords unaffected |
| MX6 | Legacy database: all nine framework tables exist **without** version table (pre-existing, unmanaged) | `migrate` refused by pre-flight CF-1 before DDL; nothing changed; message names the tables |
| MX7 | Repeated `migrate` ×3 | 2nd/3rd: "nothing to do", exit 0, no DDL logged (`log_statement=ddl` shows none), version tables unchanged |
| MX8 (P19, PG-X1) | `--scope all`: framework succeeds, project revision 2 of 3 fails | framework committed; project transaction rolled back as a whole (revision 1 of the run also absent); project version table unchanged; partial-failure report names both states; exit ≠ 0 |
| MX9 (P3) | Project revision fails halfway (after `CREATE TABLE`) | no partial objects (transactional DDL); version unchanged |
| MX10 | Recovery: fix the revision and re-run `migrate` | applied once, exit 0 |
| MX11 (P6) | Non-default `search_path`/named schema (both scopes same `version_table_schema`) | version tables and objects land where specified; `migrate:status` reads them |
| MX12 | Independent version tables: `alembic_version` and `alembic_version_<pkg>` (incl. 63-char hashed name) | each scope's chain recorded only in its own table; dropping/altering one does not affect the other's status |
| MX13 (P18) | `SET LOCAL` scoping: after a scope upgrade, the same backend/connection in a new transaction has default `lock_timeout` | `SHOW lock_timeout` ≠ migration value (test over a direct connection that reuses the backend, and through PgBouncer in PB-LK5) |
| MX14 (P9) | Role separation: runtime role without DDL runs `migrate` | clean error (no traceback, no URL/secret), exit ≠ 0; migration role succeeds |
| MX15 (P16) | `default_transaction_read_only=on` / role without `CREATE` on schema | clear error, nothing changed, no secrets |
| MX16 (F-6) | `migrate` transaction shape: while a `slow` revision runs, `pg_stat_activity` shows the backend `idle in transaction`/`active` with `xact_start` earlier than the lock statement; commit happens at the end (`xact_commit` delta) | one transaction per scope upgrade; autobegin concern F-6 confirmed absent for upgrades; for `make:migration` (autogenerate) record the observed behaviour |

## 3. B. Advisory locking (`postgres`)
Helper: `lock_key(db)` computed from `advisory_lock_key(db)`; the probe reads `pg_locks WHERE locktype='advisory'` (`classid`=high 32 bits, `objid`=low 32 bits, `objsubid=1`) and `pg_stat_activity`.
| ID | Scenario | Expected |
|---|---|---|
| LK1 | While a `slow` migration runs, `pg_locks` has exactly one **granted** advisory lock held by the migration's backend; key equals `advisory_lock_key(<db>)` split into classid/objid | holds |
| LK2 (P17, F-1) | The lock is transaction-scoped: after the migration commits, **no** advisory lock remains although the process (and its backend, using a keep-alive probe connection) is still alive; behavioural proof: from a second backend, `pg_try_advisory_lock(key)` succeeds right after commit | succeeds; and the source-grep guard still passes |
| LK3 | Lock taken **inside** the migration transaction: the lock's backend has `xact_start` ≤ lock time and the lock disappears at the same instant as the version-table commit (one atomic observation: version row visible ⇒ lock already released/at commit) | holds |
| LK4 (P12, PG-LK2) | External transaction holds `pg_advisory_xact_lock(key)`; `migrate` with `MIGRATION_LOCK_TIMEOUT=1` | exits 1 after ≈1–3 s with the documented lock-timeout message; both version tables unchanged; no DDL logged; waiter gone from `pg_locks` |
| LK5 (P13, PG-LK3) | External transaction holds `ACCESS EXCLUSIVE` on a project table a pending revision alters; `MIGRATION_DDL_LOCK_TIMEOUT=1` | migration fails (SQLSTATE 55P03) after ≈1 s; **the whole scope upgrade rolled back**; version unchanged; **message/exit code/secret-safety recorded** (resolves F-3; if the text is unfriendly or leaks driver text → candidate fix C-2) |
| LK6 | Lock-wait timeout applies to the advisory-lock wait only; DDL timeout applies afterwards: observe `SHOW lock_timeout` inside the transaction right after acquisition via a revision that records `current_setting('lock_timeout')` | equals the DDL value (e.g. `10s`), not the wait value |
| LK7 | Same key for both scopes (PG-LK1 basis): hold the lock via a `slow` **project** migration; start a **framework** migration | framework waits (ungranted advisory lock, same classid/objid) until the project migration commits, then proceeds |
| LK8 (P21, PG-LK6) | Two databases in one server: hold lock in DB A | `migrate` in DB B is **not** delayed (key differs); keys differ by `advisory_lock_key` |
| LK9 | Transaction rollback releases the lock: failing revision after lock acquisition | lock gone immediately after failure; next `migrate` obtains it without waiting |
| LK10 (P8, PG-LK5) | `SIGKILL` the migrating process during a `slow` revision | backend ends (terminated or client-gone), transaction rolled back, **no** advisory lock left, no partial objects, version unchanged; next `migrate` proceeds and completes |
| LK11 | Connection loss while running: `pg_terminate_backend(pid)` of the migrating backend (from the admin connection) | process exits ≠ 0 with a safe message (no traceback of driver internals, no URL), transaction rolled back, lock released, version unchanged; recovery run succeeds |
| LK12 | Network-level loss: stop (`docker pause` then `kill`) is **not** used on PostgreSQL itself; instead terminate via LK11 and `docker network disconnect` of the runner (optional, only if a runner container is used) | same outcome as LK11 |
| LK13 | `MC-DB-8` equality (Phase 3.5 gap): `migrate:check --models` prints database name + key; compare with `pg_locks` key observed in LK1 | identical; output contains no URL/credentials |
| LK14 | Key stability across access routes: connect to the same database with different host spellings (`127.0.0.1`, `localhost`, container name from the runner) | same `current_database()` ⇒ same key |

## 4. C. Concurrency (`postgres`, real processes)
All concurrent runners are separate OS processes (`subprocess.Popen`, own process group), started behind a barrier (each waits for a file/`pg_advisory` gate row), outputs collected, hard timeouts, killpg on teardown.
| ID | Scenario | Expected |
|---|---|---|
| CC1 (PG-LK1, C1) | 2 × `migrate --scope framework` on an empty DB | both exit 0; every framework revision applied **exactly once** (`alembic_version` = head; log table/`pg_stat_user_tables.n_tup_ins` for version row show one insert per revision); schema identical to a single run (catalog diff) |
| CC2 | 4 and 8 × `migrate --scope framework` (C2) | same; bounded wall time (≤ configured lock waits) |
| CC3 | 2 × `migrate --scope project` | both exit 0; each project revision once (`fmf_test_log` count = 1); no duplicate table/constraint errors |
| CC4 | framework + project `migrate --scope all` started together (4 runners mix `--scope framework`, `--scope project`, `all`) | serialised by the shared key; all exit 0 or the project runner reports its unmet requirement **only** if it ran before the framework revision (then a re-run succeeds); final state = full head of both scopes; never both scopes written concurrently (observed: at most one granted advisory lock) |
| CC5 (PG-LK4, C4) | `migrate` vs `rollback --scope project --steps 1` started together | serialised; final state is one of the two valid outcomes (migrated-then-rolled-back or rolled-back-then-migrated), no crash; if the rollback waited, the **expected-current guard** fires with its documented message and nothing is changed |
| CC6 | Expected-current guard under concurrency: runner R1 confirms rollback target from state S, a second `migrate` advances state while R1 waits for the lock | R1 aborts with "database changed while waiting" and changes nothing |
| CC7 | Multiple independent application instances: 3 app processes (create_application + startup migrate if any / `db:check`) plus 2 migrate runners against the same DB | app connections unaffected by the lock (no advisory use); runners serialise; no app error |
| CC8 | Lock waiting and timeout under load: 1 holder (`slow` revision 20 s), 3 waiters with `MIGRATION_LOCK_TIMEOUT=2` | the 3 waiters fail ≈2 s with the lock-timeout message, exit 1, nothing changed; holder finishes; `pg_locks` clean |
| CC9 (C5) | First process killed (SIGKILL) while holding the lock with 2 waiters (timeouts long) | waiters proceed in order, each revision exactly once, schema valid |
| CC10 | Chaos pass: random kill/terminate among 4 runners, repeated 10×, then one clean `migrate` | final state valid (head of both scopes), no duplicate objects, no orphan locks (`pg_locks` advisory = 0), `pg_stat_activity` has no leftover migration backend |
| CC11 | Schema-corruption oracle used by every concurrency test | `pg_dump --schema-only` (run **inside** the PostgreSQL container with `docker exec`) of the final DB equals the schema of a sequentially migrated reference database (normalised) |
| CC12 (C3) | `migrate:status` and `migrate:check` during a `slow` migration | return promptly with correct "pending" data; do not wait (no advisory lock requested); `pg_locks` shows no waiting lock from them |

## 5. D. Rollback safety (`postgres`)
| ID | Scenario | Expected |
|---|---|---|
| RB1 (PG-RB1) | Project rollback `--steps 1` with a failing downgrade (second statement raises) | whole downgrade rolled back; version table unchanged; objects intact; safe message |
| RB2 | Project rollback success, then `migrate` again | consistent; revisions re-applied |
| RB3 | Framework rollback in non-production, range above 0003 (`--steps` to 0004) | succeeds; framework tables of removed revisions gone; exit 0 |
| RB4 | Framework rollback in production (`ENVIRONMENT=production`) | blocked (exit 1, documented message) **before DB access**: PostgreSQL log (`log_connections`) shows **no new connection** from the command and no DDL logged |
| RB5 (P15) | `rollback`/`migrate:reset` crossing `0003` | refused before DDL; `log_statement=ddl` empty for the attempt; version tables unchanged; message names the irreversible revision |
| RB6 | Cross-scope `framework_requires`: applied project revision requires framework 0004; rollback of framework to 0003/0002 | refused before DDL ("requires framework revision … would be undone"); unchanged |
| RB7 (PG-RB2, P14) | Project table with FK to `users.id`; force a framework rollback of 0001 with the tool check bypassed in a test harness only (direct Alembic) | PostgreSQL itself refuses (`DependentObjectsStillExist`/`2BP01`), transaction rolled back, nothing changed — proves the DB backstop |
| RB8 | `migrate:reset --scope project --yes` non-production; production | project reset works; production blocked before DB access |
| RB9 | Failed rollback recovery: kill the rollback process mid-downgrade, then re-run | transaction rolled back, lock released; re-run completes; final = target |
| RB10 (CC6) | Expected-current guard + `--to REVISION` under a concurrent `migrate` | resolved target is absolute; guard fires if state changed |
| RB11 | `rollback --scope all` / invalid scope | exit 2; no connection opened (log evidence) |

## 6. E. Database ownership (`postgres`)
| ID | Scenario | Expected |
|---|---|---|
| OW1 | Project table creation with PostgreSQL types (`TIMESTAMPTZ`, `JSONB`, `NUMERIC`, enum, `server_default`, `BOOLEAN`, `TEXT[]`) via autogenerate then `migrate` | applied; `migrate:check --models` then reports **no** pending operations (no phantom diffs) |
| OW2 (P5) | Autogenerate with framework tables present: ownership filter | generated revision contains no operation on framework tables or version tables; never `drop_table` |
| OW3 | Supported foreign keys: `users.id`, `roles.id` with `ondelete` | created; catalog shows FK; `migrate:check` clean |
| OW4 | Unsupported FK (`queued_jobs.id`) in model and in hand-written revision | `make:migration`/`migrate:check` refuse (MC-MOD-4 / MC-X-6) **before** DDL; nothing created |
| OW5 (P20) | Framework table collision: non-framework table named like a pending framework revision's table (e.g. `queued_jobs`) exists | `migrate` refused by pre-flight (CF-1) before DDL; `migrate:check` reports MC-DB-4; unchanged |
| OW6 | Project revision creating a framework table name | refused statically (MC-X-3) and by pre-flight CF-2 |
| OW7 | Unknown existing tables (created by hand, mapped by nothing) | ignored by autogenerate (no drop); `migrate:check --models` lists them (MC-DB-7 warning); `migrate` unaffected |
| OW8 | Autogenerate guard: DB already contains project tables but no project history | `make:migration` refused with the documented message (guards run on PostgreSQL) |
| OW9 (P4) | Project downgrade drops only project objects | `pg_dump --schema-only` of framework tables identical before/after |
| OW10 | Identifier edge cases: 63-char version table, mixed-case/quoted table in a hand-written revision | `migrate:status`/`migrate:check` read it via quoted identifier correctly |

## 7. F. Validation under PostgreSQL (`postgres`)
| ID | Scenario | Expected |
|---|---|---|
| VC1 (P10) | `migrate:status`, `migrate:history`, `migrate:check` under a read-only role (`CONNECT`, `USAGE`, `SELECT` only) | exit 0 (status reports; check passes); **no write** statement (verified through `log_statement=all` window or `pg_stat_database` tup deltas); `migrate` under that role fails cleanly |
| VC2 | `migrate:check` takes no advisory lock and issues no DDL | `pg_locks` shows none from its backend; DDL log empty |
| VC3 | `migrate:check` never blocks behind a running migration (CC12) | returns while the `slow` migration holds the lock |
| VC4 | `migrate:check --models` on PostgreSQL: dry-run autogenerate clean after migrate; adding a model column ⇒ MC-DB-6 error | as stated |
| VC5 (LK13) | MC-DB-8 diagnostic | name + key equal the observed lock key |
| VC6 | `health` with both scopes against PostgreSQL | pending counts per scope correct |

## 8. G. PgBouncer (`pgbouncer`, transaction pooling)
Configuration under test (generated, no secrets in the template): `pool_mode=transaction`, `default_pool_size=2` (and 1 for PB-POOL1), `max_client_conn=100`, `max_prepared_statements=100` for the primary version, `ignore_startup_parameters=extra_float_digits`, `server_reset_query` empty (transaction mode), `auth_type=scram-sha-256` with generated userlist, admin user `fmf_test_admin` (console only). All assertions on pooler state use the admin console (`SHOW POOLS`, `SHOW SERVERS`, `SHOW CLIENTS`, `SHOW STATS`, `SHOW VERSION`) and PostgreSQL's `pg_stat_activity`.
| ID | Scenario | Expected |
|---|---|---|
| PB-1 (C6a, PB-LK1) | `migrate --scope all` through PgBouncer; plus 4 concurrent runners | success; exactly-once application; schema equals direct-connection reference (CC11 oracle); lock path used (LK1 probe through the pooler) |
| PB-2 (C6d) | Within one migration transaction, `pg_backend_pid()` recorded before `SET LOCAL`, after `pg_advisory_xact_lock` and in a later revision statement | **constant** while another client runs other transactions through the same pool |
| PB-3 | Lock release after commit and after rollback through PgBouncer (LK2, LK9 repeated) | no advisory lock remains; next client (possibly reusing the same server connection) acquires immediately |
| PB-4 (C6b, PB-LK2) | **Negative control, test-only code:** a helper takes a *session-level* `pg_advisory_lock` on one client connection through the pooler and releases/inspects from another client | demonstrates the session-lock hazard (lock stays on a server connection that another client may receive / unlock fails to match); documents why the product uses xact locks. Asserts the product source still contains no session locks (grep guard) |
| PB-5 (P18, MX13) | Connection reuse across transactions: client 1 runs a migration (`SET LOCAL lock_timeout`), client 2's next transaction on the same server connection (pool size 1) | `SHOW lock_timeout` is the server default; `SET LOCAL` did not leak. Contrast: a test-only plain `SET` (session) *does* persist across clients' transactions in transaction mode — documented as the reason migrations use `SET LOCAL` only |
| PB-6 | Multiple application connections through the pooler (30 clients, pool 2) running ordinary ORM sessions while a `slow` migration holds a server connection | app clients continue (served by the remaining server connection) or queue as per pool size; no error other than documented `query_wait_timeout`; with `default_pool_size=1` documented starvation behaviour is asserted (clients wait; no deadlock; migration completes) |
| PB-7 (PB-1 timeouts, C6e) | Lock timeout through the pooler: external transaction holds the xact lock; `MIGRATION_LOCK_TIMEOUT=2` | waiter fails after ≈2 s with the lock-timeout message; both version tables unchanged; PgBouncer `SHOW SERVERS` shows no stuck server in `active` afterwards |
| PB-8 | DDL lock timeout through the pooler (LK5 repeated) | same as LK5 |
| PB-9 (P22) | Same database through three routes: direct, PgBouncer alias (alias name ≠ real name), different host spellings | the **same** key (`current_database()` is the server's real name, not the pooler alias), instances serialise across routes (LK7 across routes) |
| PB-10 (C6f) | `migrate:status` / `migrate:check` through PgBouncer while a slow migration runs | return without blocking; read-only role variant (P10) passes through the pooler |
| PB-11 | Connection loss and recovery: (a) `pg_terminate_backend` of the migrating server connection; (b) PgBouncer `KILL <db>`/`RECONNECT` on the admin console mid-migration; (c) `docker restart` of the PgBouncer container mid-migration | migration fails with a safe message (no URL/driver text), transaction rolled back, lock released, version unchanged; after the pooler is healthy again a re-run succeeds; no orphan advisory locks |
| PB-12 | Migration timeout behaviour: pooler `query_timeout`/`idle_transaction_timeout` (PgBouncer ≥ 1.21 setting) set below a `slow` revision's duration | migration aborted by the pooler is reported as failure, rolled back, lock released; documented guidance: keep pooler timeouts above the longest revision or run migrations on a direct connection |
| PB-13 | `query_wait_timeout` exhaustion: pool size 1 held by a long transaction, a second migration/`status` client | second client fails/waits per config with a safe message; no hang beyond the timeout |
| PB-14 (C6c) **PS1** | psycopg 3 default settings through PgBouncer ≥1.21 with `max_prepared_statements>0`: run the Phase 3.5/3.4 command set and a loop executing one statement ≥ 10× (past `prepare_threshold=5`) | works (prepared statements handled by the pooler) |
| PB-15 **PS2** | Negative control: same loop through PgBouncer < 1.21 **or** `max_prepared_statements=0` with default psycopg settings | reproduces the failure class (`prepared statement … does not exist` / `already exists`) — *if the failure does not reproduce, record that and drop the requirement* |
| PB-16 **PS3** | Same as PS2 with `?prepare_threshold=0` in the URL (documented remedy) | works on the older/limited pooler |
| PB-17 | Migration command set through the limited pooler with **default** settings (the realistic upgrade case) | records whether `migrate`, `migrate:status`, `migrate:check`, `rollback` succeed (few repeated statements) — determines whether C-1 is needed for CLI vs only for the app engine |
| PB-18 | PgBouncer admin console is never reachable by migration code and uses a separate generated credential | asserted (connection with app user to `pgbouncer` db refused) |

## 9. Traceability
| Source | Covered by |
|---|---|
| Task A (execution) | MX1–MX16 |
| Task B (locking) | LK1–LK14 (+PB-2, PB-3, PB-7, PB-8) |
| Task C (concurrency) | CC1–CC12 (+PB-1, PB-11) |
| Task D (rollback) | RB1–RB11 |
| Task E (ownership) | OW1–OW10 |
| Phase 3.5 gaps (P10, C6f, MC-DB-8, `compare_metadata` on PG) | VC1–VC6, PB-10 |
| PgBouncer section 3 | PB-1…PB-18 |
| Docker/isolation sections 4–5 | I1–I12 |
| Phase 3.1 ids | P1–P22, C1–C6f, I1–I3 mapped inline; Phase 3.4 skeleton ids PG-LK1…LK6, PG-RB1/2, PG-X1, PB-LK1/2 mapped inline |

## 10. Execution order and exit criteria
1. I-tests (no PostgreSQL needed beyond Docker) → 2. PostgreSQL smoke → 3. MX, LK, RB, OW, VC → 4. CC → 5. PgBouncer PB → 6. repetition ×10 of LK/CC/PB timing tests → 7. secondary PostgreSQL majors (MX, LK1–LK4, CC1, RB4 subset) → 8. full Docker-free regression (`pytest tests`, build, twine, packaging).
**Exit:** every row has a recorded result; zero skips; zero failures (or each failure documented with evidence and minimal fix awaiting approval); cleanup proof empty; report states exact counts per marker and the PostgreSQL/PgBouncer versions actually used. **Not claimed anywhere until actually executed.**
