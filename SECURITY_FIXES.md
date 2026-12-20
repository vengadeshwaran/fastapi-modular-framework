# Security fixes: STEP 9 Phase 2

Each entry: vulnerability and root cause, fix, files, regression tests, compatibility impact, remaining limitations.
All regression tests were written before the fix and failed against the old code. Test files:
`tests/test_phase2_authorization.py`, `test_phase2_passwords.py`, `test_phase2_config.py`,
`test_phase2_rate_limit.py`, `test_phase2_deploy_check.py`.

## 2.1 Role-rank authorization (privilege escalation)
* **Vulnerability / cause:** `PUT /users/{id}` only checked "is admin", so an admin could change the password, email or
  active flag of a super_admin (account takeover). No hierarchy existed.
* **Fix:** `services/authorization.py` (`ROLE_RANKS` user=1 < admin=2 < super_admin=3, highest role wins,
  unknown custom roles = 1; `authorize_user_update`). Self may update name/email/password; changing own `is_active`
  needs admin rank. Updating someone else needs strictly higher rank than the target; an admin may only change
  non-sensitive fields (name) of standard users; password, email and active status of others, and roles, need
  super_admin. Enforced in `controllers/user_controller.py` (403 before lookup for non-admins, 404, then policy).
* **Compatibility (intentional change):** admins can no longer reset passwords/emails/deactivate others;
  super_admin cannot modify another super_admin. Delete and role-assignment behaviour unchanged (tests added).
* **Limitation:** rank is derived from role names; custom roles are standard-user rank.

## 2.2 Session revocation
* **Vulnerability / cause:** refresh tokens and access tokens survived password change, email change and deactivation.
* **Fix:** `UserService.update_user` revokes all of the user's refresh tokens in the same transaction (one commit,
  rollback on failure) when the password changes, the (normalized) email changes or `is_active=False`. New
  `POST /auth/logout-all` (`AuthService.logout_all`). Access tokens carry a `cv` claim (HMAC-SHA256 keyed by the JWT
  secret over `password_hash\0lower(email)`, 32 hex chars); `dependencies/auth.py` rejects a mismatch with 401. No
  schema change.
* **Compatibility:** tokens without `cv` (issued before upgrade, or by test helpers) stay valid until they expire.
* **Limitations:** `logout-all` revokes refresh tokens but cannot invalidate access tokens already issued; they
  live at most `ACCESS_TOKEN_EXPIRE_MINUTES`. A per-user token-version column is deferred to Phase 3. A password
  rehash at login changes the hash and therefore invalidates other sessions' access tokens once.

## 2.3 Placeholder JWT secret
* **Vulnerability / cause:** only production rejected the published placeholder; staging accepted it, so tokens could be forged.
* **Fix:** `core/config.py` `jwt_secret_is_placeholder`, `validate_staging_secret`, shared `jwt_secret_help()` message
  (explains `secrets.token_urlsafe(48)`, never shows a value). Staging and production reject; development/testing
  allow and `core/application.py` logs one startup warning in development. `hide_input_in_errors=True` keeps
  secret values out of validation errors.
* **Compatibility:** staging deployments using the placeholder now fail at startup (intentional).

## 2.4 Email normalization
* **Vulnerability / cause:** `A@x.com` and `a@x.com` could register as different accounts.
* **Fix:** `core/emails.normalize_email` (strip + lower) applied in schemas (register, login, create, update),
  repository create/update, bootstrap script. `UserRepository.get_by_email` is case-insensitive (`lower(email)`,
  exact match first, then oldest id, `limit 1`) so legacy mixed-case rows remain reachable and never cause a 500.
* **No migration added.** **Phase 3 risk:** a unique `lower(email)` index will fail if legacy rows collide
  case-insensitively; audit with `SELECT lower(email), count(*) ... HAVING count(*) > 1` first.
* **Limitation:** the `lower(email)` lookup is not indexed until Phase 3.

## 2.5 Constant-cost login
* **Vulnerability / cause:** unknown email returned immediately, known email ran Argon2 (user enumeration by timing).
* **Fix:** `security.dummy_password_hash`; `AuthService.login` verifies against it for unknown/inactive users and
  returns the same generic error. Test compares call counts of the hasher, not absolute milliseconds.

## 2.6 Password policy, Argon2 parameters, rehash
* **Fix:** `core/password_policy.py` (min 10, max 255, not blank, no composition rules, no input echoed) used by
  register, admin create, update, bootstrap. Settings `ARGON2_TIME_COST`, `ARGON2_MEMORY_COST`, `ARGON2_PARALLELISM`.
  Successful login rehashes with `check_needs_rehash` (best effort, never fails the login).
* **Compatibility (intentional):** previous minimum was 6 (admin) / composition rules (register). Existing users and
  hashes keep working. `RegisterRequest.validate_password_strength` was replaced by `validate_password_policy`.
* **Limitation:** changing own password does not require the current password.

## 2.7 API docs in production
* **Fix:** `ENABLE_DOCS: bool | None`; `docs_enabled` is false in production unless `ENABLE_DOCS=true`; applies to
  Swagger, ReDoc and OpenAPI. Development unchanged. The project `.env` template no longer hard-codes `ENABLE_DOCS=True`.

## 2.8 Per-account login rate limit
* **Vulnerability / cause:** only a per-IP bucket; distributed brute force against one account was unbounded and
  rate limiting is off by default.
* **Fix:** second `login` bucket keyed by an HMAC digest of the normalized email (`rate_limiting/dependencies.py`,
  `login_account_rate_limit` on `/auth/login`); IP bucket preserved; forwarded headers still only trusted from
  `RATE_LIMIT_TRUSTED_PROXIES`. Startup warning when auth is active and rate limiting is disabled; not auto-enabled.
* **Limitations:** memory driver is per process; per-account bucket allows lockout abuse by an attacker; registration has no per-account bucket.

## 2.9 Bounded password hashing
* **Fix:** `PasswordHasherService` with a `BoundedSemaphore` (`PASSWORD_HASH_MAX_CONCURRENCY`, default 4) limits
  simultaneous Argon2 operations (memory exhaustion). Register previously ignored app settings; now fixed.
* **Limitation:** it blocks worker threads, not the event loop.

## 2.10 `check --deploy`
See `DEPLOYMENT_CHECK_GUIDE.md`. Production fails when auth is active and rate limiting is off (WARN elsewhere).
