# Installing the framework

The framework is the Python distribution **`fastapi-modular-framework`** (import package `fastapi_modular_framework`,
executable `fastapi-modular`). Python 3.12 or newer. Nothing is published to PyPI yet: until the first release, install
from a built wheel or from a checkout (see "From a built wheel" and `docs/development-installation.md`).

> The name `fastapi-framework` is already taken on PyPI, which is why this distribution has a different name. Re-check
> the name before the first upload.

## Core only

```bash
pip install fastapi-modular-framework
fastapi-modular --help
```

The core brings FastAPI, Uvicorn, Pydantic, pydantic-settings, Typer, Rich and python-dotenv, and nothing else. It does
not import SQLAlchemy, Alembic, Redis, JWT or any other optional package.

## With modules

```bash
pip install "fastapi-modular-framework[database,auth]"
pip install "fastapi-modular-framework[scheduler]"          # database + queue + cronsim come with it
pip install "fastapi-modular-framework[cache,storage,rate-limiting]"
```

See `docs/module-extras.md` for every extra. **Installing a package never enables a module**: modules are selected with
`FRAMEWORK_MODULES` (or the legacy `*_ENABLED` settings).

## From a built wheel

```bash
python -m build                                  # creates dist/*.whl and dist/*.tar.gz
pip install "dist/fastapi_modular_framework-0.1.0-py3-none-any.whl[database,auth]"
pip install -r requirements.txt --find-links dist/   # a generated project, resolving the framework from dist/
```

## Creating and running a project

```bash
fastapi-modular create:project blog-api --modules auth --yes   # or interactively without --modules
cd blog-api
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt       # the framework line and the module extras
cp .env.example .env
uvicorn blog_api.main:app --reload
python manage.py list                  # the same CLI, with this project's settings and providers
```

The project does not contain framework code and needs no `FRAMEWORK_PATH` or `PYTHONPATH`. See
`docs/project-generation.md`.

## Upgrading

* Generated projects accept `>=<generated version>,<next major>`. A new minor/patch release is picked up with
  `pip install -U -r requirements.txt`.
* Read `CHANGELOG.md` before a major upgrade.
* After an upgrade run `python manage.py migrate:status` and `python manage.py migrate` (see `docs/migration-packaging.md`).
* Projects generated **before Phase 7** import the framework as `app.*` and use `FRAMEWORK_PATH`. To move one: install the
  package, replace `app.` by `fastapi_modular_framework.` in your imports and in dotted-path settings (for example
  `FRAMEWORK_PROVIDER_FACTORY` keeps pointing at your own package), delete `config/framework.py`, the `ensure_framework()`
  calls and `FRAMEWORK_PATH`, and add the framework requirement to `requirements.txt`.
