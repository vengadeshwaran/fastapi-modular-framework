# STEP 9 – Phase 3.6: PostgreSQL & PgBouncer Integration Testing — Architecture Review

Status: **PLAN REVIEW ONLY.** Nothing implemented; no source, migration revision, test or config changed; no migration run; no Docker container started; no database contacted. Phases 3.1–3.5 are treated as approved; Phase 3.6 is not complete. See `STEP_9_PHASE_3_6_IMPLEMENTATION_PLAN.md` (sections referenced as IP §n) and `STEP_9_PHASE_3_6_TEST_PLAN.md` (ids as TP).

## 1. Current implementation findings (verified in the code, not only in reports)
1. **Lock design is transaction-scoped and pooler-friendly on paper:** `SET LOCAL lock_timeout` → `SELECT current_database()` → `pg_advisory_xact_lock` → `SET LOCAL lock_timeout`, all inside `context.begin_transaction()`; one key for both scopes/directions; identity from the server. No session lock in `src` (guarded by a grep test). (`migrations/runtime.py`)
2. **Never run on PostgreSQL:** every Phase 3.2–3.5 test used SQLite, where the lock is a no-op. The lock path, the `55P03` translation, the expected-current guard under contention and `MC-DB-8` are verified only by stubs/reading.
3. **DDL-lock-timeout is not specially handled:** only a `55P03` from the lock statement becomes `MigrationLockTimeoutError`; one raised by a later DDL statement follows the generic failure path (message quality and secret safety unobserved).
4. **Prepared statements are unconfigured:** nothing in `src` sets psycopg `prepare_threshold`; the application engine is long-lived (`QueuePool 5+10`, `pre_ping`), the migration engine is `NullPool`. Behind a PgBouncer older than 1.21 (or `max_prepared_statements=0`) psycopg 3's automatic server-side prepares can fail; behind ≥ 1.21 with prepared-statement support they should work. Unverified (Phase 3.1 DF-7).
5. **Autobegin ordering in the autogenerate path:** `_autogenerate_guards` inspects the connection before `begin_transaction()`; the upgrade path does not. Effect on PostgreSQL is unobserved (IP F-6).
6. **No test infrastructure for containers exists:** 11 unconditional skips in `tests/postgres`, one marker (`integration`, Redis), no Docker helper, no image lock, no guard. `docker` CLI present (snap, v29.10.0); daemon never contacted.
7. **Default settings point at the developer's PostgreSQL** (`localhost:5432`, db `fastapi_learning`, user `postgres`): any gate test that fails to set a URL would silently hit it. This is the principal safety hazard of the phase and drives the guard design.
8. **Path corrections:** `migration_report.py` lives in `cli/utils/`, `migration_plan.py` in `cli/services/` (no effect).

## 2. Architectural assessment
| Question | Assessment | Evidence status |
|---|---|---|
| Is transaction pooling supported by the current runtime? | **Expected yes** for the lock and `SET LOCAL` (single transaction pins a server connection). Not yet proven. | To be proven by PB-1…PB-9 |
| Does any current behaviour need a fix? | **No defect is established.** Candidate fixes C-1…C-4 (IP §3.3) are conditional on test evidence; each is the smallest change (documentation or message mapping first; a settings flag only if the owner wants prepare behaviour automatic). | Triggers defined |
| Is the approved architecture changed? | No. Lock design, scopes, ownership, version tables and rollback protections are untouched; session locks stay prohibited. | — |
| Is Docker-via-CLI an acceptable harness? | Yes: no new dependency, no host install, easy label/prefix discipline. Cost: more harness code than `testcontainers`; accepted because installing packages is out of bounds. | Q-1 |
| Does a pooler change lock *timeout* semantics? | Possibly: with `default_pool_size` small, a long migration pins a server connection; other clients queue in the pooler (`query_wait_timeout`) rather than at the lock. Documented, tested (PB-6, PB-13), not a code issue. | PB-6, PB-13 |
| Can the pooler alias differ from the database name? | `current_database()` returns the server's real name, so direct and pooled instances share one key (the 3.1 design relies on this). Must be proven. | PB-9, LK14 |

## 3. Proposed changes (summary of IP §2–§3)
* **New harness:** `tests/integration/{docker_env,guards,helpers,conftest}.py`, image/config templates, infra self-tests, `tools/run_integration_tests.py` (gate + reaper), `docs/integration-testing.md`.
* **New tests:** `tests/postgres/*` (execution, locking, concurrency, rollback, ownership, check, robustness), `tests/pgbouncer/*`; the Phase 3.4 skeleton is replaced by real tests (ids kept).
* **Modified:** `pytest.ini` (markers), a root conftest hook (deselect-with-notice, skip→fail in gate mode), docs, `CHANGELOG.md`.
* **Source:** none by default; conditional C-1…C-4 each need separate approval after evidence.

## 4. Docker architecture (summary of IP §2.3)
Per-run (id R) user-defined bridge `fmf_test_R_net`; PostgreSQL container `fmf_test_R_pg` with **tmpfs** data (no volumes, no bind mounts); PgBouncer container `fmf_test_R_pgb` (own build from a checksum-pinned upstream tarball recommended, or digest-pinned third-party image); optional runner container. Ports published only as `127.0.0.1::<container port>` (random host port), never 5432, never `0.0.0.0`, never host networking/privileged. Labels `fmf_test=1`, `fmf_test_run`, `fmf_test_owner_pid`, `fmf_test_created`. Generated scram credentials passed via a short-lived 0600 env-file. Health gates before any test.

## 5. PostgreSQL / PgBouncer version strategy (IP §6)
PostgreSQL primary **16**, secondary matrix 15 and the newest supported major (17 or 18); 14 (EOL Nov 2026) not targeted. PgBouncer primary ≥ **1.21** (prepared-statement support in transaction mode) plus a **1.20 negative control** for PS2. Everything pinned by digest/checksum and printed in the report. Availability of tags/digests is **unverified** until the owner permits pulling/building.

## 6. Security risks (IP §7) — highlights
Developer-database exposure (env scrub + run-owned-port allow-list + 5432 refusal + no `TEST_POSTGRES_URL`); credentials in logs/`ps` (env-file, redactor, `log_statement` enabled after role creation, I11); cleanup deleting foreign containers (label **and** prefix, by id, no prune); stale containers after SIGKILL (pid/TTL reaper); supply chain (digests, own PgBouncer build); host exposure (no mounts, no socket mount); the test-only session-lock negative control must stay in `tests/` (grep guard on `src/`).

## 7. Cleanup strategy (IP §2.5) — summary
In-process `finally`/`atexit`/signal handlers remove recorded ids; start-of-run TTL reaper; `--reap` for dead runs; proof of emptiness (label-filtered `docker ps -a`, `network ls`, `volume ls`) required at the end of every gate run and tested (I2, I9).

## 8. Limitations and honesty notes
* Docker was not contacted while planning, so image availability, snap-Docker behaviour, tmpfs support, port publishing and PgBouncer build feasibility are **assumptions to verify** in S3/S6.
* Timing-sensitive tests (locks, kills, pooler restarts) can be flaky; mitigation is state-based synchronisation and ×10 repetition, but 100 % determinism cannot be promised; any residual flakiness will be reported, not hidden.
* PostgreSQL features (e.g. read-only standby, true replicas) beyond `default_transaction_read_only` and role-restriction are out of scope.
* Version-specific PgBouncer behaviour (prepared statements, `idle_transaction_timeout`) must be re-confirmed on the pinned versions; the negative control may behave differently than assumed (PS2 explicitly allows "does not reproduce").
* A passing gate proves behaviour for the pinned versions and configurations only.

## 9. Deviations from earlier approvals (need confirmation)
| Item | Earlier | Now | Why |
|---|---|---|---|
| Authentication | Phase 3.1 §0.4: `trust` inside isolated network | generated scram-sha-256 credentials | task requires explicit generated credentials; stronger |
| Client tools | run inside containers (§0.4) | unchanged for `psql`/`pg_dump`; migration subprocesses necessarily run on the host and connect via published `127.0.0.1` ports | the code under test is the host CLI |
| Skeleton tests | 11 unconditional skips (Phase 3.4) | replaced by real tests | planned in 3.4; reported as a changed existing test file |

## 10. Risks (project level)
R-1 Docker unavailable/misconfigured on the owner's machine → gate fails by design; mitigated by preflight messages. R-2 image pull/build blocked or digests unavailable → plan stops at S0. R-3 PgBouncer build from source needs build dependencies in the image build (network) → fallback third-party pinned image. R-4 flaky timing tests → state-based waits, repetition. R-5 test run time (concurrency ×10) → separate repetition invocation. R-6 a discovered real defect → only the minimal conditional fix, separately approved, with regression tests; never a change of the lock design. R-7 scope creep (STEP 10, performance, HA) → excluded.

## 11. Implementation sequence (IP §5) and acceptance (IP §8)
S0 approvals → S1 baseline → S2 guards/infra tests (Docker-free) → S3 harness + first Docker use → S4 PostgreSQL stack → S5 PG tests (failing-first) → S6 PgBouncer → S7 concurrency/kill + ×10 → S8 version matrix → S9 docs/report/regression/ZIP. Acceptance: gate green with zero skips and zero failures (or documented, approved fixes), PgBouncer compatibility **proven or failure documented with the smallest fix**, no connection to anything but run-owned containers, cleanup proof empty, versions/digests/counts reported, no session locks, 0001–0007 unchanged, earlier suites green, Phase 3.6 not self-declared complete.

## 12. Decisions requested
| ID | Decision | Recommendation |
|---|---|---|
| Q-1 | Harness: Docker CLI via subprocess, labels + reaper, no new dependency | Approve |
| Q-2 | PgBouncer source: local build from pinned tarball (checksum) vs pinned third-party image; exact versions | Local build; versions confirmed before pulling |
| Q-3 | Generated scram credentials instead of `trust` | Approve |
| Q-4 | Permission to run Docker, pull base images and build (IP-2) | Needed before S3 |
| Q-5 | Per-test PgBouncer databases: config reload vs wildcard entry | Wildcard limited to `fmf_test_*` |
| Q-6 | PostgreSQL matrix (16 primary; 15 and newest as secondary) | Approve |
| Q-7 | Optional runner container (CI parity) | Defer; host venv by default |
| Q-8 | `pytest tests` deselects integration markers with a printed notice | Approve |
| Q-9 | Conditional fixes C-1…C-4 need separate approval after evidence | Approve |
| Q-10 | Running the secondary-version matrix and ×10 repetition inside Phase 3.6 | Approve (separate invocations) |

## 13. Confirmation
**Nothing was implemented or run.** Only these three planning documents were created; no source, revision, test, configuration, Docker object or database was touched, and nothing was installed. Phase 3.6 is not marked complete. Awaiting owner approval and answers to Q-1…Q-10.
