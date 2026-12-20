# STEP 10 – Phase 10.5 Report: Security & Dependency Audit

Status: **audit complete; R1 and R2 applied on owner approval; awaiting owner review (not approved).** Nothing was committed, pushed, tagged or published; Git history untouched;
no migrations changed. Source change limited to two dependency-range constants (see §9a). Evidence is in `docs/phase-10-5/`.

## 1. Scope
Working tree (662 files), all 3 reachable commits (`19a9558`, `7b2ec75`, `640f593`), `pyproject.toml` + root `requirements*.txt`, runtime / every optional extra
(incl. `redis`, `s3`, `fcm`), dev/test/build dependencies, `.github/workflows/ci.yml`, sdist and wheel contents.

## 2. Tools and versions
| Tool | Version | Use |
| --- | --- | --- |
| pip-audit | 2.10.1 (PyPI/OSV data at run time) | installed environments + declared lower bounds |
| detect-secrets | 1.5.0 | working tree + a snapshot of each of the 3 commits |
| bandit | 1.9.4 | static scan of `src` |
| pip-licenses | 6.0.2 | licence inventory |
| grep over `git log --all -p` | – | provider-key / private-key / JWT / DB-URL patterns across all history |
| Python 3.14.4, pip 26.x (project venv) | – | everything ran on 3.14 only |

**Unavailable / not used:** `gitleaks`, `trufflehog`, `osv-scanner` are not installed and I did not download binaries; detect-secrets + pattern grep stand in for them (weaker: no verified-credential checks).
`gh` CLI is not installed, so no GitHub repository setting could be read. Audit tools were installed in throw-away venvs under `/tmp`, not in the project.

## 3. Vulnerability findings
**3.1 Resolved/installed versions (what a fresh `pip install ".[dev,redis,s3,fcm]"` resolves today; 104 packages, `resolved_all_extras.txt`):**
no known vulnerabilities in any dependency. The project venv: none. (The only hits were `pip 25.1.1` bundled with a fresh Python 3.14 venv – 12 advisories, fixed in pip ≥ 26.2; that is tooling, not a project dependency, and upgrading pip clears it. CI runs `pip install --upgrade pip`.)

**3.2 Declared lower bounds (`pip-audit` of the minimum version each range allows, `--no-deps`, so transitive minima such as Starlette are NOT covered):**
the ranges admit versions with published advisories. Because the library declares `>=` floors, a user can legitimately install them.

| Package (direct) | Floor | Advisories at floor | Fixed in | Used how | Assessment |
| --- | --- | --- | --- | --- | --- |
| Jinja2 (`templates` extra; also written into generated projects, `cli/generators/requirements.py:45`) | 3.1.0 | CVE-2024-22195, -34064 (`xmlattr`), CVE-2024-56326, CVE-2025-27516 (sandbox escapes), CVE-2024-56201 (compiler, template content + filename) | 3.1.6 | `notifications/templates.py` builds a **`SandboxedEnvironment`** with `FileSystemLoader` | **Medium** – exploitable only if an attacker controls template *content*; templates are developer-authored files, but the sandbox is the very control those CVEs defeat |
| PyJWT (`auth`, `rate-limiting`) | 2.8.0 | 15 advisories (crit header, JWKS client SSRF/DoS, HMAC/asymmetric key confusion, base64url strictness, JWK import, empty-key JWK …) fixed across 2.12.0 – 2.15.0 | 2.15.0 | `jwt.decode(..., algorithms=[settings.JWT_ALGORITHM], require sub/type/iat/exp)` and `jwt.encode`; **no `PyJWKClient`/JWK use** | **Low–Medium** – JWKS advisories do not apply; `crit`-header and strict-base64 advisories do apply to any decode; key-confusion needs a mixed algorithm allow-list, which the framework does not build |
| python-dotenv | 1.0.0 | CVE-2026-28684 (`set_key`/`unset_key` symlink overwrite) | 1.2.2 | never imported by the framework (only pulled in via pydantic-settings, which reads `.env` read-only) | **Low** – not reachable |
| pytest (`test` extra, dev only) | 8.0.0 | CVE-2025-71176 (`/tmp/pytest-of-user` predictable dir, local DoS) | 9.0.3 | test runner | **Low** – dev only, local attacker |

No advisory was found for the other floors (fastapi, pydantic, pydantic-settings, typer, rich, uvicorn, SQLAlchemy, alembic, psycopg, argon2-cffi, email-validator, cronsim, redis, boto3, firebase-admin, httpx, httpx2, build, twine, hatchling).
Dependencies were **not** upgraded. Note that all findings are in the database as returned by pip-audit on the audit date; I did not independently confirm each advisory text beyond reading the descriptions.

**3.3 Python 3.12/3.13:** the resolved set and advisories were only evaluated on 3.14.4. Verification on 3.12/3.13 is delegated to CI (not yet run on GitHub).

**Static analysis (bandit, 23 398 LOC):** 1 High (B324 `sha1` in `rate_limiting/drivers/redis.py:90`: it computes the Redis `EVALSHA` script id, not a security hash – false positive, already `noqa: S324`), 1 Medium (B608 `migration_validation.py:313`: table name is quoted by `identifier_preparer`; value from the DB's own metadata – false positive), 21 Low (asserts, `try/except/pass`, constants named like passwords). **No confirmed issue.**

## 4. Dependency quality
- **Ranges vs lockfiles.** A library publishes *ranges* (compatibility contract: `>=known-good,<next-major`) so applications can resolve them together with their own dependencies; pinning exact versions in a library causes unsolvable conflicts. An *application* (e.g. a generated project deployed to production) should commit a lockfile/hash-pinned requirements (`pip-compile --generate-hashes`, `uv lock`) so deployments are reproducible and scanned. The current ranges are appropriate for a library; no strict pins were introduced.
- Upper bounds exist for every runtime dependency (`<next major`; SQLAlchemy `<2.1`). Good.
- Duplicates/overlap: `requirements*.txt` repeat `pyproject.toml` (drift risk, known since 10.1); `python-dotenv` is declared but never imported (transitive of pydantic-settings; harmless, could be dropped); `uvicorn[standard]` is never imported by the framework (it is the server named in docs/generated projects – intentional); `hatchling` in `dev` is redundant with build isolation; `starlette` is imported in 4 modules but declared only through `fastapi` (acceptable, FastAPI pins it); `rich` is also a Typer dependency.
- Grouping: `cache`, `events`, `queue`, `storage` are intentionally empty marker extras; `dev` contains no runtime-only leakage into core; test tooling is not in `dependencies`. `httpx2` + `httpx` both in `test` is intentional (Starlette ≥ 1.10 uses httpx2). Confirm `httpx2` ownership on PyPI before release (carried over from earlier phases; resolves and installs today).
- No dependency is capped below what Python 3.12–3.14 needs (everything resolved on 3.14).

## 5. Secret scanning
- **Working tree (detect-secrets):** 122 raw hits in 46 files, all triaged without printing values (`secret_scan_summary.txt`): synthetic DB URLs in tests/docs (`appuser`, `u:***@h`, `127.0.0.1:1`, `db.internal`, `fmf_test_admin` for disposable containers), sample passwords in README/tests (`Str0ng-Passw0rd!x`, `TestPassw0rd!`), test constants shipped in `fastapi_modular_framework/testing/` (`TEST_JWT_SECRET`, `DEFAULT_PASSWORD`), `alembic.ini` placeholder `driver://user:***@localhost/dbname`, `tools/verify_packaging.py:215` a hex JWT secret used only for a throw-away generated project, SHA-256 image digests in logs, one fake JWT-shaped string in `tests/test_logging.py:115` (redaction test), and `AKIA:secre…` style dummy in `tests/test_storage.py:943` (URL-validation test). **No real credential identified.**
- **Configuration/CI/docs:** `.env.example` has placeholders only; `ci.yml` references no secrets and no `GITHUB_TOKEN` writes.
- **Git history (3 commits, snapshot scan of each + `git log --all -p` pattern grep):** 0 matches for AWS keys, GitHub tokens, Slack tokens, Google API keys, OpenAI-style keys, SendGrid keys, private-key blocks, `private_key_id`, real JWTs. 25 DB-URL-with-password matches, all synthetic hosts (`127.0.0.1`, `db`, `h`, `db.internal`, `prod-db` in tests). Sensitive file names ever tracked: only `.env.example`. Each commit snapshot gave the same 120 detect-secrets hits (same triage). No real secret, so no rotation or history cleanup is needed.
- Caveat: pattern/entropy scanners can miss unusual credentials; GitHub secret scanning (see §8) adds provider-verified coverage after publication.

## 6. Licence inventory (`license_inventory.csv`, 125 packages in the all-extras environment; package metadata only)
Predominantly MIT (≈45), BSD (≈20), Apache-2.0 (≈25), ISC/PSF/Unlicense. Items needing attention:
| Package | Licence | Role | Note |
| --- | --- | --- | --- |
| `psycopg`, `psycopg-binary` | **LGPL-3.0-only** | default driver of the `database` extra (and so `auth`, `scheduler`, `notifications`) | Used as a separately installed dependency, not vendored or modified; normal for LGPL libraries. Redistributing images/bundles that contain it carries LGPL obligations (notice, relinkability; the *binary* wheel bundles libpq/OpenSSL – check their notices). Informational; document it. |
| `certifi` | MPL-2.0 | transitive (HTTP clients) | weak copyleft, file-level; unmodified use is fine |
| `pathspec` | MPL-2.0 | build-time (hatchling) | same |
| `docutils` | mixed (BSD/GPL/Public Domain) | dev only (twine/readme-renderer) | not distributed |
| `hyperframe` | MIT (metadata contains full text) | transitive | fine |
No GPL/AGPL runtime dependency found; Apache-2.0 of this project is unchanged and `LICENSE` ships in both archives. **This is a metadata-based inventory, not legal advice or a complete compliance review** (bundled binaries inside wheels, dual-licence choices and file-level notices were not audited).

## 7. Supply-chain review
- **Workflow permissions:** `contents: read` only; no secrets, no `pull_request_target`, no `workflow_run`, no publishing; credentials not persisted; third-party actions are only `actions/*`, **pinned to commit SHAs**. No untrusted code runs with secrets (none exist). Fork PRs run with the read-only token.
- **Caching:** `setup-python` pip cache keyed on `pyproject.toml`; the cache stores downloaded wheels, restored per-branch (fork PR caches cannot write to the base branch scope). Residual risk is low; wheels are re-verified by pip install, though without hashes.
- **Dependency installation:** CI installs from PyPI with ranges (no lockfile / `--require-hashes`) → results can change between runs; acceptable for a library CI but not reproducible. `allow-prereleases: true` accepts only interpreter pre-releases.
- **Build:** hatchling PEP 517 isolated build; two consecutive builds of the same tree produced byte-identical sdist and wheel (SHA-256 equal) – reproducible on one machine; cross-machine reproducibility not tested.
- **Wheel (397 entries):** only `fastapi_modular_framework/**` plus dist-info (`LICENSE` under `licenses/`); no tests, logs, `.env`, `.pyc` or ZIPs. The `testing/` package and templates are intentional.
- **sdist (≈600 entries):** by `include`: src, tests, docs, README, CHANGELOG, LICENSE, pyproject. **Low finding:** it ships ~100 historical evidence logs under `docs/phase-*` (74 `.log` files) – harmless (no secrets found) but bloats the sdist and exposes internal artefacts; consider narrowing `include` (needs owner decision; not changed).
- `twine check --strict` passes both archives; `tools/check_dist_license.py` passes.
- Shipped test constants (`TEST_JWT_SECRET`, `DEFAULT_PASSWORD`) are test utilities; users must never use them in production (production-mode checks are covered by existing deploy checks; not re-audited here).

## 8. GitHub security recommendations (NOT verified; no GitHub access/`gh` was available – do not treat as enabled)
Owner actions in repository **Settings → Advanced Security / Code security**: enable Dependency graph, **Dependabot alerts**, **Dependabot security updates**, **Secret scanning** and **Push protection**, **Private vulnerability reporting** (`SECURITY.md` should then point to it – re-check wording), and optionally Code scanning (CodeQL default setup). Also: branch protection on `main` requiring the CI jobs, require review for workflow changes, and set Actions → "Workflow permissions" to read-only by default.
Added `.github/dependabot.yml` (weekly `github-actions` + `pip`, grouped, `increase-if-necessary`, PR limit 5). It only opens PRs; it publishes nothing. It becomes active only once pushed.

## 9. Remediation
Classification (none fixed in code; items marked *proposed* need owner approval because they change published dependency ranges and the requirements written into generated projects):
| # | Severity | Finding | Action |
| --- | --- | --- | --- |
| R1 | Medium | Jinja2 floor `3.1.0` allows sandbox-escape CVEs while the framework uses `SandboxedEnvironment` | *Proposed:* raise to `Jinja2>=3.1.6,<4.0.0` in `pyproject.toml` (`templates`), `requirements-*.txt`, and `cli/generators/requirements.py:45` (+ the test asserting the string, if any). 3.1.6 is a drop-in patch release; low compatibility risk. |
| R2 | Low–Medium | PyJWT floor `2.8.0` | *Proposed:* raise to `>=2.12.0` at minimum (`crit` fix) or `>=2.15.0` (all listed advisories); both are compatible with the `jwt.encode/decode` calls used. Needs a decision on how aggressive the floor should be; also appears in `generators/requirements.py:39`. |
| R3 | Low | python-dotenv floor `1.0.0` (unused API) | Optional: `>=1.2.2`, or drop the redundant declaration. |
| R4 | Low | pytest floor `8.0.0` (dev only) | Optional: `>=9.0.3` for contributors. |
| R5 | Low | sdist includes ~100 historical logs | Optional: narrow `[tool.hatch.build.targets.sdist] include`. |
| R6 | Info | LGPL-3.0 psycopg, MPL-2.0 certifi/pathspec | Document in README/packaging notes. |
| R7 | Info | No lockfile for CI, no hash-pinned installs | Optional hardening; explain lockfile guidance for generated applications. |
| R8 | Info | `pip` bundled with new venvs is vulnerable (<26.2) | CI/docs already upgrade pip. |
No Critical or High finding was confirmed; the High from bandit is a false positive. If R1/R2 are approved, the change is small (metadata + generator constants), followed by the suite and `verify_packaging.py`.

## 9a. Remediation applied (owner approved "Raise both floors")
- **R1** `Jinja2>=3.1.0` → `Jinja2>=3.1.6,<4.0.0`; **R2** `PyJWT>=2.8.0` → `PyJWT>=2.15.0,<3.0.0` (the first release with every listed advisory fixed; installed 2.15.1 / Jinja2 3.1.6 already satisfy them).
- Files: `pyproject.toml` (auth, rate-limiting, templates extras), `src/fastapi_modular_framework/cli/generators/requirements.py` (lines 40, 45: ranges written into generated projects), `tests/test_project_requirements.py:189` (the expected string updated to the new range; no assertion weakened), `requirements.txt`, `requirements-notifications.txt`, `requirements-dev.txt`, `CHANGELOG.md`. The historical design doc `docs/architecture/package-distribution-design.md` was left as written.
- R3 (python-dotenv) and R4 (pytest) were not requested and remain open; R5–R8 unchanged.
- Re-audit of the declared floors after the change (`pip_audit_lower_bounds_after.log`): Jinja2 and PyJWT report nothing; only python-dotenv 1.0.0 and pytest 8.0.0 remain (Low).
- After the change: full Docker-free suite **2715 passed, 15 skipped, 56 deselected** (`full_suite_after_floors.log`); rebuild, `twine check --strict`, `check_dist_license.py` pass; wheel METADATA shows `pyjwt>=2.15.0` and `jinja2>=3.1.6`; `verify_packaging.py` six scenarios PASS (`verify_packaging_after_floors.log`). Supported-range effect: users of PyJWT 2.8–2.14 or Jinja2 3.1.0–3.1.5 must upgrade on next install of the framework.

## 10. Final verification results (local, Python 3.14.4)
- Dependency audit (project venv): **no known vulnerabilities**; all-extras fresh environment: only bundled `pip` (see §3).
- Secret scan, history scan: no real secrets (§5). Licence inventory: `license_inventory.csv`.
- YAML syntax: `ci.yml` and `dependabot.yml` parse (PyYAML); schema of `dependabot.yml` not validated by GitHub.
- Full Docker-free suite: **2715 passed, 15 skipped, 56 deselected** (217.6 s) – identical to the baseline (no source change). The 56 Docker-gate tests were not run.
- `python -m build` OK; `twine check --strict` PASSED (wheel+sdist); `check_dist_license.py` OK; `verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage – all PASS.

## 11. Remaining risks and limitations
- GitHub settings unverified; workflow not run on GitHub; Python 3.12/3.13 never executed locally.
- No gitleaks/trufflehog/osv-scanner; lower-bound audit excludes transitive minima; advisory data are as returned at audit time and change daily.
- Licence review is metadata-only. Remote-only history (other branches/forks, force-pushed commits) is outside what was scanned: only the 3 local reachable commits.
- PyJWT 2.15 and Jinja2 3.1.6 were exercised on Python 3.14 only.
- Files changed in this phase: dependency-range files listed in §9a, `.github/dependabot.yml` (new), `STEP_10_PHASE_10_5_REPORT.md`, `docs/phase-10-5/*` (evidence). Nothing else.
