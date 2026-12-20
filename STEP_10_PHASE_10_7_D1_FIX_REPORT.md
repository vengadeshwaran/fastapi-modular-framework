# STEP 10.7 – D-1 fix report (notifications starter templates need Jinja2)

Status: **fix implemented and validated locally; NOT committed, NOT pushed, no tag, nothing published; awaiting owner review.**
Framework version unchanged (0.1.0); `APP_VERSION` unchanged (1.0.0); migrations untouched; generated range still `>=0.1.0,<0.2.0`.

## 1. Finding D-1 (from the fresh-clone test)
A generated all-modules project contains `<package>/modules/notifications/templates/welcome.html` (and `welcome.txt`), and the project's `config/settings.py` presets `NOTIFICATION_TEMPLATE_DIR` to that directory, but `requirements.txt`/`pyproject.toml` did not request the `templates` extra (Jinja2). `manage.py health` therefore reported **DEGRADED** ("Notification templates exist but jinja2 is not installed") on a freshly generated and installed project.

## 2. Inspection (before the change)
1. **Does notifications genuinely need `templates`?** In the *framework*, Jinja2 is optional: `notifications/templates.py` imports it lazily and the database/mail channels work without it; `pyproject.toml`'s `notifications` extra intentionally excludes it, and tests (`test_packaging.py`, "optional integrations stay out of module extras") enforce that. In a *generated project* it is needed, because the generator itself scaffolds the Jinja2 templates and points `NOTIFICATION_TEMPLATE_DIR` at them (`cli/scaffolding/catalog.py:69`, `templates/project/modules/notifications/*`). So the requirement belongs to the generator's output, not to the framework's module extra.
2. **Module dependency resolution:** `resolve_selection`/the registry resolve *modules* (notifications → database …). Jinja2 is not a module, so no module graph change and no circular dependency is possible.
3. **Generated requirements logic:** `cli/generators/requirements.py` builds one line `fastapi-modular-framework[<extras>]>=X,<Y` (used for both files), from `MODULE_EXTRAS` plus driver-selected integration extras (`PACKAGE_RULES`/`INTEGRATION_EXTRAS`), and lists not-installed optional packages as comments (`EXTRA_NOTES`, `optional_integrations`).

## 3. Change (smallest possible; one source file)
`src/fastapi_modular_framework/cli/generators/requirements.py` (+11 lines):
- New `STARTER_INTEGRATIONS = {"notifications": ("Jinja2",)}` – optional integrations that the generator's starter files need.
- `framework_extras()` adds `INTEGRATION_EXTRAS[...]` for them → `templates` is added whenever `notifications` is active.
- `optional_integrations()` treats them as installed, so the "pip install Jinja2 # notification templates" comment no longer appears for notifications projects.
- `MODULE_RUNTIME`, `MODULE_EXTRAS`, `pyproject.toml` extras, the migrations and the version range logic are unchanged. `requirements.txt` and `pyproject.toml` stay consistent because both use `framework_requirement()`.
Result for all modules: `fastapi-modular-framework[auth,cache,database,events,notifications,queue,rate-limiting,scheduler,storage,templates]>=0.1.0,<0.2.0` (both files).

## 4. Tests
- Updated (legitimate behaviour change): `tests/test_project_requirements.py::test_optional_integrations_are_not_installed_but_documented` previously asserted that Jinja2 is *not* installed for the full module set; it now asserts Jinja2 **is** installed (via the templates extra), the other three optional packages (redis, boto3, firebase-admin) are still absent and still documented, and the Jinja2 note is gone.
- New regression tests (same file): `test_d1_notifications_projects_install_the_templates_extra` (extras, exact requirement string `…[database,notifications,templates]>=0.1.0,<0.2.0`, Jinja2 in the expanded closure), `test_d1_other_modules_do_not_get_the_templates_extra` (6 parametrized cases: database+auth, cache, queue, scheduler, storage, rate_limiting), `test_d1_generated_notifications_project_is_consistent_and_ships_its_template` (requirements.txt and pyproject.toml identical, templates extra present, `welcome.html` still generated, no stale note).
- `tests/test_packaging.py`: the pyproject/requirements consistency test is also parametrized with `["notifications"]`.
- Targeted run (requirements, packaging, layout, module selection, scaffolding, skeleton, registry, activation tests): 465 tests, all passing after the update (the one expectation updated above first failed, as expected).

## 5. Verification (local, Python 3.14.4)
- **Full Docker-free suite: 2724 passed, 15 skipped, 56 deselected** in 398.6 s (2715 baseline + 9 new test cases; `docs/phase-10-7/full_suite_d1.log`). 56 Docker-gate tests not run.
- **Wheel and sdist** (rebuilt from the changed tree; the wheel contains the fix): `fastapi_modular_framework-0.1.0-py3-none-any.whl` 397 entries, sdist 513; `twine check --strict` PASSED both; licence check ok (`build_d1.log`, `twine_license_d1.log`).
- **Six packaging scenarios:** core, database-auth, project-migrations, cache, scheduler, storage – all PASS (`verify_packaging_d1.log`). Note: my first run of this tool used a stale `dist/` wheel (it takes whatever wheel is in `dist/`); I noticed it, discarded that result, rebuilt and re-ran – the result above is from the fresh wheel.
- **Generated all-modules project from the fixed wheel** (new workspace `~/fmf-fresh-clone-test/d1/`, built with `python -m build --outdir`, fresh venvs, SQLite, no external services; logs in `docs/phase-10-7/d1/`):
  - `create:project all-mods --modules database,auth,cache,events,queue,scheduler,notifications,storage,rate_limiting --yes`: PASS; requirement line as in §3 in both files; `welcome.html` and `welcome.txt` generated.
  - Install of the generated `requirements.txt` (`--find-links` to the built wheel, package unpublished): PASS, `pip check` PASS, Jinja2 3.1.6, PyJWT 2.15.1.
  - **`manage.py health`: `Overall Status: HEALTHY`** (previously DEGRADED). `migrate`, `notification:check`, `notification:channels`, `cache:check`, `queue:check`, `schedule:check`, `storage:check`, `rate-limit:check` PASS; project tests 6 passed.
  - Template rendering with the real `TemplateRenderer` (`render("welcome", {"name": "Grace"})`) PASS: both HTML and text parts contain the rendered name (`template_render.log`).
- Not run: Python 3.12/3.13; Redis, PostgreSQL/PgBouncer, S3, FCM, SMTP/SMS; the GitHub Actions run.

## 6. Repository state
`git status`: modified `src/fastapi_modular_framework/cli/generators/requirements.py`, `tests/test_packaging.py`, `tests/test_project_requirements.py`; new untracked `STEP_10_PHASE_10_7_D1_FIX_REPORT.md`, `docs/phase-10-7/*` (evidence), plus the pre-existing untracked ZIP sidecar. Nothing staged or committed; remote `origin/main` still `a3e100a`. The earlier fresh-clone report (`~/fmf-fresh-clone-test/STEP_10_PHASE_10_7_REPORT.md`) now has a note that D-1 is resolved by this change (see its section 11).

## 7. Remaining
- `CHANGELOG.md` was not touched; if you want it, one line under `[0.1.0]` → Features ("generated notifications projects install the `templates` extra") can be added.
- The fix is not on GitHub: the fresh-clone result (D-1 present at `a3e100a`) stays true until this change is committed and pushed (needs your approval; a re-clone test afterwards would confirm).
- Open observations O-1…O-5 from the fresh-clone report are unchanged and not part of this change.
