# First public release – notes (DRAFT, NOT PUBLISHED)

Version: **0.1.0** (owner-approved). Release state: **DRAFT – not published, no tag, no release date.** Publishing approval is still pending.
Every statement below is taken from `CHANGELOG.md`, the README or the Phase 10.x reports; nothing here is new functionality.
The same content is now in `CHANGELOG.md` under `## [0.1.0] - Unreleased (DRAFT …)`; keep both in sync until publication.

## Features
- Application factory and service providers with a dependency-injection container; module system (`core`, `database`, `auth`, `cache`,
  `events`, `queue`, `scheduler`, `notifications`, `storage`, `rate_limiting`) with dependency resolution and one pip extra per module.
- Authentication and RBAC: registration, login, refresh tokens, logout, users and roles; Argon2id password hashing; JWT.
- `fastapi-modular` CLI (same command registry as a project's `manage.py`, 46 commands): project creation, `make:*` scaffolding,
  migrations, health and deployment checks, queue, scheduler, notification, storage and rate-limit administration.
- Migrations for two independent scopes (framework and project) with an advisory lock, rollback protections and `migrate:check`;
  bundled framework revisions `0001`–`0007`; `0003_hash_plaintext_passwords` is irreversible.
- Cache (memory, Redis), events, queue (database, Redis), scheduler (cron, overlap locks), notifications (database, mail, SMS, push),
  storage (local, S3-compatible), rate limiting (memory, Redis).
- Testing utilities (`fastapi_modular_framework.testing`).
- Project generator: generated projects import the installed framework instead of copying it, and require `fastapi-modular-framework>=0.1.0,<0.2.0` (for 0.x the compatible range is the minor series).

## Security improvements
- Production settings are validated at startup; secrets are redacted from output.
- Dependency floors raised after the Phase 10.5 audit: `PyJWT>=2.15.0`, `Jinja2>=3.1.6` (also written into generated projects).
- Notification templates render in Jinja2's `SandboxedEnvironment`.
- `SECURITY.md` with reporting instructions; secret and dependency audit performed (no real credentials found in the repository or history).

## Developer tooling
- GitHub Actions CI (Python 3.12/3.13/3.14 test matrix, build, `twine check`, licence check, packaging verification) – **defined but not yet run on GitHub**.
- Opt-in PostgreSQL 15/16/18 and PgBouncer Docker integration gate (`tools/run_integration_tests.py`; 56 tests, last run in Phase 3.6).
- `tools/verify_packaging.py` (clean-environment installs of six scenarios), `tools/check_dist_license.py`.
- `.github/dependabot.yml`, issue and pull-request templates, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`.

## Packaging and distribution
- Pure-Python wheel and sdist built with Hatchling (`hatchling>=1.27.0`); `LICENSE` included in both; Apache-2.0 declared as a PEP 639 licence expression.
- Bundled migrations and project templates ship as package data; the migration service works without an `alembic.ini`.
- Project URLs (GitHub repository, issues, changelog, documentation tree) in the metadata.
- The sdist no longer contains historical phase logs/evidence (kept in the repository).

## Known limitations (state them in the release)
- Only Python 3.14.4 has been executed; 3.12 and 3.13 are supported by declaration and CI only.
- The PostgreSQL/PgBouncer gate is not part of CI.
- No `py.typed` marker; no lockfile; the project has had no external users or review yet.
