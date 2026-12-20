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
