# STEP 10 – Phase 10.4 Report: GitHub Actions CI

Status: **implemented and validated locally; NOT executed on GitHub.** Awaiting owner review (not approved/complete).
Nothing was committed, pushed, tagged or published. No application source or migrations were changed.

## 1. Workflow architecture – `.github/workflows/ci.yml`
- Triggers: `push` to `main`, `pull_request` targeting `main`, `workflow_dispatch`. No release/publish workflow exists.
- `permissions: contents: read` (workflow level); no secrets are referenced; `persist-credentials: false` on checkout.
- `concurrency` cancels superseded runs of the same PR/ref.
- Job **tests** (matrix Python 3.12, 3.13, 3.14, `fail-fast: false`, 30 min timeout): `pip install -e ".[dev]"`, `pip check`,
  `compileall`, `pytest tests -q -rs -p no:cacheprovider` (output tee'd to `pytest.log`), a step summary showing the
  pass/skip/deselected line and the `NOTICE` that the Docker gate was not run; `pytest.log` is uploaded **only on failure**.
- Job **package** (Python 3.14, once – the wheel is `py3-none-any`; avoids tripling the expensive network-bound job, 30 min timeout):
  `python -m build`, `twine check --strict dist/*`, `tools/check_dist_license.py`, `tools/verify_packaging.py`; `dist/` uploaded only on failure.
- Pip caching via `setup-python` (`cache: pip`, keyed on `pyproject.toml`).
- Actions are pinned to commit SHAs (resolved from the upstream tags with `git ls-remote`): `actions/checkout` v7.0.1,
  `actions/setup-python` v7.1.0, `actions/upload-artifact` v7.0.2.

## 2. Files changed
New: `.github/workflows/ci.yml`, `tools/check_dist_license.py` (checks LICENSE byte-identity in wheel and sdist, `License-Expression: Apache-2.0`, `License-File: LICENSE`), `docs/phase-10-4/*.log`, this report.
Modified (docs only): `docs/development-installation.md` (CI section + local reproduction commands), `README.md` (line on tested Python versions), `CONTRIBUTING.md` (CI pointer), `CHANGELOG.md`.

## 3. Python matrix
3.12, 3.13, 3.14 – matching `requires-python >=3.12` and the classifiers. Each version fails independently and visibly; none is skipped.
**Only 3.14.4 could be run locally** (3.12/3.13 are not installed; I did not pull Docker images without authorisation).
Compatibility of 3.12/3.13 is therefore **unverified** until the workflow runs on GitHub. `allow-prereleases: true` is set only so a not-yet-final interpreter would not break setup.

## 4. Test results (local, Python 3.14.4)
`2715 passed, 15 skipped, 56 deselected in 209.80s`. The 15 skips are opt-in external services (Redis, S3, etc.); the 56 deselected are the
PostgreSQL/PgBouncer Docker-gate tests, **not run** (pytest prints the NOTICE; CI summary repeats it). The gate stays local-only (`python tools/run_integration_tests.py`).
No test was modified. (`test_scheduler.py::test_cli_end_to_end` is a known minute-boundary-sensitive test; it passed in this run.)

## 5. Package build results (local)
- `python -m build`: wheel + sdist built. `twine check --strict`: both PASSED.
- `tools/check_dist_license.py`: LICENSE identical in both archives; `License-Expression: Apache-2.0`, `License-File: LICENSE` in wheel METADATA and sdist PKG-INFO.
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage – all PASS (needs network).
- `pip check`: no broken requirements; `compileall`: ok.

## 6. Linting decision
No Ruff/flake8/black/mypy/pre-commit configuration exists. Adding Ruff would require choosing a rule set and would very likely touch many files
(or add a large ignore list), contradicting "no broad formatting rewrite". Decision: **no linter introduced**; CI performs byte-compilation only; documented in `docs/development-installation.md`. Recommended as a separate, owner-approved phase.

## 7. Security and permissions review
Read-only token; no secrets, no `pull_request_target`, no untrusted input interpolated into shell (only `matrix.python-version`, a literal list);
SHA-pinned actions; credentials not persisted; artifacts only on failure with 7-day retention; no publishing. Fork PRs run with the same read-only permissions.
`verify_packaging.py` downloads dependencies from PyPI (supply-chain exposure inherent to installing dependencies).

## 8. Local validation (not GitHub execution)
YAML parses (PyYAML): triggers `push/pull_request/workflow_dispatch`, permissions `contents: read`, matrix `[3.12, 3.13, 3.14]`.
Every command used in the workflow was run locally as listed above. Markdown link check: 80 relative links, 0 broken. `tests/test_phase35_cli.py` (README pin): 20 passed.
No `actionlint` was available, so workflow semantics (expressions, step summary) were reviewed by reading only.

## 9. GitHub execution status
**Not executed.** The workflow has never run on GitHub; nothing is committed or pushed. Do not treat it as passing. No badge was added.

## 10. Known limitations
- 3.12/3.13 untested; first GitHub run may reveal issues.
- Docker PG/PgBouncer gate not in CI (could be added later as a separate opt-in job).
- `httpx2` (in the `test` extra) should be confirmed on PyPI; the CI install depends on it.
- Action SHAs were resolved at authoring time; keep them updated (e.g. Dependabot, not configured).
- No linter; no `py.typed`; `requirements*.txt` still duplicate pyproject.
