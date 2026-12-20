# STEP 9 – Phase 3.6: PostgreSQL & PgBouncer Integration Testing — Status Report (INTERIM — BLOCKED)

**Status: BLOCKED at Stage 1. The Docker daemon is not reachable by the current user, so no container, PostgreSQL or PgBouncer was started and
NO PostgreSQL or PgBouncer integration test was executed. Nothing about PostgreSQL/PgBouncer behaviour is claimed verified. Phase 3.6 is not approved or complete.**

## 1. Stage 1 findings (actual commands run)
| Check | Result |
|---|---|
| Docker CLI | present: `/snap/bin/docker`, v29.10.0 |
| Context / endpoint | `default` → `unix:///var/run/docker.sock`; `DOCKER_HOST` unset (local) |
| Daemon access | **`permission denied while trying to connect to the docker API`** (every `docker version/info/ps/images` call) |
| Cause | `/var/run/docker.sock` is `srw-rw---- root:root`; the current user (`uid 1000`) is in neither `root` nor a `docker` group (no `docker` group exists); `systemctl is-active docker` = inactive (the snap daemon provides the socket) |
| Developer PostgreSQL | a listener exists on `127.0.0.1:5432`; **it was never connected to** (`ss` listing only) |
| Revisions 0001–0007 hashes | identical to the Phase 3.4/3.5 baseline (`docs/phase-3-6/revision_hashes_before.txt`) |

I did not use `sudo`, add the user to a group, change socket permissions or start a daemon: granting Docker access is root-equivalent and a
system/security change that is yours to make. **Owner action needed:** give this user access to the Docker socket (e.g. create/join the `docker` group
and re-login, or run the commands below yourself), then tell me to continue.

## 2. Implemented and verified WITHOUT Docker (Stage 1 and 2 logic)
* `tests/integration/guards.py`: disposable-target guard (only `127.0.0.1`/`localhost`, ports published by this run, never 5432, `fmf_test_` db/role names; PgBouncer console only with an explicit flag), secret/URL redactor, environment scrub, run-id/secret generation.
* `tests/integration/docker_env.py`: Docker-CLI harness (`DockerCLI`, `preflight`, `container_args` security profile, `select_reapable`/`reap`/`leftovers`, `DockerStack` with PostgreSQL on tmpfs, generated SCRAM credentials via env-file, explicit PgBouncer database entries + RELOAD, health waits, destroy by id). **`DockerStack.create()`, PgBouncer start and port discovery have never run against a real daemon.**
* `tests/integration/docker/{images.lock,Dockerfile.pgbouncer}`: `images.lock` is deliberately **UNSET** (image digests, PgBouncer version and tarball SHA-256 are not pinned yet and I did not guess them); `lock_problems` makes the gate fail until they are pinned. The Dockerfile builds PgBouncer from a checksum-verified upstream tarball. Unbuilt.
* `tests/conftest.py`: `--run-integration` gate (preflight → exit 3; skips become failures; repeat option) and the default-run notice (deselect, not skip); `pytest.ini` markers `postgres`, `pgbouncer`, `docker_infra`; `tools/run_integration_tests.py` (`--preflight`, `--reap [--all]`, gate).
* `docs/integration-testing.md`.
* `tests/test_phase36_infra.py` — **23 tests, all executed and passed** (Docker faked): guard refusals incl. developer default `localhost:5432/fastapi_learning`, env scrub, redaction (a real bug was found and fixed: secrets were replaced before URLs), container profile (no mounts/volumes/privileged/host network/socket, `127.0.0.1::port`, secrets only via env-file), reaper selection (label AND prefix, by id, TTL/dead pid, never prune), preflight failures (missing CLI, permission denied with remedy, daemon down, remote context), unpinned lock, the real tool exits 3 without Docker, and the default-run notice.
* The real gate preflight on this machine was exercised by the same code path and reports the permission problem with its remedy (exit 3), i.e. the gate fails loudly rather than skipping.

## 3. NOT done (blocked by Docker access)
Stage 2 execution (containers), Stage 3 PostgreSQL tests (MX/LK/CC/RB/OW/VC), Stage 4 PgBouncer tests (PB-*), Stage 5 conditional-fix triage (C-1…C-4: **not triggered, no evidence exists**), Stage 6 matrix (PG 16/15/18, PgBouncer 1.21+/1.20) and 10× repetitions, cleanup proof, PostgreSQL/PgBouncer versions and image digests, lock observations, timings. The PostgreSQL/PgBouncer test modules were deliberately **not written yet**: tests that cannot be executed cannot be validated, and I will write them against the running stack so each one is proven. The 11 Phase 3.4 skeleton skips remain unchanged.

## 4. What I need from you
1. Docker socket access for this user (see above), or run `python tools/run_integration_tests.py --preflight` yourself and tell me the outcome.
2. Pins for `tests/integration/docker/images.lock`: PostgreSQL 16/15/18 image references (preferably `@sha256:` digests), the PgBouncer base image digest, the PgBouncer version (≥1.21) and the **tarball SHA-256 from the upstream download page** (I cannot verify it from here; please supply it or approve me fetching it with my own verification). The 1.20 control needs its own version/checksum.

## 5. Regression state
See §6 (appended after the full run).

## 6. Regression (executed)
* Full Docker-free suite (`docs/phase-3-6/final/full_suite.log`): **2704 passed, 0 failed, 26 skipped** (204.9 s) — previous 2681 + the 23 new infrastructure tests; the 26 skips are the pre-existing ones (11 are the Phase 3.4 PostgreSQL skeleton).
* `compileall`: rc 0. Migrations 0001–0007 SHA-256: all 7 OK. No source file under `src/` was modified in this phase; no migration revision was touched; no session-level lock was introduced.
* Build/twine/packaging/ZIP were **not re-run** in this interim state (nothing under `src/` changed since the Phase 3.5 run); they will be re-run in the final verification once the gate has executed.
* PostgreSQL / PgBouncer: **NOT TESTED.**
