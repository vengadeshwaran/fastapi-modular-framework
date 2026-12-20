# STEP 10 – Phase 10.1: Repository Preparation Audit

**Audit only.** No source, dependency, configuration or version change; no commit, push, tag or release; no history rewrite. The only file
created is this report. Date: 2026-12-20. Subject: `fastapi-modular-framework` 1.0.0.
Secret values are never printed here (only file names, key names and counts).

## 1. Current repository status

| Item | Finding |
|---|---|
| Branch | `main`, tracking `origin/main`, up to date (`640f593`) |
| Remote | `origin` → `git@github.com:vengadeshwaran/fastapi-modular-framework.git` (SSH; no credentials embedded in the URL; no credential helper/URL rewrite entries in the git config) |
| Working tree | clean (`git status --short` empty; ignored local files: `.env`, `venv/`, `.pytest_cache/`, `fastapi-learning.zip`, `STEP_9_PHASE_3_1_DESIGN_DOCS.zip`) |
| History | 3 commits: `19a9558` Initial commit, `7b2ec75` Update phase-3-6 final verification logs, `640f593` Update docs, tests, and phase-3-6 verification logs. One author identity (a company e-mail address; see H-6) |
| Tags / branches | none / `main` only |
| Tracked files | 635: `src` 392, `docs` 115, `tests` 83, `tools` 2, 31 files at the repository root |

## 2. Repository structure findings

* **Good:** `src/` layout, one import package, `tests/` separated, `.gitignore` covers venvs, caches, `.env*` (keeps `.env.example`), `*.zip`.
* **Not committed accidentally:** no `dist/`, `build/`, `*.egg-info`, `__pycache__`, `.pyc`, `.env`, database files, wheels or ZIPs, in the tree or in any of the 3 commits.
* **Development-process material is tracked and dominates the root/docs:** 23 `STEP_*.md` planning/report files at the root, 6 audit documents
  (`SECURITY_AUDIT.md`, `SECURITY_FIXES.md`, `PRODUCTION_READINESS_AUDIT.md`, `MISSING_FEATURES.md`, `DEPLOYMENT_CHECK_GUIDE.md`, `STEP_9_ROADMAP.md`), 60 `*.log`
  files under `docs/phase-3-*` (full test/build output), and two vendored upstream tarballs `docs/phase-3-6/prep/pgbouncer-*.tar.gz` (~1.5 MB; `docs` totals 2.3 MB).
* **Root-level files that exist only for the old (pre-package) layout:** `main.py`, `manage.py`, `alembic.ini` (points at `src/fastapi_modular_framework/migrations`), and six `requirements*.txt`
  duplicating `pyproject.toml` (see M-5). `.github/` contains only the git-ignored `modernize/` (empty), so no workflows exist.

## 3. Package metadata findings (`pyproject.toml`)

| Check | Result |
|---|---|
| Distribution name | `fastapi-modular-framework` ✔ |
| Import package | `fastapi_modular_framework` (`src/`, wheel `packages = [...]`) ✔ |
| CLI | `fastapi-modular = fastapi_modular_framework.cli.main:main` ✔ (target exists; `docs/packaging.md` and the verified clean-venv scenarios use it) |
| Version source | dynamic, `src/fastapi_modular_framework/_version.py` = `1.0.0` (Hatch) ✔; `CHANGELOG.md` has `[Unreleased]` and `[1.0.0]` |
| Python | `requires-python >=3.12`; classifiers 3.12, 3.13, 3.14 — **only 3.14.4 was ever executed** (M-3) |
| Runtime deps | 7 core (fastapi, uvicorn[standard], pydantic, pydantic-settings, typer, rich, python-dotenv), upper-bounded; database/auth/etc. are extras ✔ |
| Optional deps | 9 module extras + `redis`, `s3`, `templates`, `fcm`, `test`, `dev` ✔; `test` pulls both `httpx2` and `httpx` (L-1) |
| Build backend | hatchling ≥ 1.25 ✔; `build` and `twine check` pass (Phase 3.6 logs) |
| sdist | includes `/src /tests /docs /README.md /CHANGELOG.md /pyproject.toml` → also the logs and tarballs above (M-2) |
| Package resources | migrations, templates are inside `src/` and are shipped (verified by `tools/verify_packaging.py`, all scenarios PASS) ✔ |
| **License metadata** | **absent** (no `license`, no license classifier, no `LICENSE` file; `docs/packaging.md:11` states this is the owner's pending decision) → C-1 |
| **Project URLs** | **absent** (no Homepage/Repository/Issues/Changelog/Documentation) → H-4 |
| Authors | generic "FastAPI Modular Framework contributors", no contact; no `maintainers` |
| Classifiers | missing `License ::`, `Topic ::`, `Operating System ::`, `Typing :: Typed`; `Development Status :: 4 - Beta` while version is 1.0.0 (decide intent) |
| Typing | no `py.typed` marker in the package although the code is annotated (M-4) |

No inconsistency was found between the declared package/CLI names and the implementation.

## 4. README findings (1,356 lines)

Verified against the real CLI: all 46 registered commands appear in the README; the only unknown token (`send:report`) is a user-defined example in the scheduler section.

| Topic | Status |
|---|---|
| What it does / features / architecture | ✔ covered at length |
| Installation | ✘ **misleading**: the README teaches `pip install -r requirements.txt` from a checkout; installing the distribution (`pip install fastapi-modular-framework[...]`, `fastapi-modular create:project`) lives only in `docs/installation.md`, with a pointer banner |
| Quick start / project creation | ✘ no quick start; `create:project` appears once in passing (line 330) |
| Module activation, configuration | partial: covered per module (`FRAMEWORK_MODULES`, `*_ENABLED`) but not in one place |
| Database setup / migrations | ✘ **contradiction**: "Database Migrations (Alembic)" (lines 1295-1313) says `alembic upgrade head` / `alembic revision --autogenerate`, while the supported commands are `migrate`, `make:migration`, `rollback` (lines 290-363, `docs/migration-packaging.md`); the root `alembic.ini` exists only in a checkout |
| CLI commands | ✔ documented, but the section assumes a `manage.py` + `app/` layout |
| Authentication | ✔ (endpoints, Argon2id, refresh tokens) but no consolidated guide |
| Testing | ✔ but split over 3 places (lines 183, 1273, 1323) |
| Troubleshooting | ✘ missing |
| Contribution / license | ✘ missing (no section, no files) |
| Stale paths | 9 references to the removed `app/` namespace (lines 90, 197, 374, 432, 478, 856, 913, 1012, 1162, …) despite the banner at line 6 |

## 5. License / legal files

| File | Status |
|---|---|
| `LICENSE` | **missing** (no license chosen; none was added, per instructions) |
| `NOTICE` | missing; needed only if the chosen license requires it (e.g. Apache-2.0) or for the bundled-third-party notice (below) |
| `CONTRIBUTING.md` | missing |
| `CODE_OF_CONDUCT.md` | missing |
| `SECURITY.md` | missing (the repository has `SECURITY_AUDIT.md`/`SECURITY_FIXES.md`, which are audit logs, not a vulnerability-reporting policy) |
| Copyright / attribution | no copyright holder is stated anywhere; authors field is generic. Third-party: the PgBouncer test harness builds from upstream tarballs (ISC license) that are **vendored in `docs/phase-3-6/prep/`** — redistribution requires their notice, or remove them (they are re-downloadable and checksum-pinned). Dependency licenses were not inventoried (no tooling run) |

## 6. Git hygiene findings

* `.gitignore` is adequate (venvs, caches, bytecode, `.env`/`.env.*` with `!.env.example`, IDE, `*.zip`, storage). Missing optional entries: `dist/`, `build/`, `*.egg-info/` (currently untracked only by accident, because nothing was left in the tree; the verification flow creates them), `.coverage`, `*.db`.
* `.env` exists locally, is ignored (`.gitignore:12`) and is not tracked; it never appeared in history.
* `.env.example` contains placeholders only (`JWT_SECRET_KEY=change-this-…`, `DATABASE_PASSWORD=your_passwor…`; other secret keys empty).
* 60 tracked log files from verification runs; scanned: no credentials (see §7). They contain absolute developer home paths in 5 files (`docs/phase-3-3` ×2, `docs/phase-3-4`, `docs/phase-3-5`, `STEP_9_PHASE_3_6_INFRASTRUCTURE_REPORT.md`).
* History contains a company e-mail address as author/committer identity (public once pushed).

## 7. Security findings

Scanned **all 3 commits** (`git grep` over every revision) and the working tree, outputs reduced to counts/file names:

| Scan | Result |
|---|---|
| Private keys (`BEGIN … PRIVATE KEY`) | none |
| AWS / GitHub / Slack / Google / `sk-` style tokens | none |
| Database URLs with embedded passwords | 1 file, `docs/phase-3-3/tests_failing_first.log` — a synthetic test URL (port 1, "nothing listens"), not a real credential |
| Long literal `*SECRET*/*PASSWORD*/*TOKEN*` assignments | only `.env.example` placeholders and test fixtures (`change-th…`, `db-passwo…` style literals) |
| `.env`, key files, wheels, ZIPs, databases ever committed | none |
| Credentials in the Phase 3.6 logs/observations | none (generated passwords are redacted by the harness; no 32-hex secret found other than image/layer ids) |

**Conclusion: no secret leakage found; no history rewrite is warranted.** Limits: pattern-based scan only, 3 commits, no entropy-based tool (e.g. gitleaks/trufflehog) was available or run; the historical audit documents (`SECURITY_AUDIT.md`) describe fixed 1.0.0 issues and should be re-read for current accuracy before publication.

## 8. Documentation findings

* **Good:** `docs/` has installation, development-installation, module-extras, project-generation, packaging, versioning, migration-packaging, testing, storage, rate_limiting, integration-testing, and an `architecture/` set (module registry/activation/dependency graph, distribution design, project generator).
* **Contradictions/outdated:** README `alembic` commands vs `docs/migration-packaging.md`; README `app/` paths vs the `fastapi_modular_framework` namespace (README banner admits it); README "Install Dependencies" vs `docs/installation.md`; `docs/installation.md` says the name must be "re-checked before the first upload" and "Nothing is published to PyPI yet" (accurate now, to be updated at release).
* **Duplicated:** testing instructions in 3 README places + `docs/testing.md`; module extras in README, `docs/module-extras.md`, `docs/architecture/module-extras.md` (two files with the same name).
* **Process documents in the public docs set:** `docs/architecture/*audit*.md`, `docs/phase-3-*/` (planning, logs), root `STEP_*` files — useful history but noisy for new users; `MISSING_FEATURES.md`/`PRODUCTION_READINESS_AUDIT.md` still reference the old `app/` paths and test counts (2,108 tests vs 2,715 now).
* **Missing:** a CLI reference page (the CLI list is only inside the README), a security/vulnerability policy, a developer/contributor setup page (partly `docs/development-installation.md`).

## 9. CI/CD findings

**There is no CI.** `.github/workflows/` does not exist (the only `.github` content is the ignored, empty `modernize/` folder). Nothing verifies Python versions (3.12/3.13/3.14), dependency installation, the test suite (2,715 tests, Docker-free by default), `python -m build`, wheel/sdist validation (`twine check`), `tools/verify_packaging.py`, or the opt-in PostgreSQL/PgBouncer gate (`tools/run_integration_tests.py`, needs Docker). Nothing was added, per instructions.

## 10. Prioritized issues

### CRITICAL

**C-1 — No license.** *Evidence:* no `LICENSE`/`NOTICE`; `pyproject.toml` has no `license` or license classifier; `docs/packaging.md:11` "not declared yet". *Impact:* without a license the code is all-rights-reserved: nobody may legally use, modify or redistribute it, PyPI shows "UNKNOWN", and corporate users will reject it. *Correction:* owner chooses a license (e.g. MIT, Apache-2.0, BSD-3-Clause), then add `LICENSE`, `license` + classifier in `pyproject.toml`, copyright holder, and `NOTICE` only if required. *Files:* `LICENSE` (new), `pyproject.toml`, `README.md`, `docs/packaging.md`.

### HIGH

**H-1 — No CI workflow.** *Evidence:* `.github/` has no `workflows/`. *Impact:* nothing guards the 2,715 tests, packaging or supported Python versions; PRs cannot be validated. *Correction:* add `.github/workflows/ci.yml` (matrix 3.12/3.13/3.14: install `.[dev]`, `pytest`, `build`, `twine check`, `tools/verify_packaging.py` on one version) and a separate manual/nightly workflow for the Docker integration gate. *Files:* `.github/workflows/*` (new).

**H-2 — README is misleading for a first-time user.** *Evidence:* §4 (checkout-style install, `alembic upgrade head`, `app/` paths, no quick start). *Impact:* wrong first impression; commands that do not apply to the installed package or contradict `migrate`. *Correction:* rewrite the top of the README around `pip install fastapi-modular-framework` → `fastapi-modular create:project` → module activation → `migrate`; replace the Alembic section with the supported commands; fix or remove stale `app/` paths; move long per-module sections into `docs/`. *Files:* `README.md`, `docs/installation.md`, `docs/migration-packaging.md`.

**H-3 — No SECURITY.md / reporting channel.** *Impact:* researchers have no private disclosure path; GitHub shows no security policy. *Correction:* add `SECURITY.md` (supported versions, private reporting via GitHub advisories or an address the owner chooses); enable private vulnerability reporting. *Files:* `SECURITY.md` (new).

**H-4 — Missing project URLs and incomplete metadata.** *Evidence:* no `[project.urls]`, generic authors, no maintainers. *Impact:* PyPI page has no links to source/issues/changelog. *Correction:* add Homepage/Repository/Issues/Changelog/Documentation URLs (the remote is `github.com/vengadeshwaran/fastapi-modular-framework`), real author/maintainer entry (owner's choice). *Files:* `pyproject.toml`.

### MEDIUM

**M-1 — `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md` missing.** *Impact:* contributors lack setup/test/PR rules and conduct expectations. *Correction:* add both (dev setup from `docs/development-installation.md`, test commands, Docker gate notes; a standard Code of Conduct with an enforcement contact). *Files:* new files.

**M-2 — Repository and sdist clutter.** *Evidence:* 23 root `STEP_*.md`, 60 tracked logs, 2 vendored tarballs (~1.5 MB), sdist `include` has `/docs` and `/tests`. *Impact:* noisy root, bigger clone/sdist, third-party code redistributed without notice. *Correction (needs owner decision, no history rewrite required):* move planning/report files to `docs/history/` or a separate branch/archive, stop tracking logs (add to `.gitignore`), delete the tarballs (they are pinned by checksum in `images.lock`/`prep/*.sha256` and re-downloadable), and narrow the sdist `include` to `src`, `tests`, README, CHANGELOG, LICENSE, selected docs. *Files:* repository root, `docs/phase-3-*`, `docs/phase-3-6/prep/`, `pyproject.toml`, `.gitignore`.

**M-3 — Python 3.12/3.13 support is claimed but untested.** *Evidence:* classifiers + `requires-python >=3.12`; all runs were on 3.14.4. *Impact:* possible incompatibilities shipped as "supported". *Correction:* run the suite on 3.12/3.13 (CI matrix, H-1) or narrow the claim. *Files:* `pyproject.toml`, CI.

**M-4 — No `py.typed`.** *Impact:* type checkers ignore the package's inline types. *Correction:* add `src/fastapi_modular_framework/py.typed` and the `Typing :: Typed` classifier (verify packaging includes it). *Files:* `src/fastapi_modular_framework/py.typed` (new), `pyproject.toml`.

**M-5 — Duplicated dependency definitions.** *Evidence:* six `requirements*.txt` mirror `pyproject.toml` extras (and `requirements.txt` includes SQLAlchemy/email-validator that the core does not). *Impact:* drift risk; confusion about which is authoritative. *Correction:* make `pyproject.toml` the single source (README/docs use `pip install -e ".[dev]"`), keep or generate requirements files only if needed. *Files:* `requirements*.txt`, `README.md`, `docs/development-installation.md`.

**M-6 — Stale/duplicated documents.** *Evidence:* §8. *Impact:* contradictory guidance, old counts and paths. *Correction:* consolidate testing and extras docs, refresh or archive the Phase 1 audit documents with a "historical" banner, add a CLI reference page. *Files:* `README.md`, `docs/architecture/module-extras.md` vs `docs/module-extras.md`, `PRODUCTION_READINESS_AUDIT.md`, `MISSING_FEATURES.md`, `SECURITY_AUDIT.md`.

### LOW

**L-1 — `httpx2` in the `test` extra and generated-project requirements.** *Evidence:* `pyproject.toml` `test` extra, `src/.../cli/generators/requirements.py:63`; `SECURITY_AUDIT.md:348-354` already asks to confirm it. It is installed (2.18.1) and the suite passes. *Impact:* an unfamiliar package name in a published dependency list invites supply-chain scrutiny. *Correction:* confirm the package and its maintainer on PyPI before release and document why it is used (Starlette ≥ 1.10 TestClient). *Files:* `pyproject.toml`, `requirements-dev.txt`, generator.

**L-2 — Developer-specific details in tracked files.** *Evidence:* absolute home paths in 5 tracked files; a company e-mail as the git identity. *Impact:* minor privacy/noise. *Correction:* sanitize paths in the docs going forward; decide whether the commit e-mail should be a GitHub noreply address for future commits (history is not to be rewritten). *Files:* `docs/phase-3-3/*`, `docs/phase-3-4/*`, `docs/phase-3-5/*`, `STEP_9_PHASE_3_6_INFRASTRUCTURE_REPORT.md`.

**L-3 — `.gitignore` gaps.** Add `dist/`, `build/`, `*.egg-info/`, `.coverage`, `*.db`, `*.sqlite3`. *Files:* `.gitignore`.

**L-4 — Dev-status and release hygiene.** `Development Status :: 4 - Beta` vs version 1.0.0; no tags or GitHub release; `docs/installation.md` still says "re-check the name before the first upload". *Correction:* owner decides the status and first release procedure (tag `v1.0.0`, PyPI name check). *Files:* `pyproject.toml`, `docs/installation.md`, `CHANGELOG.md`.

### OPTIONAL

* README badges (CI, license, Python versions), issue and PR templates, `dependabot.yml`, pre-commit config (ruff/format), `CODEOWNERS`, GitHub Discussions, a documentation site, branch protection and required CI checks on `main`.
* Run a dedicated secret scanner (gitleaks/trufflehog) and `pip-licenses`/`pip-audit` in CI as a second opinion to §7 and §5.

## Verification note

Read-only commands only (`git` inspection and `git grep` over all revisions, file reads, one import of the CLI registry with a throw-away environment to compare command names against the README; a temporary `x.db` it could create was removed). The working tree remains clean except for this report.
