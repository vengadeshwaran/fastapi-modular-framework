# STEP 9 – Phase 2 report: close critical/high security defects

Scope: tasks 2.1–2.10. No migrations or tables added, no migration file changed (all 4 versioned migration scripts, 0001–0004,
byte-identical to the previous approved ZIP), no new dependencies, optional modules still optional, nothing published, Phase 3 not started.
Per-task detail (vulnerability, root cause, fix, files, compatibility, limitations): `SECURITY_FIXES.md`.
The new command is documented in `DEPLOYMENT_CHECK_GUIDE.md`.

## Task checklist

| # | Task | Status | Regression tests |
|---|---|---|---|
| 2.1 | Role-rank authorization | done | `test_phase2_authorization.py` (38 incl. 2.2) |
| 2.2 | Session revocation, `logout-all`, `cv` claim | done | `test_phase2_authorization.py` |
| 2.3 | Placeholder JWT secret rejected in staging/production | done | `test_phase2_config.py` |
| 2.4 | Email normalization (no migration) | done | `test_phase2_passwords.py` |
| 2.5 | Constant-cost login (dummy hash, no absolute-time assertions) | done | `test_phase2_passwords.py` |
| 2.6 | Password policy, Argon2 settings, rehash on login | done | `test_phase2_passwords.py` |
| 2.7 | Docs off in production by default | done | `test_phase2_config.py` |
| 2.8 | Per-account login bucket + startup warning | done | `test_phase2_rate_limit.py` (14) |
| 2.9 | Bounded password-hashing concurrency | done | `test_phase2_passwords.py` (29 for 2.4–2.6, 2.9) |
| 2.10 | `check --deploy` | done | `test_phase2_deploy_check.py` (23 passed, 1 skipped: needs `redis`) |

## Verification results (all commands completed)

| Step | Result |
|---|---|
| `python -m compileall -q src tests tools` | OK |
| New Phase 2 tests | pass (included in full run) |
| Auth/authorization/CLI tests | pass |
| Full pytest | **2234 passed, 15 skipped** (baseline before Phase 2: 2108 passed, 14 skipped) |
| `python -m build` | sdist + wheel built |
| `twine check dist/*` | both PASSED |
| `tools/verify_packaging.py` | exit 0; core, database-auth, cache, scheduler, storage all PASS |
| Migration comparison vs previous ZIP | 4/4 versioned scripts under `src/fastapi_modular_framework/migrations/versions/` byte-identical (the other `migrations/` files, e.g. `env.py`, also identical) |
| Final ZIP | 549 entries: 472 files + 77 directories; no `dist/`, wheel, egg-info, `app/`, `.env` or `.pyc` entries |

The first full run had 7 failures, all addressed (below); the second run is the 2234-passed result.

## Changes to existing tests (none removed, none skipped)

* `tests/test_auth.py::test_register_weak_password_returns_422`: parameters changed from composition-rule cases
  (`alllowercase1`, `ALLUPPERCASE1`, `NoDigitsHere`) to cases the new policy rejects (`abcdefghi`, `123456789`, blank).
  The removed cases were rejected only by the composition rule that Q1 removed.
* `tests/test_users.py`: sample password `secret123` → `secret12345` (10-char minimum); admin deactivating a user now
  asserts 403 and the same call as super_admin asserts 200; `test_update_user` and `test_duplicate_email_returns_409`
  act as super_admin (admins can no longer change email/password of others).
* `tests/test_module_activation.py` (2 assertions) and `tests/test_project_generator.py` (1): expected command count
  44 → 45 because `check` was added.
* New tests re-enable framework loggers in an autouse fixture: an earlier migration test (Alembic `fileConfig`)
  disables existing loggers, which made the warning assertions fail only in the full run.

## Intentional behaviour changes

1. Staging rejects the placeholder JWT secret (development/testing allow it, with a one-time warning).
2. Swagger/ReDoc/OpenAPI are off in production unless `ENABLE_DOCS=true`; the project `.env` template no longer sets it.
3. Password minimum is 10 characters, no composition rules; existing users/hashes unaffected.
4. Role-rank policy: admins manage standard users' names only; password/email/active/roles need super_admin; nobody modifies an equal or higher rank; no self escalation.
5. Password/email change and deactivation revoke all refresh tokens; access tokens carry a `cv` claim that invalidates on credential change.
6. `Settings` hides input values in validation errors.
7. `RegisterRequest.validate_password_strength` replaced by `validate_password_policy`.
8. `UserRepository.get_by_email` is case-insensitive; emails are stored normalized.
9. New endpoint `POST /auth/logout-all`; new command `check --deploy`; new settings `ENABLE_DOCS`, `ARGON2_*`, `PASSWORD_HASH_MAX_CONCURRENCY`.

## Remaining limitations (inputs to Phase 3)

* Access tokens already issued survive `logout-all` until expiry; legacy tokens without `cv` stay valid until expiry.
* Unique `lower(email)` index/migration deferred; audit legacy case-collisions first. The `lower()` lookup is unindexed.
* Changing one's own password does not require the current password.
* Memory rate limiter is per process; the per-account bucket permits lockout abuse; registration has no per-account bucket.
* Argon2 concurrency bound blocks threads, not the event loop.
* `check --deploy` inspects configuration only (no connectivity probes).
* `redis` isn't installed in this environment, so Redis-driver paths were not exercised.
* Corrections to Phase 1 audit citations: in `SECURITY_AUDIT.md`, line numbers quoted for `schemas/user.py` (password
  `min_length` actually at lines 28 and 43) and `schemas/auth.py` (~line 23) were taken from a concatenated listing and are off.
