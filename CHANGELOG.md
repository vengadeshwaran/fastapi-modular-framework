# Changelog

All notable changes are recorded here. The project follows [Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.
The single version source is `src/fastapi_modular_framework/_version.py`.

**Release state:** nothing has been published. No version of this project exists on PyPI, and no Git tag or GitHub release has been created.

## [Unreleased]

Changes after the 0.1.0 draft below. (none yet)

## [0.1.0] - Unreleased (DRAFT – not published, no release date)

First public release, in preparation. Entries are taken from the development history further down and from the Phase 10.x work; the date is set only when the release is actually published.

### Features
- Installable distribution `fastapi-modular-framework` (import package `fastapi_modular_framework`, `src/` layout) with the `fastapi-modular` executable (same command registry as a project's `manage.py`).
- Module system with one pip extra per module (`database`, `auth`, `cache`, `events`, `queue`, `scheduler`, `notifications`, `storage`, `rate-limiting`), optional integrations (`redis`, `s3`, `templates`, `fcm`) and tooling extras (`test`, `dev`).
- Bundled migrations and project templates as package data; the migration service works without an `alembic.ini`.
- Generated projects depend on the installed framework (`fastapi-modular-framework[...]>=0.1.0,<0.2.0`; while the framework is 0.x the range is the running minor series).
- Module-aware `health` and driver-aware `database` dependency checks; module configuration errors are reported as such; `make:*` generators write into the project's own package.

### Security improvements
- Dependency floors raised after the Phase 10.5 audit: `PyJWT>=2.15.0`, `Jinja2>=3.1.6` (also written into generated projects).
- `SECURITY.md` (reporting instructions); repository and Git history scanned for secrets (no real credentials found); dependency vulnerability audit of the resolved set (clean).

### Developer tooling
- Opt-in PostgreSQL / PgBouncer integration gate (`python tools/run_integration_tests.py`, disposable rootless-compatible Docker containers,
  nothing touches a developer database); plain `pytest tests` stays Docker-free. See `docs/integration-testing.md`. "Running behind PgBouncer" notes in `docs/migration-packaging.md`.
- GitHub Actions CI (`.github/workflows/ci.yml`): Docker-free suite on Python 3.12/3.13/3.14, wheel/sdist build, `twine check`, licence check (`tools/check_dist_license.py`) and `tools/verify_packaging.py`. Not yet executed on GitHub.
- `.github/dependabot.yml`, issue and pull request templates, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`.

### Packaging and distribution
- Apache-2.0 `LICENSE`; licence metadata in `pyproject.toml` (`license = "Apache-2.0"`, `license-files`); `LICENSE` in both the wheel and the source distribution; build requirement `hatchling>=1.27.0`.
- Project URLs and author (`Vengadeshwaran`) in the package metadata.
- The source distribution excludes historical phase logs and evidence (they remain in the repository); `docs/third-party-licenses.md` added.
- `README.md` rewritten as a project overview and quick start with absolute GitHub links; the long per-module text moved to `docs/framework-reference.md`.

### Known limitations
- Only Python 3.14.4 has been executed; 3.12 and 3.13 are supported by declaration and CI only.
- The PostgreSQL/PgBouncer gate is not part of CI. No `py.typed` marker.

## Development history (before the first public release)

The sections below are preserved from the development history. The milestone that was labelled "1.0.0" and dated 2026-12-18 was an internal
development milestone: it was **never published, tagged or released**, and was superseded by the first public version number 0.1.0 (Phase 10.6 owner decision).
Where it mentions "1.0.0" or `>=1.0.0,<2.0.0`, read the version the project had at the time.

### Internal milestone previously labelled 1.0.0 (2026-12-18, not released)

#### Added
- Installable distribution `fastapi-modular-framework` (import package `fastapi_modular_framework`, `src/` layout, Hatchling).
- Extras per module (`database`, `auth`, `cache`, `events`, `queue`, `scheduler`, `notifications`, `storage`, `rate-limiting`),
  optional integrations (`redis`, `s3`, `templates`, `fcm`) and tooling (`test`, `dev`).
- `fastapi-modular` executable (same command registry as a project's `manage.py`).
- Bundled migrations and templates as package data; the migration service works without an `alembic.ini`.
- Generated projects depend on the installed framework (`fastapi-modular-framework[...]>=1.0.0,<2.0.0`).

#### Changed
- The framework namespace is `fastapi_modular_framework` (was `app`). `FRAMEWORK_PATH` and `framework.py` are gone.
- Migration `0003` imports `fastapi_modular_framework.core.security` (import path only; revision, behaviour and order unchanged).

#### Fixed (1.0.0 final corrections)
- Project root detection no longer depends on an `app/` directory: the application package is read from
  `[tool.fastapi-modular] package` in the project's `pyproject.toml` (generated projects), the framework checkout is recognised by its
  `src/fastapi_modular_framework` package, legacy `app/` projects keep working, and older generated projects are discovered by shape.
- `make:*` generators write into, and import from, the project's own package (for example `blog_api/controllers`), never `app/`.
- `health` is module-aware: core-only projects need no database, auth, scheduler or integration packages; each active module and
  selected driver (Redis, S3, FCM, templates) is checked and a missing package is reported with the `pip install` extra to use.
- A module configuration error (for example a selected driver whose package is missing) is reported by the CLI as such instead of a
  misleading settings-factory message.
- The `database` dependency check is driver-aware: `psycopg` is required only for `postgresql+psycopg` URLs (the default), not for SQLite.
