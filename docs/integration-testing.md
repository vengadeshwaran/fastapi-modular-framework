# Integration testing: PostgreSQL and PgBouncer (Phase 3.6)

The normal suite (`pytest tests`) is Docker-free. It deselects every test marked `postgres`, `pgbouncer` or `docker_infra` and prints
`NOTICE: N PostgreSQL/PgBouncer integration tests were NOT run`. These tests are **not skipped silently**; they run only through the gate:

```bash
python tools/run_integration_tests.py --preflight   # is Docker usable and are the images pinned? (exit 3 = no)
python tools/run_integration_tests.py               # the gate: no skips allowed, any skip is a failure
python tools/run_integration_tests.py --reap        # remove stale fmf_test_ objects (label AND name prefix, by id, never prune)
```

## Requirements
* A Docker daemon the current user can reach through the local unix socket (for example membership of the `docker` group). Exit status 3 and a remedy
  message are printed otherwise. `DOCKER_HOST` must be unset or `unix://`; the Docker context must be the local `default`.
* `tests/integration/docker/images.lock` must pin `POSTGRES_IMAGE`, `PGBOUNCER_BASE_IMAGE`, `PGBOUNCER_VERSION` and `PGBOUNCER_SHA256`
  (checksum of the upstream tarball). PostgreSQL 16 is primary, 15 and 18 secondary; PgBouncer >= 1.21 primary, 1.20 negative control.

## Safety model
* Tests connect only to containers of their own run: `127.0.0.1` on a Docker-assigned random port (never 5432), roles and databases prefixed `fmf_test_`.
  `DATABASE_*`, `PG*` and `TEST_POSTGRES_URL` of the developer are removed from the environment of every gate test.
* Containers: names/labels `fmf_test_`, user-defined bridge network, PostgreSQL data on tmpfs, no bind mounts, no volumes, not privileged, capabilities
  dropped, no Docker socket inside, credentials generated per run (SCRAM-SHA-256), passed through a short-lived 0600 env-file, redacted from all output.
* Cleanup removes objects **by id** after checking our label and prefix. `docker system prune` is never used.
