# Changelog

All notable changes are recorded here. The project follows [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.
The single version source is `src/fastapi_modular_framework/_version.py`.

## [Unreleased]

### Added
- Opt-in PostgreSQL / PgBouncer integration gate (`python tools/run_integration_tests.py`, disposable rootless-compatible Docker containers,
  nothing touches a developer database); plain `pytest tests` stays Docker-free. See `docs/integration-testing.md`.
- "Running behind PgBouncer" notes in `docs/migration-packaging.md`.

## [1.0.0] - 2026-12-18

### Added
- Installable distribution `fastapi-modular-framework` (import package `fastapi_modular_framework`, `src/` layout, Hatchling).
- Extras per module (`database`, `auth`, `cache`, `events`, `queue`, `scheduler`, `notifications`, `storage`, `rate-limiting`),
  optional integrations (`redis`, `s3`, `templates`, `fcm`) and tooling (`test`, `dev`).
- `fastapi-modular` executable (same command registry as a project's `manage.py`).
- Bundled migrations and templates as package data; the migration service works without an `alembic.ini`.
- Generated projects depend on the installed framework (`fastapi-modular-framework[...]>=1.0.0,<2.0.0`).

### Changed
- The framework namespace is `fastapi_modular_framework` (was `app`). `FRAMEWORK_PATH` and `framework.py` are gone.
- Migration `0003` imports `fastapi_modular_framework.core.security` (import path only; revision, behaviour and order unchanged).

### Fixed (1.0.0 final corrections)
- Project root detection no longer depends on an `app/` directory: the application package is read from
  `[tool.fastapi-modular] package` in the project's `pyproject.toml` (generated projects), the framework checkout is recognised by its
  `src/fastapi_modular_framework` package, legacy `app/` projects keep working, and older generated projects are discovered by shape.
- `make:*` generators write into, and import from, the project's own package (for example `blog_api/controllers`), never `app/`.
- `health` is module-aware: core-only projects need no database, auth, scheduler or integration packages; each active module and
  selected driver (Redis, S3, FCM, templates) is checked and a missing package is reported with the `pip install` extra to use.
- A module configuration error (for example a selected driver whose package is missing) is reported by the CLI as such instead of a
  misleading settings-factory message.
- The `database` dependency check is driver-aware: `psycopg` is required only for `postgresql+psycopg` URLs (the default), not for SQLite.
