# STEP 9 – Phase 3.6 Report: PostgreSQL & PgBouncer Integration Testing

Status: **implemented and executed; awaiting owner review. Not marked approved or complete.**
Companion: `STEP_9_PHASE_3_6_INFRASTRUCTURE_REPORT.md` (Docker/rootless set-up, checksums, digests), `docs/integration-testing.md` (how to run).
Raw evidence: `docs/phase-3-6/final/` (gate logs, `observations.log`, `stack_*.json`, build/twine/packaging/hash logs).

## 0. Final-cleanup addendum

* Source: **no changes under `src/`; no C-1..C-4 fix was made.** Migration revisions 0001–0007: all 7 SHA-256 hashes re-checked identical to the Phase 3.4 baseline (`revision_hashes_check.log`, 7/7 OK). Test results above are unchanged; nothing was rerun or weakened.
* **F-3 is a non-blocking diagnostic-message improvement** (behaviour is correct: whole scope rolled back, lock released); no fix is required for Phase 3.6.
* **ZIP:** `fastapi-learning.zip` rebuilt without the nested `STEP_9_PHASE_3_1_DESIGN_DOCS.zip`. **Exact entry count: 724** (635 files + 89 directory entries), one project tree at the archive root (`.github`, `docs`, `src`, `tests`, `tools` and root files); no venv/.venv, `.env`, `.git`, `__pycache__`, `.pyc`, `dist`, `build`, `*.egg-info`, `.pytest_cache` or `.zip` entries; `testzip()` and `unzip -t` pass. (The previously uploaded ZIP had 732 entries because it contained that nested ZIP and extra files; it is replaced.)
* Phase 3.6 is **not** marked approved or complete.

## 1. Result in one paragraph

All 56 gate tests (38 PostgreSQL, 18 PgBouncer) passed on the primary stack (PostgreSQL 16.16 + PgBouncer 1.26.2) and on each secondary
stack run as a separate invocation: PostgreSQL 15.20, PostgreSQL 18.7, and PgBouncer 1.20.1 (negative control). The concurrency/timeout
subsets passed 10 of 10 repetitions (PostgreSQL: 120/120; PgBouncer: 70/70). **No production source was changed. None of the conditional
fixes C-1..C-4 was triggered; one finding (F-3, the wording of a DDL-timeout failure) is a candidate for C-2 and needs your decision.**

## 2. Environment actually used

| Item | Value |
|---|---|
| Docker | 29.10.0 rootless (client and server), linux/amd64, gvisor-tap-vsock networking |
| PostgreSQL primary | 16.16, `postgres:16-bookworm@sha256:13549a9e…f27caa` |
| PostgreSQL secondary | 15.20 (`…@sha256:d779f60c…4bd4f7`), 18.7 (`…@sha256:d010eedf…3fcbc0`) |
| PgBouncer | 1.26.2 (primary), 1.20.1 (control), built from checksum-verified upstream tarballs on `debian:bookworm-slim@sha256:8fc23199…29fe2c` |
| Pooler settings | `pool_mode=transaction`, `default_pool_size=2`, `auth_type=scram-sha-256`, explicit database entries (no wildcard), `max_prepared_statements=100` (≥1.21 only) |
| Isolation | every object labelled `fmf_test=1` and named `fmf_test_*`; random loopback ports; no mounts (tmpfs only), no host network, no privileged, `cap-drop ALL`; one database per test; migration CLIs run as separate OS processes from the host venv with a scrubbed environment |
| Developer PostgreSQL on 127.0.0.1:5432 | never contacted (guard rejects port 5432 and any non-owned port) |

Full digests per architecture: `docs/phase-3-6/prep/image_digests.json`; per-run versions: `docs/phase-3-6/final/stack_*.json`.

## 3. Test inventory (all executed)

| File | Tests | Covers |
|---|---|---|
| `tests/postgres/test_pg_execution.py` | 8 | framework-only, project-only, combined (FK to `users`), repeat no-op, atomic partial failure + recovery, older-revision DB, unmanaged-table collision, role without DDL |
| `tests/postgres/test_pg_locking.py` | 12 | lock is one granted advisory xact lock with the expected key and released at commit; not session-scoped; lock timeout; DDL timeout rolls the scope back; `SET LOCAL` replaces and does not leak; both scopes share the key; two databases independent; rollback releases; SIGKILL; `pg_terminate_backend`; `MC-DB-8` key; host spelling |
| `tests/postgres/test_pg_concurrency_rollback.py` | 12 | 2 and 4 concurrent runners (exactly once: 13 `CREATE TABLE`, one `users`, schema identical to a single run), waiters, mixed scopes, rollback queued behind migrate, `migrate:status`/`check` non-blocking, failing downgrade, framework rollback, production refusal, irreversible refusal, FK-blocked framework rollback, reset |
| `tests/postgres/test_pg_ownership_validation.py` | 6 | autogenerate with JSONB/ARRAY/Enum/timestamptz/Numeric/FK then `migrate:check --models` with no phantom drift and a no-op second autogenerate; FK enforcement/cascade; reserved-name collision; unknown tables; read-only role; no URL leakage |
| `tests/pgbouncer/test_pgb_migrations.py` | 18 | transaction-pool mode; full migration equals the direct schema; lock on one server connection and released; 2 and 4 concurrent runners; session-lock negative control; plain `SET` leak vs `SET LOCAL`; lock and DDL timeouts; alias route key; non-blocking status/check; server kill, pooler `KILL`; exhausted pool; rollback/reset; atomic failure; prepared statements |
| `tests/test_phase36_infra.py` + `tests/postgres/test_phase34_postgres_skeleton.py` | 23 + 11 | Docker-free safety/guard tests and scenario-to-test mapping |

## 4. Results

| Run (separate invocation) | Outcome |
|---|---|
| Primary: PG 16.16 + PgBouncer 1.26.2 | 56 passed, 0 failed, 0 skipped, 274 s |
| PostgreSQL 15.20 (+ PgBouncer 1.26.2) | 56 passed, 275 s |
| PostgreSQL 18.7 (+ PgBouncer 1.26.2) | 56 passed, 275 s |
| PgBouncer 1.20.1 (+ PG 16.16) | 56 passed, 272 s |
| 10× PostgreSQL lock/concurrency set (LK4,5,7,9,10,11, CC1–5, CC9 = 12 items) | **120/120**, 12 m 46 s |
| 10× PgBouncer set (PB3,4,6,7,10,12 = 7 items) | **70/70**, 3 m 44 s |
| Docker-free `pytest tests` | 2715 passed, 15 skipped, 56 deselected (with the "NOT run" notice), 388 s; `compileall` clean |

Note: a first repetition attempt failed (216 `KeyError`s) because my `--fmf-repeat` implementation re-ran the same item objects; this was a
harness bug, fixed by parametrizing each repeat. Those results are discarded; the 10× figures above come from the fixed harness.

## 5. Findings (evidence in `observations.log`)

* **F-1 (SIGKILL):** a SIGKILLed migrator's backend keeps running its current statement, so its transaction lock persists until the statement
  ends (6.1 s for a 6 s `pg_sleep`; `client_connection_check_interval` is off by default). Afterwards the lock is released, nothing was
  committed, and the next runner succeeds. Not a framework defect; operational note.
* **F-2 (negative control):** a session advisory lock taken through the pooler outlives the client and blocks a runner that is handed a
  different server connection (a runner on the same connection re-enters it, as advisory locks are re-entrant per backend). Plain `SET`
  leaks across clients (all six later clients saw it). The framework uses `pg_advisory_xact_lock` + `SET LOCAL`, and after a pooled migration
  `lock_timeout` read `0` for every later client.
* **F-3 (non-blocking diagnostic-message improvement; optional C-2):** a DDL lock-timeout (`MIGRATION_DDL_LOCK_TIMEOUT`) expiry is handled correctly (whole scope rolled
  back, version table unchanged, lock released) but is reported as `Migration failed: OperationalError (LockNotAvailable)`, not as the
  friendlier "Another migration is running". Direct and pooled behaviour are identical. A small mapping fix would improve the message; I have
  **not** made it.
* **F-4:** PgBouncer 1.20.1 did **not** reproduce a prepared-statement failure (raw `prepare_threshold=0` loop and the CLI both succeeded), so
  C-1 (`prepare_threshold`) has no evidence behind it. 1.26.2 with `max_prepared_statements` also works.
* **F-5:** with the pool exhausted, a runner waits at the pooler (`cl_waiting=1`) and proceeds once a connection frees; it does not hit the
  lock timeout while queued at the pooler.
* **F-6:** a rollback queued behind a running `migrate` refuses with "The database changed while waiting for the migration lock" and changes
  nothing (expected-current guard works on PostgreSQL).
* **F-7:** production framework rollback is refused with 0 new database connections and 0 `DROP` statements; a rollback through an
  irreversible `0003` is refused before any DDL.
* **F-8:** a framework rollback while a project table references `roles.id` is refused by PostgreSQL (`DependentObjectsStillExist`) and the
  whole downgrade is rolled back.
* Not triggered: C-1 (no evidence), C-3 (autogenerate worked on PostgreSQL), C-4 (no phantom drift, `MC-DB-8` correct).

## 6. Changes to repository files

New: `tests/conftest.py`, `tests/integration/*`, `tests/postgres/test_pg_*.py`, `tests/pgbouncer/*`, `tests/test_phase36_infra.py`,
`tools/run_integration_tests.py`, `docs/integration-testing.md`, `docs/phase-3-6/*`, the three planning documents, the infrastructure report.
Changed existing: `pytest.ini` (markers), `tests/postgres/test_phase34_postgres_skeleton.py` (11 skipped placeholders replaced by a Docker-free
scenario→test mapping), `docs/migration-packaging.md`, `README.md`, `CHANGELOG.md` (PgBouncer notes, `[Unreleased]`).
**`src/` is untouched. Migration revisions 0001–0007: all 7 SHA-256 hashes identical to the Phase 3.4 baseline.**

## 7. Build and packaging

`python -m build` produced the wheel and sdist; `twine check`: both PASSED; migration hash check 7/7 OK; `tools/verify_packaging.py`: all
packaging scenarios PASS (`verify_packaging.log`, exit 0).

## 8. Cleanup proof and the 8-container investigation

After all runs: `docker ps -a`, `docker network ls` and `docker volume ls` filtered by `fmf_test` are empty (0/0; there are no volumes at all). Only
the pinned images remain (3 PostgreSQL, `debian:bookworm-slim`, `fmf_test_pgbouncer:1.26.2`/`1.20.1`).

**Investigation of the 8 unlabelled exited containers** (read-only: `docker ps -a`, `inspect`, `images -a`, `image history`; nothing deleted; full table in
`docs/phase-3-6/final/container_investigation.md`):

* IDs (short): 6ef6b4a51e17, 292c40d4f158, e1f5f72eb6f8, 3613293711f4, d493195a554a, f6c49434e742, aebd9d016fd1, 382803a6fe1c (names `naughty_joliot`,
  `vigilant_allen`, `quirky_lumiere`, `determined_engelbart`, `clever_cerf`, `bold_tu`, `beautiful_pare`, `wizardly_lehmann`).
* All use image `sha256:ef46d84dad7f…` (`<none>:<none>`, an intermediate layer whose history is `ARG PGBOUNCER_SHA256` on `ARG PGBOUNCER_VERSION` on
  `debian:bookworm-slim@sha256:8fc23199…`), created 2026-12-19 14:31 – 2026-12-20 05:04 UTC. Exit codes: 2 (seven) and 100 (`beautiful_pare`).
  No mounts, no volumes, no labels.
* Their command is the `RUN apt-get update && apt-get install … build-essential … curl -fsSL -o /tmp/pgbouncer.tar.gz …` step of
  `tests/integration/docker/Dockerfile.pgbouncer`; exit 100 matches the transient apt DNS failure, exit 2 the `make` failures (pandoc / missing rule).
  **Conclusion: they belong to my failed Phase 3.6 PgBouncer image builds** (classic builder leftovers, hence no `fmf_test` label or name).
* **Deleted after owner approval** ("Delete by id"): exactly those 8 ids were removed with `docker rm <ids>`; afterwards `docker ps -a` is empty. No `docker system prune`, no unrelated object touched. The dangling images `ef46d84dad7f` and `9b293087d4ce` were **not** removed (not part of the approval); the tagged `fmf_test_pgbouncer:*` images and their layers are intact.

## 9. Known limitations

* Single host, rootless Docker with userspace networking; timings (e.g. SIGKILL release, lock waits) are indicative, not benchmarks.
* Migration subprocesses run from the host venv, not a container; PgBouncer `query_wait_timeout`/restart-with-new-port paths are not exercised
  (pool exhaustion and `KILL` are).
* PostgreSQL 15/18 were run with the full suite but only 10× repeated on 16; PgBouncer 1.20.1 is a negative control only.
* `Phase 3.6` is not approved; STEP 10 not started.

## 10. Verification summary (what was actually executed)

See sections 4 and 7; logs: `gate_primary.log`, `gate_pg15.log`, `gate_pg18.log`, `gate_pgb1201.log`, `repeat10_postgres.log`,
`repeat10_pgbouncer.log`, `full_suite.log`, `compileall.log`, `build.log`, `twine.log`, `revision_hashes_check.log`, `verify_packaging.log`.
