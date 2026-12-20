# STEP 10 – Phase 10.6 Report: Release Preparation

Status: **version 0.1.0 applied per owner approval; nothing published; awaiting owner review (not approved).** No commit, push, tag, release, PyPI/TestPyPI upload
or history change. Publishing and release approval remain **pending**. Migrations untouched. Source changes are limited to what the version decision requires (§0).

## 0. Update: owner-approved decisions applied (0.1.0)
| Decision | Implementation |
| --- | --- |
| Version `0.1.0` | `src/fastapi_modular_framework/_version.py` only (hatchling, `__version__`, CLI `Framework CLI 0.1.0`, wheel/sdist metadata all derive from it). A scan of `src` finds no other framework-version literal; the remaining literals are the *application* version (`Settings.APP_VERSION` default `"1.0.0"` in `core/config.py:52` and `.env.example`, and the generated project's own `version = "0.1.0"` / `APP_VERSION` in its templates) – documented in `docs/versioning.md` as a different thing and exempted by `tests/test_packaging.py`. **Owner decision (resolved):** `APP_VERSION` stays `1.0.0` – it is the application's version, not the framework's. Only the CLI label was clarified: `fastapi-modular version` now prints `Framework CLI 0.1.0` and `Application FastAPI Learning 1.0.0 (application version, not the framework version)` (`cli/commands/general.py`; `tests/test_packaging.py` asserts both labels). No `APP_VERSION` default was changed. |
| Generated-project range `>=0.1.0,<0.2.0` | One function, `framework_requirement()` in `cli/generators/requirements.py`: for major 0 the upper bound is the next minor (`<0.{minor+1}.0`), otherwise the next major (unchanged behaviour from 1.0). Both `requirements.txt` and `pyproject.toml` of generated projects use it (`pyproject.toml.tpl`, `requirements` generator). The generated README template wording ("accepts releases of major version N") was changed to describe the version/minor series. No other dependency range was touched. Verified by generating a real project: `fastapi-modular-framework[auth,cache,database]>=0.1.0,<0.2.0` in both files (`docs/phase-10-6/generated_project_range.log`). |
| Changelog | `CHANGELOG.md` restructured: release-state note; `[Unreleased]`; `## [0.1.0] - Unreleased (DRAFT – not published, no release date)` with Features / Security improvements / Developer tooling / Packaging and distribution / Known limitations; the old `[1.0.0] - 2026-12-18` text is preserved verbatim (subsections demoted) under "Development history", explicitly described as an internal milestone **never published, tagged or released**. No date invented. A test now asserts the changelog has `## [0.1.0]` and no `## [1.0.0]` heading. |
| Other references | README line 8 (version, marked unpublished) and wheel example name; `docs/installation.md:35`; `docs/versioning.md` and `docs/project-generation.md` (range rule for 0.x). Historical docs under `docs/phase-*`, `STEP_*` reports and `docs/architecture/*` still mention 1.0.0 as history and were not changed. |
| Tests | `tests/test_packaging.py` (version 0.1.0, ranges `>=0.1.0,<0.2.0`, also `0.7.3 → <0.8.0` and the extras form, changelog check), `tests/test_project_requirements.py` unaffected, and `tests/test_phase33_skeleton.py::test_cp8…`: the golden digests were recorded with 1.0.0, so the *core* tree comparison now permits differences only in `pyproject.toml`, `requirements.txt`, `README.md` (the files that embed the framework version/range) and still requires identical file sets – no golden data was rewritten and no assertion was removed. The editable install's metadata had to be refreshed (`pip install -e . --no-deps`) for the installed-metadata test. |

## 1. Current release state (inspected, before the version change)
| Item | Finding |
| --- | --- |
| Version | `src/fastapi_modular_framework/_version.py` = `1.0.0`; `CHANGELOG.md` has `[1.0.0] - 2026-12-18`, but it was never published |
| Git | branch `main` = `origin/main` = `640f593` (3 commits); **no tags**; large uncommitted working-tree changes since Phase 10.2 |
| Remote | `git@github.com:vengadeshwaran/fastapi-modular-framework.git`; `git ls-remote` succeeds and `https://github.com/vengadeshwaran/fastapi-modular-framework` returns HTTP 200 → **repository URL verified** |
| PyPI | `fastapi-modular-framework` and `fastapi_modular_framework` return 404 on pypi.org, and on test.pypi.org: name appears free (point-in-time; re-check at upload) |
| Files | LICENSE (Apache-2.0, `Copyright 2026 Vengadeshwaran`), SECURITY.md, CONTRIBUTING.md, CODE_OF_CONDUCT.md, README.md, CHANGELOG.md present |
| CI | `.github/workflows/ci.yml` exists, **never executed on GitHub** |

## 2. Version decision (owner approved 0.1.0 – applied, see §0)
Evidence: 2715 tests (Docker-free) + a 56-test PostgreSQL/PgBouncer gate; documented additive-migration policy (0001–0007); `Beta` classifier;
**but** only Python 3.14.4 has ever been executed (3.12/3.13 untested, CI never run), zero external users/reviews, no `py.typed`, README states
limitations, public-API definition exists only in `docs/versioning.md`, and a first release is the first time anyone outside can depend on the API.

| Candidate | Assessment |
| --- | --- |
| **0.1.0 (recommended)** | Honest signal of a first public, still-unproven release: API/settings/CLI may change in minors; room to fix findings from first real users and the 3.12/3.13 CI run before promising stability. Matches the Beta/limitations wording; costs nothing later. |
| 0.9.0 | Implies "release candidate, API frozen, only bug-fixes before 1.0". Not supported yet: no field use, no multi-version runs. Reasonable only after CI is green on 3.12–3.14 and a TestPyPI trial. |
| 1.0.0 | Promises SemVer stability (`docs/versioning.md`: breaking change ⇒ major; migrations additive forever). Feature breadth and test count do not establish API stability; untested interpreters and no users argue against. Not recommended now. |

**Consequences (handled in §0, except where noted):**
`_version.py`; README line 8 and the wheel-filename example (line 110); `docs/installation.md:35`; `CHANGELOG.md` heading (the current `[1.0.0] - 2026-12-18` entry
describes an unpublished state); project generator range `>=X.Y.Z,<X+1.0.0` (`cli/generators/requirements.py`) would become `>=0.1.0,<1.0.0`, which for a 0.x
line permits breaking minors – recommend `>=0.1.0,<0.2.0` for 0.x (a source change needing separate approval + tests); `Settings.APP_VERSION` default `"1.0.0"` is the *application* version and a
separate decision; with 0.1.0, consider `Development Status :: 3 - Alpha` (owner call). Wait for owner approval before any of this.

## 3. PyPI metadata review
Changed (metadata only, `pyproject.toml`): `authors` → `Vengadeshwaran` (no e-mail – none invented; was "FastAPI Modular Framework contributors"); new `[project.urls]`:
Homepage, Repository, Issues, Changelog, and Documentation (the repository `docs/` tree – no separate documentation site exists, none invented).
Reviewed and unchanged: name, description (accurate), `license = "Apache-2.0"` + `license-files`, `requires-python >=3.12`, classifiers (3.12–3.14, Beta, FastAPI), keywords, dependency ranges (PyJWT/Jinja2 floors from 10.5), 15 extras.
Not added: maintainer e-mail, organisation, homepage/docs site, `Security` URL (the policy page is not on the remote yet), badges.
Observed in the built wheel METADATA: Metadata 2.5, `Author: Vengadeshwaran`, 5 Project-URLs, `License-Expression: Apache-2.0`, `Description-Content-Type: text/markdown`.

## 4. README and PyPI rendering
All 31 relative links in `README.md` (and the directory links) were converted to absolute GitHub URLs `https://github.com/vengadeshwaran/fastapi-modular-framework/{blob|tree}/main/...`
(repository URL verified, §1). 0 relative links remain in the long description; 22 in-page `#anchors` kept (PyPI renders them via its own heading ids); no images and no badges exist;
code blocks are plain fenced blocks (`twine check --strict` passes, which runs the same renderer). The License section states Apache-2.0 and `Copyright 2026 Vengadeshwaran`.
**Limitations:** (a) links point to `main`; files created in Phases 10.2–10.6 (LICENSE, docs, etc.) will 404 until pushed; consider pinning to the tag after release; (b) the Installation section still says "not on PyPI yet" – correct today, must be
updated after publishing; (c) README line 8 states the version (update with #2); (d) the markdown link checker (65 files, 37 relative links) reports 0 broken.

## 5. Changelog and release notes
`CHANGELOG.md` was **not** re-dated or re-versioned (version pending). A first-release draft grouped as Features / Security improvements / Developer tooling / Packaging and distribution,
with a "Known limitations" list, is in `docs/release/RELEASE_NOTES_DRAFT.md`; every line derives from the existing changelog, README or earlier phase reports; marked **DRAFT, NOT PUBLISHED**.
Note: the existing `[1.0.0] - 2026-12-18` section reads as a past release; it should be reworded once the version is approved.

## 6. Package content audit
**Wheel (397 entries, unchanged):** only `fastapi_modular_framework/**` + dist-info; `licenses/LICENSE`; 4 revisions in `migrations/versions` plus the notifications, queue and scheduler migration directories; 75 template files;
no `.env`, logs, `.pyc`, ZIPs, DBs. No `py.typed` (known, not changed).
**sdist:** 601 → **513 entries** (actual `tarfile` inspection of `fastapi_modular_framework-0.1.0.tar.gz`: 513 members, all regular files, 0 directory entries, 0 `.log`, 0 env/zip/db/pycache files; the earlier "510" came from a path-stripped `wc` that dropped three root-level members – 513 is authoritative). Wheel: 397 entries, 0 directory entries. Change made in `pyproject.toml`
`[tool.hatch.build.targets.sdist] exclude = ["*.log", "/docs/phase-10-*", "/docs/phase-3-*/final", "/docs/phase-3-*/prep"]`.
**The 74 (78 in the repo incl. 10.4/10.5) historical `.log` files:** all are internal evidence (build/test/gate output from phases 3.x/10.x); none is read by user-facing code or docs.
Tests: only `docs/phase-3-5/revision_hashes_before.txt` is read by `tests/test_phase35_cli.py:127` (kept; the `*_hashes_*.txt` files in `docs/phase-3-*` remain in the sdist) and `tests/integration/probes.py:79` writes (gate only) to `docs/phase-3-6/final/observations.log`.
Strategy: keep everything in Git (nothing deleted), ship only user documentation + the few files tests need. The Docker-gate evidence is not needed by users.
Pre-existing limitation: the sdist does not include root `manage.py`/`alembic.ini`, which several tests use, so the sdist's test suite is not fully self-contained (not verified further, not changed).

## 7. Third-party licence review
`docs/third-party-licenses.md` (new; informational). psycopg/psycopg-binary **LGPL-3.0-only** (dependency, unmodified; the binary wheel bundles OpenSSL/Kerberos/LDAP libs with their own licences → relevant to anyone redistributing images);
certifi and pathspec **MPL-2.0** (file-level copyleft, unmodified; pathspec build-time only). Wheel/sdist vendor no third-party code, so **no NOTICE file** was added (Apache-2.0 §4(d) applies only if a NOTICE exists/third-party attributions must be carried).
`LICENSE` untouched. This is a metadata-based review, **not a legal compliance determination**.

## 8. Build and validation results (superseded by §8a for 0.1.0)
(Results below are from the pre-0.1.0 state.)
- `python -m build`: wheel + sdist OK (`docs/phase-10-6/build.log`). `twine check --strict`: both PASSED. `tools/check_dist_license.py`: LICENSE identical in both, `License-Expression: Apache-2.0`, `License-File: LICENSE`.
- Inspection (`dist_inspection.log`): version 1.0.0, 15 extras, core dependencies, migrations and templates present, no unwanted files.
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage – all PASS.
- Full Docker-free suite: **2715 passed, 15 skipped, 56 deselected** (211.8 s); the 56 Docker-gate tests were not run.
- Not run: Python 3.12/3.13, GitHub Actions, TestPyPI, PyPI (forbidden/unavailable).

## 8a. Validation of the 0.1.0 state (local, Python 3.14.4)
- Version consistency (`docs/phase-10-6/version_consistency.log`): wheel `fastapi_modular_framework-0.1.0-py3-none-any.whl`, METADATA `Version: 0.1.0`, dist-info `…-0.1.0.dist-info`, packaged `_version.py` = 0.1.0; sdist `fastapi_modular_framework-0.1.0.tar.gz`, PKG-INFO `Version: 0.1.0`; `fastapi-modular version` → `Framework CLI 0.1.0`.
- Licence: `License-Expression: Apache-2.0` and `LICENSE` in both archives (`tools/check_dist_license.py` ok); `twine check --strict` PASSED for both.
- Security floors unchanged in the wheel metadata: `pyjwt>=2.15.0,<3.0.0`, `jinja2>=3.1.6,<4.0.0`.
- Archive sizes: wheel 397 entries, sdist 513 files, no logs/env/cache files.
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage – all six PASS (`verify_packaging_0.1.0.log`).
- Generator/packaging tests: `test_packaging.py`, `test_project_requirements.py`, `test_phase33_skeleton.py`, `test_phase35_cli.py`, `test_cli.py` pass.
- Full Docker-free suite: **2715 passed, 15 skipped, 56 deselected in 207.45 s** (the 56 Docker-gate tests were not run; baseline unchanged).
  A first full run after the change showed **1 failure** (`test_phase33_skeleton.py::test_cp8…`, golden digests of the generated core project differed in `pyproject.toml`, `requirements.txt`, `README.md` – expected consequence of the new version/range). The test was adapted as described in §0 and the suite re-run (`full_suite_0.1.0.log` = the run with that failure, `full_suite_0.1.0_final.log` = final run). An earlier first attempt also failed one test because the venv's editable-install metadata still said 1.0.0 (environment refresh, not a code issue).
- Link check: 66 Markdown files, 37 relative links, 0 broken.
- Not run: Python 3.12/3.13, GitHub Actions, TestPyPI, PyPI.

## 8b. Re-validation after the CLI label clarification (final state)
Full Docker-free suite: **2715 passed, 15 skipped, 56 deselected in 400.48s (0:06:40)** (`full_suite_app_label.log`; 56 Docker-gate tests not run). Rebuilt wheel (397 entries) and sdist (513 files): `Version: 0.1.0`, `twine check --strict` PASSED, licence check ok, PyJWT/Jinja2 floors unchanged, all six `verify_packaging.py` scenarios PASS (`verify_packaging_final.log`, `twine_license_final.log`). This section supersedes the counts in §8a where they differ.

## 9. Release checklist
`docs/release/RELEASE_CHECKLIST.md`: 32 items, each with an explicit status (DONE / PENDING-OWNER / TODO / BLOCKED / NOT RUN).

## 10. Remaining blockers
1. ~~Version decision~~ – done (0.1.0 applied). `APP_VERSION` question resolved (kept 1.0.0, CLI label clarified, §0).
2. **Commit and push** the work done since `640f593` (not done by instruction); then **first CI run on GitHub** (3.12/3.13/3.14) must be green – 3.12/3.13 compatibility is unverified.
3. Final changelog sign-off (draft restructured, still marked unreleased with no date).
4. PyPI/TestPyPI accounts, 2FA, Trusted Publishing setup; TestPyPI dry run; explicit publish approval.
5. GitHub security settings (alerts, secret scanning, push protection, private reporting) – unverified.
6. Re-run the Docker gate, `pip-audit` and secret scan on the final release commit; re-check name availability.
7. Post-release README/CHANGELOG updates and clean-venv install verification.
Files changed in this phase: `pyproject.toml` (authors, urls, sdist exclude), `README.md` (absolute links, version line), `src/fastapi_modular_framework/_version.py`, `cli/generators/requirements.py`, `cli/templates/project/README.md.tpl`, `cli/commands/general.py` (label only), `CHANGELOG.md`, `docs/installation.md`, `docs/versioning.md`, `docs/project-generation.md`, `tests/test_packaging.py`, `tests/test_phase33_skeleton.py`, `docs/release/RELEASE_CHECKLIST.md`, `docs/release/RELEASE_NOTES_DRAFT.md`, `docs/third-party-licenses.md`, `docs/phase-10-6/*`, this report.
