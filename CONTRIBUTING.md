# Contributing

Thank you for your interest in FastAPI Modular Framework. Contributions of all sizes are welcome: bug reports, documentation fixes,
tests and features. By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). The project is licensed under the
[Apache License 2.0](LICENSE); by submitting a contribution you agree that it is provided under the same license.

**Security problems must not be reported in public issues.** See [SECURITY.md](SECURITY.md).

## Development setup

Python 3.12 or newer is required.

```bash
git clone https://github.com/vengadeshwaran/fastapi-modular-framework.git
cd fastapi-modular-framework
python -m venv venv && source venv/bin/activate
pip install -e ".[dev]"
pytest -q                 # whole suite; SQLite in memory, no PostgreSQL, no Docker
fastapi-modular --help
```

More detail: [docs/development-installation.md](docs/development-installation.md), [docs/testing.md](docs/testing.md).

## Before you open a pull request

1. Open an issue first for anything larger than a small fix, so the approach can be agreed.
2. Create a branch from `main` and keep the change focused.
3. Add or update tests. Bug fixes should include a test that fails without the fix.
4. Run the suite: `pytest -q`. CI (`.github/workflows/ci.yml`) runs the same Docker-free suite on Python 3.12, 3.13 and 3.14; see [docs/development-installation.md](docs/development-installation.md#continuous-integration) to reproduce it locally.
5. If you touched packaging, templates or migrations, also run:
   ```bash
   python -m build && python -m twine check dist/*
   python tools/verify_packaging.py
   ```
6. If you touched migrations or the database layer, the PostgreSQL / PgBouncer gate needs Docker and is opt-in:
   `python tools/run_integration_tests.py` (see [docs/integration-testing.md](docs/integration-testing.md)). Plain `pytest` never needs Docker.
7. Update the documentation and add a line to `CHANGELOG.md` under *Unreleased*.

## Rules specific to this project

- **Shipped migration revisions are immutable.** Never edit a released revision under `src/fastapi_modular_framework/**/migrations`;
  add a new revision instead. Never add a downgrade that silently drops user data.
- The import package is `fastapi_modular_framework` (the old `app` namespace is gone). The distribution is `fastapi-modular-framework` and the
  CLI is `fastapi-modular`.
- Modules are activated explicitly (`FRAMEWORK_MODULES` / `*_ENABLED`); installing an extra must not enable a module.
- The core install must stay free of optional dependencies (SQLAlchemy, Alembic, Redis, ...). Imports of optional packages belong behind
  the module that needs them.
- Never commit secrets, `.env` files, database dumps or generated artifacts (`dist/`, `build/`). Tests must not connect to a developer's
  database.

## Pull request review

A maintainer reviews every pull request. Expect questions about compatibility, tests and security impact. Please keep discussions
respectful and be patient: this is a volunteer project.

## Reporting bugs and requesting features

Use the issue templates. For bugs, include the version (`pip show fastapi-modular-framework`), Python version, operating system, the
enabled modules, and a minimal reproduction. Remove passwords, tokens and connection strings from anything you paste.
