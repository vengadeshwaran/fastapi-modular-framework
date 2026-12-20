# Development installation

```bash
git clone <repository> && cd <repository>
python -m venv venv && source venv/bin/activate
pip install -e ".[dev]"            # editable install: src/fastapi_modular_framework is used in place
pytest -q                          # the whole test-suite
fastapi-modular --help             # the console script (python manage.py works too)
```

* `pip install -e .` installs the package in editable mode (a path entry to `src/`); there is no copy of the code, so edits
  are picked up immediately. Templates (`src/fastapi_modular_framework/cli/templates`) and migrations
  (`src/fastapi_modular_framework/migrations`, `queue/migrations`, ...) are found as package resources.
* `[dev]` installs every module extra plus the test and build tools (`pytest`, `build`, `twine`, `hatchling`).
  `.[test]` installs only the test tools.
* The repository root keeps `alembic.ini` (pointing at the packaged migrations) and `manage.py` as developer
  conveniences; installed projects use neither.
* A generated project can use the editable framework: activate the same virtual environment (or run
  `pip install -e /path/to/checkout` in the project's environment) and install the project's requirements; the framework
  requirement is then already satisfied by the editable install.

## Building and validating a release

```bash
python -m build
python -m twine check dist/*
python tools/verify_packaging.py          # fresh virtual environments: core, database+auth, cache, scheduler, storage
```

`tools/verify_packaging.py` installs the wheel into a clean environment for each scenario, generates a project outside the
repository, runs its tests and CLI commands and asserts that the framework is imported from the environment's
`site-packages`, that no top-level `app` package exists and that optional packages that were not requested are absent.
It needs network access for the dependencies.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main`, on pull requests targeting `main` and on manual dispatch
(`workflow_dispatch`). It needs no secrets, uses read-only `contents` permission and never publishes anything.

| Job | What it does |
| --- | --- |
| `tests` (Python 3.12, 3.13, 3.14) | `pip install -e ".[dev]"`, `pip check`, byte-compile, then the Docker-free suite `pytest tests -q -rs -p no:cacheprovider`. Each version reports separately (`fail-fast: false`). |
| `package` (Python 3.14, once) | `python -m build`, `twine check --strict`, `tools/check_dist_license.py` (LICENSE in wheel and sdist, `License-Expression: Apache-2.0`) and `tools/verify_packaging.py`. |

* The PostgreSQL/PgBouncer Docker gate is **not** run in CI. Gate tests are deselected and pytest prints a `NOTICE`
  line with their count; a green CI run therefore does not cover them. Run `python tools/run_integration_tests.py` locally.
* No linter or formatter is configured in this repository, so CI runs none. Introducing Ruff would be a separate change
  (it would require choosing rules and probably reformatting existing code).

Reproduce CI locally (inside the virtual environment):

```bash
pip install -e ".[dev]" && pip check
python -m compileall -q src tools tests
python -m pytest tests -q -rs -p no:cacheprovider
rm -rf dist && python -m build
python -m twine check --strict dist/*
python tools/check_dist_license.py dist
python tools/verify_packaging.py
```
