# STEP 10 – CI failure investigation report

Status: **investigated and fixed locally; NOT committed, NOT pushed; Dependabot PR #1 untouched (not merged, not closed).** Awaiting manual review.
No version, migration, migration-hash, source (`src/`) or `pyproject.toml` change. The only modified tracked file is `tests/test_phase33_generation.py`; new untracked evidence: `docs/ci-investigation/`.

## 0. What the latest CI shows (GitHub API, public, read-only)
| Run | Commit / event | Result |
| --- | --- | --- |
| 50632455219 | `6dcc474` push to `main` | **failure**: `Tests (3.12)`, `Tests (3.13)`, `Tests (3.14)` all fail at step "Test suite (Docker-free)"; `Package build and verification` **success** |
| 50620933928 | `a3e100a` push | same pattern (3 test jobs fail, package job success) |
| 50621123837 | `aca6ae9` PR #1 (Dependabot) | same pattern |
So all three interpreters fail identically in the tests step and the package job (build, twine, licence check, `verify_packaging.py`) passes on GitHub. **Limitation:** the job logs need authentication, so I could not read the failing test names from GitHub itself; the failing tests below come from your report and from **reproducing them locally**.
The two failures have different root causes and different scope: Issue 1 is on `main` (all three runs); Issue 2 exists **only on the Dependabot branch**, not on `main`.

## 1. Issue 1 – `test_g7_normal_generation_leaves_no_temporary_files`
**Root cause: not a leaked temporary file – it is the `__pycache__` directory.** After `create_project_migration()` writes the revision (atomically, hard-link/rename publication), Alembic's `ScriptDirectory` *imports* the new revision. When bytecode writing is enabled (the Python default, so on GitHub runners) the interpreter creates `migrations/versions/__pycache__/<revision>.cpython-3XX.pyc`. The test listed `p.suffix` of every entry except `.gitkeep`; the directory `__pycache__` has suffix `""` → `["", ".py"]` instead of `[".py"]`.
Evidence: reproduced locally – my shell exports `PYTHONDONTWRITEBYTECODE=1`, which is why every earlier local full-suite run (2715/2724 passed) **masked** it. With `env -u PYTHONDONTWRITEBYTECODE` the test fails exactly as in CI, and a listing shows `migrations/versions/{.gitkeep, 2026_12_20_…_first.py, __pycache__/…first.cpython-314.pyc}`. A full CI-like run before the fix: `1 failed, 2723 passed` – this was the only failing test. It is neither OS- nor version-specific: it depends on whether bytecode writing is enabled (3.12, 3.13 and 3.14 behave the same; only 3.14 was executable here).
**Assessment of the product code:** the migration writer is correct. The temporary file is never left (the existing G7 tests for the fallback/failure paths still pass and check for `.tmp`/leftovers), and the legitimate `.py` revision is untouched. The `.pyc` cache is normal Alembic/Python behaviour (projects ignore `__pycache__`), so no `src/` change was warranted.
**Fix (test only, assertion not weakened):** `tests/test_phase33_generation.py`
- New helper `visible_versions(root)` returns (suffixes of all entries except `.gitkeep` and the bytecode cache, names inside `__pycache__`). The original assertion is kept in full: the remaining entries must be exactly `[".py"]` – no temporary, partial or extensionless file – and in addition everything inside `__pycache__` must be a `.pyc` file.
- `test_g7_normal_generation_leaves_no_temporary_files` is parametrized over `sys.dont_write_bytecode` (False/True), so the result no longer depends on the environment variable; with bytecode disabled the cache must be empty.
- New failure-scenario test `test_g7_a_failed_generation_leaves_no_revision_or_temporary_file[False|True]`: when publication fails (`OSError`), `migrations/versions` has no revision, no partial or extensionless file and no bytecode, in both modes.
- (Mistake caught on the way: my first helper reused an existing helper's name `versions_listing`, which broke six tests; renamed to `visible_versions` and re-run.)

## 2. Issue 2 – SQLAlchemy version mismatch
**Root cause: a partially applied dependency bump on the Dependabot branch; `main` is consistent.** The SQLAlchemy range is declared in three places that must agree: `pyproject.toml` (`database` extra), the generator constants (`DISTRIBUTIONS` in `cli/generators/requirements.py`, which `test_extras_use_the_same_requirement_lines_as_the_generator` and `test_database_requirements` compare with the extras) and `requirements.txt`. On `main` all three say `SQLAlchemy>=2.0.30,<2.1.0` (verified; docs mention only "SQLAlchemy 2.0"). PR #1 (`aca6ae9`, based on `a3e100a`) edits only `pyproject.toml` (`<2.2.0`, and Redis `<9.0.0`), `requirements.txt` and `requirements-redis.txt` – it cannot know about the generator constants or the tests. I reproduced the PR's failures on an extract of its branch: `AssertionError: sqlalchemy … 'SQLAlchemy>=2.0.30,<2.2.0' == 'SQLAlchemy>=2.0.30,<2.1.0'` and the `test_database_requirements` failure. The tests are doing their job (they caught the drift).
**Policy established (no change needed on `main`):** keep **`SQLAlchemy>=2.0.30,<2.1.0`** in all three places until the owner approves 2.1 after the evidence below; the same applies to Redis `>=5.0.0,<8.0.0`. The ranges must be changed together (pyproject, `requirements*.txt`, generator constants, test expectations). **No file was changed for Issue 2**, deliberately: widening the upper bound is an owner decision ("do not blindly increase upper bounds").

### Compatibility evidence for SQLAlchemy 2.1 / Redis 8 (Python 3.14.4, throw-away venv outside the repo)
- Installed `-e ".[dev,redis]"` then `SQLAlchemy==2.1.10` and `redis==8.2.1` (alembic 1.20.1, psycopg 3.3.10): CI-like full Docker-free suite (bytecode enabled): **2730 passed, 12 skipped, 56 deselected, 0 failed** (`compat_sqlalchemy21_redis8_suite.log`; the 3 extra passes are Redis-import tests that are skipped when redis is absent).
- **Not covered:** the PostgreSQL/PgBouncer Docker gate against SQLAlchemy 2.1 (not run), a real Redis server (all Redis tests use doubles), SQLAlchemy 2.0↔2.1 behaviour on PostgreSQL, Python 3.12/3.13. So 2.1/Redis 8 are *not rejected*, but not yet proven for release.

## 3. Files changed and why
| File | Change | Reason |
| --- | --- | --- |
| `tests/test_phase33_generation.py` | helper `visible_versions`, g7 test parametrized over bytecode mode, new failure-scenario test | Issue 1 (+41/−2 lines) |
| `docs/ci-investigation/*` | logs (suites, compat run, build, twine, metadata, packaging, compileall) | evidence |
| `STEP_10_CI_FAILURE_INVESTIGATION_REPORT.md` | this report | – |
No other file changed (`git diff --stat`: 1 file).

## 4. Targeted test results
- Issue 1: `tests/test_phase33_generation.py` – 45 passed with `PYTHONDONTWRITEBYTECODE` unset and 45 passed with it set (before the fix: g7 failed with unset).
- Issue 1+2 targeted trio (`test_g7_normal_generation…`, `test_extras_use_the_same_requirement_lines_as_the_generator`, `test_database_requirements`) on `main` code: **4 passed** (Issue 2 tests already pass on `main`).
- Issue 2 reproduction on the PR branch extract: the two tests **fail** (cause confirmed).

## 5. Full suite and packaging (local, Python 3.14.4, bytecode writing enabled = CI-like)
- Full Docker-free suite after the fix: **2727 passed, 15 skipped, 56 deselected** (2724 + 3 new test cases; `full_suite_after_fix.log`). The NOTICE about the 56 Docker-gate tests is printed; they were not run.
- `python -m compileall -q src tools tests`: rc 0.
- Build: wheel (397 entries) and sdist (513, 0 logs) OK; `twine check --strict` PASSED both; licence check: `License-Expression: Apache-2.0` + LICENSE in both; metadata: version 0.1.0, `sqlalchemy<2.1.0,>=2.0.30` (database/auth/scheduler/notifications/dev), `redis<8.0.0,>=5.0.0`, `pyjwt>=2.15.0`, `jinja2>=3.1.6` (security floors preserved).
- `tools/verify_packaging.py`: core, database-auth, project-migrations, cache, scheduler, storage – **all six PASS**.

## 6. Python-version matrix
| Version | Local | GitHub (run on `6dcc474`) |
| --- | --- | --- |
| 3.14 | PASS (all above) | tests job **failed** (Issue 1, expected to be fixed by the change once pushed); package job passed |
| 3.13 | **NOT RUN** (not installed) | tests job failed (same step) |
| 3.12 | **NOT RUN** (not installed) | tests job failed (same step) |
The 3.12/3.13 failure is attributed to the same Issue 1 only by inference (identical failing step, the cause is interpreter-independent); I could not read their logs. After the fix is pushed, the next CI run is the real verification for those versions. Note that on GitHub no tests other than Issue 1 may fail on 3.12/3.13; unknown until run.

## 7. Dependabot PR #1 review (not merged, not modified)
- **Content:** bumps the `database` extra `SQLAlchemy <2.1.0 → <2.2.0`, `redis <8.0.0 → <9.0.0`, plus `requirements.txt` and `requirements-redis.txt`; grouped as one PR; based on `a3e100a` (lacks the D-1 fix). Its CI is red for the reasons in §0/§2 (tests job; generator and test expectations not updated).
- **Compatibility:** the Docker-free suite passes with SQLAlchemy 2.1.10 and Redis 8.2.1 (§2), but the PostgreSQL gate and a real Redis are untested; SQLAlchemy 2.1 moves the supported range of an ORM the framework's migrations and models depend on, and `<2.2.0` would also admit future 2.1.x without review. The PR does not update the generator (`DISTRIBUTIONS`), so a generated project would have kept `<2.1.0` while the framework allows 2.1 – the inconsistency the tests flag.
- **Recommendation: do not merge; close PR #1 (or let it be superseded) and handle the two upgrades as separate, owner-approved changes**: (a) SQLAlchemy 2.1: run the Docker gate (PG15/16/18 + PgBouncer) with 2.1.x, then change `pyproject.toml`, `requirements.txt`, `DISTRIBUTIONS` and the test expectations together; (b) Redis 8: exercise a real Redis, then widen `pyproject.toml`, `requirements-redis.txt`, `DISTRIBUTIONS`. If you prefer to keep the PR, it must be rebased on `main` and extended with the generator/test changes by hand; Dependabot cannot do that itself.
- **Dependabot configuration suggestion (not applied):** the `pip` entry uses `increase-if-necessary`, which rewrites upper bounds of a deliberately conservative library; consider limiting it (for example `ignore` for `sqlalchemy`/`redis` major/minor updates, or only security updates for `pip`) so it stops proposing range widenings that always break the three-place consistency tests.

## 8. Remaining risks and limitations
- Failing test names on GitHub were not read from the logs (no authenticated access); the diagnosis rests on local reproduction that matches the reported symptoms exactly, and a CI-like local run found no other failure.
- 3.12/3.13 never executed locally; the Docker gate was not run in this task.
- The fix touches only a test; if you consider `__pycache__` in `migrations/versions` undesirable for generated projects, that would be a separate product decision (e.g. a `.gitignore` check), not part of this change.
- All local runs before this task had `PYTHONDONTWRITEBYTECODE=1` set in my shell; earlier "all green" reports (10.4–10.7) therefore hid Issue 1. Future local runs should unset it (CI-like).

## 9. Recommendation
1. Approve and commit the test-only fix (one file) – it should turn the three `Tests` jobs green on `main` (verify on the next run).
2. Close Dependabot PR #1 (or rebase and revise it manually) and schedule SQLAlchemy 2.1 and Redis 8 as separate evidence-backed changes; optionally restrict the pip Dependabot entry.
3. Keep `SQLAlchemy<2.1.0` and `redis<8.0.0` for the 0.1.0 release.

## 10. Final pre-commit verification (requested after the independent review)
Only `tests/test_phase33_generation.py` was run (no code was modified in this step).
| Run | Command | Result | Log |
| --- | --- | --- | --- |
| Bytecode writing **enabled** | `env -u PYTHONDONTWRITEBYTECODE venv/bin/python -m pytest tests/test_phase33_generation.py -v -p no:cacheprovider` (`sys.dont_write_bytecode = False` confirmed) | **45 passed** in 80.8 s, exit 0 | `docs/ci-investigation/final_bytecode_enabled.log` |
| Bytecode writing **disabled** | `PYTHONDONTWRITEBYTECODE=1 venv/bin/python -m pytest tests/test_phase33_generation.py -v -p no:cacheprovider` (`sys.dont_write_bytecode = True` confirmed) | **45 passed** in 80.8 s, exit 0 | `docs/ci-investigation/final_bytecode_disabled.log` |
Both runs pass the four affected cases: `test_g7_normal_generation_leaves_no_temporary_files[False|True]` and `test_g7_a_failed_generation_leaves_no_revision_or_temporary_file[False|True]`.
Git state (`docs/ci-investigation/final_git_status.log`): the only modified tracked file is `tests/test_phase33_generation.py` (+41/−2); untracked: `STEP_10_CI_FAILURE_INVESTIGATION_REPORT.md`, `docs/ci-investigation/` and the pre-existing `fastapi-learning-phase10-2-final.zip.sha256` (not to be committed). No source, migration, dependency, version or configuration file is modified. HEAD = `origin/main` = `6dcc474`; no commit, push, tag, release or publish was performed.
