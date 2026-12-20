# Release checklist – first public release

Status values: **DONE** (verified, evidence named) · **PENDING-OWNER** (needs an owner decision) · **TODO** (not yet done, not blocked) ·
**BLOCKED** (cannot proceed until a dependency item is done) · **NOT RUN** (could not be executed in this environment).
State as of Phase 10.6 after the 0.1.0 decision (nothing published, nothing committed, no tags). Update statuses at release time.

| # | Item | Status | Evidence / note |
| --- | --- | --- | --- |
| 1 | Version approved by owner | DONE | owner approved **0.1.0** (Phase 10.6 continuation) |
| 2 | Version applied (`_version.py`, README, `CHANGELOG.md`, install examples, generator range `>=0.1.0,<0.2.0`) | DONE | wheel/sdist/CLI report 0.1.0 (`docs/phase-10-6/version_consistency.log`); `APP_VERSION` deliberately stays 1.0.0 (application version; CLI label clarified) |
| 3 | Changelog approved | PENDING-OWNER | `CHANGELOG.md` `[0.1.0]` restructured as DRAFT; final sign-off at release |
| 4 | Release date set in `CHANGELOG.md` | BLOCKED | needs #3 and actual publication; no date is set ("Unreleased") |
| 5 | Git working tree clean, all phase work committed on `main` | TODO | many uncommitted changes since `640f593`; no tags exist |
| 6 | Remote `origin` is the intended public repository | DONE | `git ls-remote` + HTTP 200 on `https://github.com/vengadeshwaran/fastapi-modular-framework` |
| 7 | Full Docker-free test suite on the release commit | DONE (uncommitted tree) | **2715 passed, 15 skipped, 56 deselected in 400.48s (0:06:40)** (`docs/phase-10-6/full_suite_app_label.log`); rerun on the final commit |
| 8 | PostgreSQL/PgBouncer Docker gate on the release commit | TODO | last run Phase 3.6 (56 passed); run `python tools/run_integration_tests.py` |
| 9 | Python 3.14 | DONE locally | all checks above |
| 10 | Python 3.13 | NOT RUN | not installed locally; CI matrix defined, never executed on GitHub |
| 11 | Python 3.12 | NOT RUN | same |
| 12 | CI green on GitHub for the release commit (all three versions + package job) | BLOCKED | needs #5 and a push |
| 13 | Wheel and sdist build (0.1.0) | DONE | `python -m build` |
| 14 | `twine check --strict` | DONE | both archives PASSED |
| 15 | LICENSE in wheel and sdist, `License-Expression: Apache-2.0` | DONE | `tools/check_dist_license.py` |
| 16 | Wheel/sdist contents audited (no env files, logs, caches) | DONE | wheel 397 entries, sdist 513 files, 0 logs (report §6, §8a) |
| 17 | Fresh-environment install of the built wheel (six scenarios) | DONE | `tools/verify_packaging.py` |
| 18 | Dependency vulnerability audit | DONE (Phase 10.5) | repeat before release (`pip-audit`) |
| 19 | Secret scan | DONE (Phase 10.5) | repeat on the release commit |
| 20 | Third-party licence inventory refreshed | DONE (draft) | `docs/third-party-licenses.md` |
| 21 | README renders on PyPI (links absolute, no unverified badges) | DONE (metadata check) | links resolve only after the files are pushed to `main` |
| 22 | README install section updated for the published package | BLOCKED | needs #26 ("not on PyPI yet" text) |
| 23 | PyPI project name free | DONE (point in time) | 404 on PyPI and TestPyPI on the audit date; re-check at upload |
| 24 | PyPI / TestPyPI accounts, 2FA and (preferred) Trusted Publishing configured | PENDING-OWNER | no publishing workflow exists by design |
| 25 | TestPyPI upload and install validation | TODO | not done in this phase (forbidden) |
| 26 | PyPI publishing approval | PENDING-OWNER | explicit owner go-ahead required |
| 27 | GitHub security settings enabled (alerts, secret scanning, push protection, private reporting) | PENDING-OWNER | Phase 10.5 §8, unverified |
| 28 | Git tag `v<version>` created on the release commit | BLOCKED | needs #5, #12, #26 |
| 29 | GitHub release created from the tag (notes from the approved changelog) | BLOCKED | needs #28 |
| 30 | Post-release: `pip install fastapi-modular-framework[...]` in a clean venv on 3.12/3.13/3.14 | BLOCKED | needs #26 |
| 31 | Post-release: `fastapi-modular create:project` quick start from the README works | BLOCKED | needs #30 |
| 32 | Post-release: update README/CHANGELOG with the real release state | BLOCKED | needs #26 |
