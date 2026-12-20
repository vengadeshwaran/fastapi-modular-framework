# Versioning

Semantic versioning: `MAJOR.MINOR.PATCH`.

* **Single source:** `src/fastapi_modular_framework/_version.py` (`__version__`). Hatchling reads it for the package
  metadata, `fastapi_modular_framework.__version__` re-exports it, the CLI prints it (`fastapi-modular version`) and the project
  generator derives the requirement range from it. A test fails if the version string is hard-coded anywhere else in the package.
  (`Settings.APP_VERSION` is the *application's* version, a different thing.)
* **MAJOR:** incompatible changes (public API, settings, provider contract, CLI arguments, schema changes that need manual steps).
* **MINOR:** compatible features (new modules, commands, settings with defaults). New migrations ship with a minor release.
* **PATCH:** compatible fixes.
* **Generated projects** record `fastapi-modular-framework[extras]>=X.Y.Z,<X+1.0.0` (while the framework is 0.x: `>=0.Y.Z,<0.Y+1.0`, e.g. `>=0.1.0,<0.2.0`) in `requirements.txt` and
  `pyproject.toml`, where `X.Y.Z` is the version of the framework that generated the project.
* **Public API:** the documented modules (`core.application.create_application`, `core.config.Settings`, `framework.*`,
  the module registry, the module provider contracts, `testing.*`). Names starting with an underscore, and everything
  below `cli/commands`, `cli/generators` and `cli/templates`, are internal.
* **Releases:** update `_version.py` and `CHANGELOG.md`, run the suite, `python -m build`, `python -m twine check dist/*` and
  `python tools/verify_packaging.py`. Publishing is a separate, manual step that is not part of this repository's tooling.

## Framework migrations are additive (policy)

* Framework revisions `0001`–`0007` are **never edited**. A change to a framework table ships as a **new** revision after the current head.
* Revisions after `0007` must be **additive**: new tables, new nullable (or defaulted) columns and new indexes. They must not drop or rename
  tables or columns, change column types or drop constraints; such a change is a MAJOR release with manual upgrade steps.
* `0003_hash_plaintext_passwords` is irreversible (its downgrade raises `NotImplementedError`); a rollback cannot go below it, and `migrate:check` reports this.
* A test (`test_s4_additive_policy_for_framework_revisions_after_0007`) inspects every framework revision after `0007` statically and fails on a non-additive operation.
* Project migrations declare a minimum framework with `framework_requires = "<revision>"`; it is never an Alembic dependency.
