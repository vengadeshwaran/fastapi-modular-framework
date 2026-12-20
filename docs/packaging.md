# Packaging

| | |
|---|---|
| Distribution | `fastapi-modular-framework` (PyPI name checked on 2026-12-18: `fastapi-framework` is taken, this one was free; nothing is published) |
| Import package | `fastapi_modular_framework` (deliberately not `fastapi_framework`, to avoid clashing with the unrelated PyPI project) |
| Layout | `src/fastapi_modular_framework/` (src layout; `tests/`, `docs/`, `tools/` stay outside the wheel) |
| Build backend | Hatchling: pure Python, src layout and package data without `MANIFEST.in` rules, dynamic version from one file |
| Python | `>=3.12` (the code parses under 3.12; the suite is executed on 3.14 only) |
| Console script | `fastapi-modular = fastapi_modular_framework.cli.main:main` (`manage.py` calls the same `main`) |
| License | Apache-2.0 (`license = "Apache-2.0"` and `license-files = ["LICENSE"]` in `pyproject.toml`, PEP 639; requires `hatchling>=1.27.0`; `LICENSE` is in the wheel's `dist-info/licenses/` and in the sdist) |

## Package contents

* `framework/`, `core/`, `providers/` - kernel (container, providers, module registry, settings, application factory)
* `database/`, `cache/`, `events/`, `queue/`, `scheduler/`, `notifications/`, `storage/`, `rate_limiting/` - modules
* `models/`, `schemas/`, `repositories/`, `services/`, `controllers/`, `api/`, `dependencies/` - the users/auth reference layer
  (inseparable from migrations 0001-0004 and the `auth` module)
* `cli/` (commands, generators, `templates/`), `testing/` - tooling
* `migrations/` plus the module `migrations/` directories - package data, located through `importlib.resources`
* `_version.py` - the single version source

## Resources

Templates (`cli/templates/**`, 75 files) and migrations are package data found with `importlib.resources`, never relative
to the working directory. Relative storage roots (`STORAGE_*_ROOT`) are resolved against the directory the process runs
from (the project root), not against the installed package. The wheel must be installed unzipped (the normal pip install).

## Commands

```bash
python -m build
python -m twine check dist/*
python tools/verify_packaging.py      # clean virtual environments, see docs/development-installation.md
pytest -q tests/test_packaging.py     # static checks: extras, metadata, resources, namespace
```

No `app` compatibility package exists. See `docs/architecture/package-distribution-audit.md` for the audit and the
migration risks.
