# STEP 9 – Phase 3.6: PostgreSQL & PgBouncer Integration Testing — Implementation Plan

Status: **PLAN ONLY.** Nothing implemented; no source, revision, test or configuration changed; no migration, container, Docker command or database
connection was run or opened for this plan (only files were read). Phases 3.1–3.5 are treated as approved (owner statement). Phase 3.6 is not complete.
Companions: `STEP_9_PHASE_3_6_TEST_PLAN.md`, `STEP_9_PHASE_3_6_ARCHITECTURE_REVIEW.md`. Constraints carried over from Phase 3.1 (OD-2, IP-1…IP-3, §0 gates) are applied unchanged unless a deviation is called out.

## 1. Current implementation findings (read from the code)
| # | Finding | Evidence |
|---|---|---|
| F-1 | Locking is transaction-scoped: inside `context.begin_transaction()` the runtime issues `SET LOCAL lock_timeout`, `SELECT current_database()`, `SELECT pg_advisory_xact_lock(CAST(key AS bigint))`, `SET LOCAL lock_timeout` (DDL value). No session-level lock exists; a source-grep test already enforces it. | `migrations/runtime.py` `acquire_migration_lock`, `run_environment` (lines ~89–110, 265–274) |
| F-2 | One key for both scopes and both directions: `sha256(namespace + server-reported current_database())[:8]` as signed 64-bit. Identity is read inside the transaction, not from the URL. | `advisory_lock_key`, `LOCK_NAMESPACE` |
| F-3 | Lock-wait timeout (SQLSTATE `55P03` during the lock statement) is translated to `MigrationLockTimeoutError`. **A `55P03` raised later by DDL (DDL lock timeout) is not translated here**; it surfaces through the generic failure path. Its message/exit code/secret-safety on PostgreSQL has never been observed. | `acquire_migration_lock` except-branch only; `MigrationService._run` |
| F-4 | The runtime opens its migration connection with `engine_from_config(..., poolclass=NullPool)` (one connection per scope upgrade). Status/history/preflight/check use separate short connections through `temporary_engine()` (QueuePool `pool_size=5, max_overflow=10` on PostgreSQL, `pool_pre_ping`). | `runtime.py:269`, `database/session.py:24-30`, `cli/services/database.py:89` |
| F-5 | **No psycopg-3 prepared-statement setting exists** (`prepare_threshold` / `connect_args` appear nowhere in `src`). psycopg 3 (installed: 3.3.10) prepares a statement server-side after it has been executed 5 times on a connection. Behind PgBouncer in transaction mode that is safe only with PgBouncer ≥ 1.21 and `max_prepared_statements > 0`; otherwise it fails (`prepared statement … does not exist`). A short-lived migration process rarely repeats a statement 5 times, but the **application** engine (pooled, long-lived) does. Phase 3.1 recorded this as DF-7 / test C6c. Status: **unverified risk**, not a proven defect. | `src` grep; Phase 3.1 Decisions DF-7 |
| F-6 | Autogenerate path calls `inspect(connection)` (`_autogenerate_guards`) **before** `begin_transaction()`, i.e. SQLAlchemy autobegins a transaction first. For `migrate` (upgrade/downgrade) there is no such pre-query, so Alembic opens and commits the transaction itself. Behaviour on PostgreSQL (commit vs. rollback on close, lock scope) has only been verified on SQLite. | `runtime.py:265-274`, `220-238` |
| F-7 | `expected_current` guard runs after the lock, inside the transaction (Phase 3.4); production framework-rollback block, irreversible and requirement pre-flights run **before** any database access. Only SQLite-verified so far. | `migrations/runtime.py`, `cli/services/migrations.py` |
| F-8 | Phase 3.5 `migrate:check` uses `temporary_engine`, SELECT/PRAGMA only, no lock; `--models` prints the lock key (`MC-DB-8`) via `SELECT current_database()` — **stub-tested only**. `_read_versions` quotes the table name through the dialect. `compare_metadata` against PostgreSQL types never run. | `cli/services/migration_validation.py` |
| F-9 | `tests/postgres/test_phase34_postgres_skeleton.py` holds 11 unconditionally skipped specs (PG-LK1…LK6, PG-RB1/2, PG-X1, PB-LK1/2). `pytest.ini` declares only the `integration` marker (Redis). No Docker helper, compose file, Dockerfile, `postgres`/`pgbouncer` marker or fixture exists anywhere in the repository. No `testcontainers`/`docker` Python package is installed; the `docker` CLI exists at `/snap/bin/docker` (v29.10.0; daemon never contacted). | `tests/postgres`, `pytest.ini`, grep |
| F-10 | Settings read `DATABASE_URL` or `DATABASE_HOST/PORT/NAME/USER/PASSWORD` (defaults host `localhost`, port **5432**, db `fastapi_learning`, user `postgres`). A test that forgets to set the URL would therefore silently target the developer's PostgreSQL. | `core/config.py:74-82, 656-670` |
| F-11 | Existing report/JSON modules: the helpers named in the task as `cli/services/migration_report.py` and `migration_plan.py` are actually `cli/utils/migration_report.py` and `cli/services/migration_plan.py` (path correction, no impact). | file tree |

Conclusion: **no source defect is proven**; the runtime *design* is transaction-pooler compatible on paper. Phase 3.6 exists to prove or disprove F-3, F-5, F-6, F-7 and F-8 on real PostgreSQL/PgBouncer. Any fix is conditional (§4) and needs its own approval.

## 2. Test architecture
### 2.1 Layers
* **Control plane** (`tests/integration/docker_env.py`): talks to Docker only through the `docker` CLI via `subprocess` (no new Python dependency; nothing is installed). Creates/inspects/removes only objects it labelled itself.
* **Fixtures** (`tests/integration/conftest.py`): session-scoped `stack` (network + PostgreSQL [+ PgBouncer]), per-test `pg_db` / `pgb_db` (unique database), env scrubbing, guards, report.
* **Probes** (`tests/integration/helpers.py`): `pg_locks`, `pg_stat_activity`, PgBouncer admin console (`SHOW POOLS/SERVERS/CLIENTS/VERSION`), PostgreSQL log parser (redacting), subprocess runner for `migrate`/`rollback`/`migrate:check` with hard timeouts and process-group kill.
* **Tests**: `tests/postgres/` (marker `postgres`) and `tests/pgbouncer/` (marker `pgbouncer`); infrastructure self-tests `tests/integration/test_infra_*.py` (marker `docker_infra`).
* **Entry point** `tools/run_integration_tests.py`: preflight, run, report, `--reap`. This is the *gate*; the plain `pytest tests` stays Docker-free and green.

### 2.2 Mandatory-gate semantics (no silent skips)
* Default `pytest tests` **deselects** `postgres`/`pgbouncer`/`docker_infra` items and prints one explicit line: `N integration tests were NOT run (gate: python tools/run_integration_tests.py)`. This is deselection with a notice, never `skip`.
* With the gate (`--run-integration` or the tool): missing Docker, daemon unreachable, missing pinned image, unhealthy container or a version mismatch ⇒ the session **fails** (non-zero, `pytest.UsageError`/`pytest.exit(returncode=3)`) with a clear message and the exact remedy (`docker pull <image@digest>`). No test in a gate run may be `skip`ped; a conftest hook turns any skip/xfail-strict inside the markers into a failure. Zero executed gate tests ⇒ failed gate (Phase 3.1 §0.6).
* The 11 skeleton tests are converted into real tests (same ids in docstrings/`pytest.mark` ids) — reported as a changed existing test file.

### 2.3 Docker architecture
```
host (pytest, venv; psycopg)                      docker (per run id R = 12 hex)
  127.0.0.1:<random>  ───────────────►  fmf_test_R_pg      postgres:<pinned>  (tmpfs data, no volumes)
  127.0.0.1:<random>  ───────────────►  fmf_test_R_pgb     pgbouncer:<pinned> ──► fmf_test_R_pg:5432  (network fmf_test_R_net, internal)
  (optional) runner container fmf_test_R_run: python image, repo copied read-only into the image build context, on fmf_test_R_net
```
* **Network:** user-defined bridge `fmf_test_R_net`; no `--network host`, no `--privileged`, no `--cap-add`, `--security-opt no-new-privileges`, `--cap-drop ALL` where the image allows, `--read-only` + tmpfs for `/tmp`/run dirs where possible, memory/CPU/pids limits.
* **Ports:** published as `127.0.0.1::5432` and `127.0.0.1::6432` (Docker picks a random free host port; read back with `docker port`). Host port 5432 is never requested and a guard rejects it even if Docker were to assign it; fixed ports are never requested at all. Never `0.0.0.0`.
* **Storage:** PostgreSQL data on a container **tmpfs** (`--tmpfs /var/lib/postgresql/data`): no host mount, no named volume, vanishes with the container. No bind mounts at all. Config files are injected with `docker cp`/`docker exec` or baked into a locally built image, not bind-mounted.
* **Names & labels:** every object: name prefix `fmf_test_<R>_…`, labels `fmf_test=1`, `fmf_test_run=<R>`, `fmf_test_owner_pid=<pid>`, `fmf_test_created=<epoch>`. Roles/databases prefixed `fmf_test_`.
* **Credentials:** random per run (`secrets.token_hex(16)`), passed to containers through a 0600 temporary `--env-file` that is deleted right after `docker create`/`start` (never `-e` on the command line, so they are not in `ps`); authentication `scram-sha-256` (PostgreSQL ≥ 14 default) and PgBouncer `auth_type=scram-sha-256` with a generated `userlist.txt` written inside the container. *This tightens Phase 3.1's "trust inside the isolated network" per the new requirement for explicit generated credentials; the owner should confirm (Q-3).* Credentials never appear in test output: logs and failure reports pass through a redactor that replaces the password, user and any `postgresql://…@` URL.
* **Health checks:** PostgreSQL: `pg_isready` via `docker exec` + a real `SELECT 1` through the published port using the generated credentials; PgBouncer: admin console `SHOW VERSION` and a `SELECT 1` through the alias; both with a bounded wait (default 60 s) and logs (redacted) attached to the failure.
* **Pinning / versions:** see §6.

### 2.4 Test isolation and safety (summary; detailed in the test plan §0)
1. Gate tests never read `DATABASE_URL`/`DATABASE_*`/`PG*`/`TEST_POSTGRES_URL`: an autouse fixture removes them from `os.environ`, sets `PGSERVICEFILE`/`PGPASSFILE` to a non-existent path, clears `get_settings` caches, and exports only the generated URL to the child process it starts.
2. **Target guard** (`guards.assert_disposable_target(host, port, database, user)`): host must be exactly `127.0.0.1`/`localhost`, port must be one of the ports **this run's `DockerStack` published** (a dict it owns), never 5432 (even if it were ours), database and role must start with `fmf_test_`, and the container must carry our label (verified with `docker inspect`). Every connection factory and every subprocess environment is built through it. Guard unit tests (I1) prove refusal of the developer's default URL.
3. Per-test unique database `fmf_test_<R>_<n>` created with `CREATE DATABASE … TEMPLATE template0` and dropped (`WITH (FORCE)`) in teardown; PgBouncer alias database per test is added through its config + `RELOAD` (or a wildcard `* = host=…` entry limited to `fmf_test_*` via `auth_dbname` restrictions — decision Q-5).
4. Parallel execution: state is keyed by run id R and per-test database; the lock key is per database, so concurrent test processes do not share migration state or locks. `pytest-xdist` is not installed and will not be installed; a second pytest process (another R) is safe by construction.
5. Interrupted runs: see §2.5.

### 2.5 Cleanup strategy
* **In-process:** a `finally`/`atexit`/session-finish hook plus `SIGINT`/`SIGTERM` handlers call `stack.destroy()`: `docker rm -f` **by container id**, `docker network rm` by id — only ids recorded at creation and re-verified to carry label `fmf_test_run=R`.
* **Crash/SIGKILL recovery:** `python tools/run_integration_tests.py --reap` lists objects with label `fmf_test=1` **and** name prefix `fmf_test_`, and removes those whose `owner_pid` no longer exists or older than a TTL (default 2 h), printing exactly what it removes. `--reap --all` removes every `fmf_test` object after an interactive confirmation. The reaper never touches an object lacking *both* the label and the name prefix, and never runs `docker system prune`.
* **Start of every run** runs the TTL reaper first (stale leftovers cannot make a run flaky), and **end of run** asserts that zero objects with its run id remain (test I2).
* Child processes (migrate subprocesses) run in their own process group with a hard timeout; the harness `killpg`s survivors on teardown.

## 3. Files
### 3.1 New
| File | Purpose |
|---|---|
| `tests/integration/__init__.py`, `docker_env.py`, `guards.py`, `helpers.py`, `conftest.py` | harness (§2) |
| `tests/integration/docker/Dockerfile.pgbouncer`, `pgbouncer.ini.tmpl`, `postgres.conf.tmpl`, `Dockerfile.runner` (optional) | images/config (no secrets in them) |
| `tests/integration/test_infra_*.py` | I1–I10 infrastructure self-tests |
| `tests/postgres/conftest.py` (marker wiring), `test_pg_execution.py`, `test_pg_locking.py`, `test_pg_concurrency.py`, `test_pg_rollback.py`, `test_pg_ownership.py`, `test_pg_check.py`, `test_pg_robustness.py` | PostgreSQL gate |
| `tests/pgbouncer/__init__.py`, `conftest.py`, `test_pgb_pooling.py`, `test_pgb_locking.py`, `test_pgb_concurrency.py`, `test_pgb_recovery.py` | PgBouncer gate |
| `tools/run_integration_tests.py` | entry point: preflight, run, report, `--reap`, `--pull` |
| `docs/integration-testing.md` | how to run, requirements, safety, troubleshooting |
| `STEP_9_PHASE_3_6_REPORT.md`, `docs/phase-3-6/*` | delivery (versions, counts per marker, logs) |

### 3.2 Modified
| File | Change |
|---|---|
| `pytest.ini` | markers `postgres`, `pgbouncer`, `docker_infra`; strict markers unchanged |
| `tests/conftest.py` (or new root `conftest` hook) | deselect-with-notice for integration markers unless opted in; skip→fail conversion in gate mode |
| `tests/postgres/test_phase34_postgres_skeleton.py` | replaced by real tests; scenario ids retained as traceability (reported) |
| `docs/migration-packaging.md`, `README.md` (short), `CHANGELOG.md` | "Running behind PgBouncer", requirements, integration-test instructions |
| `tools/verify_packaging.py` | none planned (packaging does not need Docker) |

### 3.3 Source changes — **conditional only**, each needs a separate approval after evidence
| Candidate | Trigger | Minimal fix |
|---|---|---|
| C-1 `database/session.py` (and `temporary_engine` path) | test `PB-PS` shows the app/engine fails behind PgBouncer (<1.21 or `max_prepared_statements=0`) with default psycopg settings | smallest: **document** `?prepare_threshold=0` in `DATABASE_URL` (no code). If the owner wants it automatic: a settings flag (e.g. `DATABASE_PREPARE_THRESHOLD`, default unchanged) passed via `connect_args={"prepare_threshold": …}` for PostgreSQL only |
| C-2 `migrations/runtime.py` / `cli/services/migrations.py` | `PG-LK3` shows the DDL-lock-timeout error is unfriendly or leaks driver text | map SQLSTATE `55P03` raised during a revision to the same safe `MigrationLockTimeoutError` wording ("a table lock was not obtained within MIGRATION_DDL_LOCK_TIMEOUT") — message mapping only; lock logic untouched |
| C-3 `migrations/runtime.py` `_autogenerate_guards` | PG test shows autobegin changes commit/lock behaviour for autogenerate | move the guard inside the transaction block or end the autobegun transaction before `begin_transaction()` |
| C-4 `cli/services/migration_validation.py` | `MC-DB-8` key ≠ observed `pg_locks` key, or `compare_metadata` yields phantom operations on PG types | fix specific cause; add ownership-filter/type-comparison exceptions only with evidence |
No planned change touches migration revisions 0001–0007, the lock design, or approved architecture. Adding any session-level lock is excluded.

## 4. PgBouncer compatibility conclusion (current state)
By construction the lock path is transaction-pooler safe: all four lock statements run in **one transaction**, which PgBouncer pins to **one server connection** until commit/rollback; `SET LOCAL` and `pg_advisory_xact_lock` therefore share a backend; nothing session-scoped is used. Unproven aspects (F-3, F-5, F-6) are tested, not assumed. **No runtime problem is established today, so no fix is proposed as required**; C-1…C-4 are contingent. Phase 3.1 DF-7 (prepared statements) is resolved by test `PB-PS1…PS3` plus documentation, whichever way it falls.

## 5. Implementation sequence
| # | Task | Depends |
|---|---|---|
| S0 | Owner approvals (Q-1…Q-9) incl. image names/digests and permission to pull (IP-2) | — |
| S1 | Baseline: full suite, revision hashes; record Docker/CLI versions (no containers yet) | S0 |
| S2 | Write guards + infra self-tests first (pure-Python tests of the guard, redactor, reaper selection logic using fake `docker inspect` JSON — no Docker needed) | S1 |
| S3 | `docker_env.py`, `run_integration_tests.py` preflight/reaper; run infra tests I1–I10 against real Docker (**first Docker use**) | S2 |
| S4 | PostgreSQL stack + harness helpers; smoke (`SELECT version()`, health) | S3 |
| S5 | Write all PG tests failing-first (log kept), then run; triage failures → only evidence-backed C-fixes (separately approved) | S4 |
| S6 | PgBouncer image/config + health; PgBouncer tests | S4 |
| S7 | Concurrency/kill/timeout tests (slowest) with stability reruns (×N, record flakiness) | S5, S6 |
| S8 | Version matrix runs (secondary PostgreSQL majors, PgBouncer negative-control version) | S7 |
| S9 | Docs, report with per-marker counts, versions (`SELECT version()`, `SHOW VERSION`, image digests, Docker version), final cleanup proof (`docker ps -a`/`network ls` filtered by label = empty), full regression, build/twine/packaging, ZIP | S8 |

## 6. Version strategy
* **PostgreSQL:** gate primary = one currently supported major (recommended **16**); secondary matrix = the oldest supported (**15**) and the newest supported major (**17**/**18**, confirm availability); PostgreSQL 14 reached end of life in November 2026 and is not targeted. Exact `image@sha256:digest` pinned in `tests/integration/docker/images.lock` and printed in the report. Matrix runs are a separate invocation (`--pg-version`), not part of every run.
* **PgBouncer:** primary ≥ **1.21** (first release with protocol-level prepared-statement support in transaction mode), recommended latest 1.2x patch; one **negative-control** older version (**1.20**) used only for `PB-PS2` (expected to *fail* with default psycopg settings; proves the documented requirement). There is no official PgBouncer image; options (Q-2): (a) build locally from the **pinned upstream source tarball with a pinned SHA-256** on a pinned slim base image (recommended: version certainty, no third-party image trust), (b) a pinned-by-digest third-party image. Nothing is pulled or built before approval.
* **Client stack recorded per run:** psycopg 3.3.10, SQLAlchemy 2.0.59, Alembic 1.20.1 (from the venv).
* Availability of every tag/digest is **unverified** until the owner allows the pull; the plan does not assume it.

## 7. Security risks and mitigations
| Risk | Mitigation |
|---|---|
| Tests hit the developer's PostgreSQL (127.0.0.1:5432 default) | env scrub; positive-allow guard (ports owned by this run only); refuse 5432; no support for `TEST_POSTGRES_URL`; guard self-tests |
| Credentials in logs/process list/artefacts | generated per run; env-file 0600 removed after start; redactor on all captured output; `log_statement=ddl` enabled only **after** roles are created (otherwise `CREATE ROLE … PASSWORD` would be logged); no secrets baked into images or committed files |
| Container exposure | `127.0.0.1` publish only, random ports, isolated bridge network, no privileged mode, capabilities dropped, resource limits |
| Cleanup removing foreign containers | reaper requires label **and** name prefix; removal by id; no prune commands |
| Leftover containers after kill -9 | owner-pid/TTL reaper at next start and `--reap` |
| Host data exposure/modification | no bind mounts, no volumes, tmpfs data; Docker socket never mounted into containers |
| Supply chain (images) | digest pinning, own PgBouncer build from checksum-verified tarball (Q-2), no `latest` |
| Test-only session-lock negative control accidentally shipped | lives only in `tests/`; existing source-grep guard covers `src/` |
| Flaky timing tests | bounded polling on observable state (`pg_locks`, `pg_stat_activity`), never fixed sleeps as synchronisation; repetition runs recorded |
| Snap-packaged Docker (`/snap/bin/docker`) confinement | no host mounts needed; build context inside the project directory; documented |

## 8. Acceptance criteria
1. `python tools/run_integration_tests.py` brings up disposable PostgreSQL (+PgBouncer), runs **all** `postgres`/`pgbouncer`/`docker_infra` tests with **zero skips** and zero failures, and leaves no `fmf_test` container/network (verified by label query).
2. Without Docker (or without an image) the gate **fails loudly** with remedy text; the normal `pytest tests` stays green and prints the not-run notice.
3. No test connected to anything except containers of its own run (guard + log evidence); no connection to port 5432.
4. Every scenario of the test plan has a result; PgBouncer compatibility is **proven or the exact failure documented with the minimal fix proposed**.
5. No session-level advisory lock in `src` (grep guard green); revisions 0001–0007 hashes unchanged; Phase 3.2–3.5 suites unchanged and green.
6. Report lists PostgreSQL/PgBouncer/Docker versions, image digests, per-marker executed/passed/failed/skipped counts, flakiness reruns, unresolved issues.
7. Phase 3.6 is **not** marked complete by the implementer; owner review follows.

## 9. Non-goals
STEP 10; changing the lock design or approved architecture; session-level locks; replacing Alembic; HA/replication beyond the optional read-only-role scenario; performance benchmarking; Kubernetes; Windows/macOS Docker specifics.

## 10. Decisions requested
Q-1 approve the harness design (Docker CLI via subprocess, no new dependency, labels/reaper). Q-2 PgBouncer source (own build from pinned tarball vs pinned third-party image) and exact versions/digests. Q-3 generated scram credentials instead of `trust` (tightening of 3.1). Q-4 permission to pull/build images (IP-2) and run Docker. Q-5 per-test PgBouncer databases mechanism (config reload vs wildcard). Q-6 PostgreSQL matrix (primary 16; secondaries). Q-7 optional runner container (default: tests run on the host venv; runner container only for CI parity). Q-8 deselect-with-notice default for `pytest tests`. Q-9 conditional fixes C-1…C-4 each require a new approval after evidence.
