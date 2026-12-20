# STEP_9_ROADMAP.md — Production Readiness & Real-World Validation

Status: **proposal produced by Phase 1 (audit only). Nothing below has been implemented.** Each phase starts only after
review of the previous one. IDs refer to `SECURITY_AUDIT.md` (SEC), `PRODUCTION_READINESS_AUDIT.md` (ARC, DB, PERF, OBS,
DX, DEP) and `MISSING_FEATURES.md` (MF).

## Principles that apply to every phase

1. **No breaking changes in 1.x.** New behaviour is opt-in or tightens an unsafe default with a documented escape hatch
   (see "Compatibility decisions" below).
2. **Existing migration revision IDs and behaviour never change.** New schema changes are new revisions (0008+).
3. **Tests first for every Critical/High fix:** a failing regression test that reproduces the finding, then the fix.
   No existing test is removed or weakened without being disclosed.
4. **Optional means optional:** disabled modules import nothing; new dependencies are extras.
5. **Verify on the real backends** (PostgreSQL, Redis) from Phase 3 on; SQLite-only evidence is not enough.
6. Each phase ends with the same gate: compileall, full pytest, build, `twine check`, `tools/verify_packaging.py`
   (five scenarios), migration-hash comparison, rebuilt ZIP, report, **stop for review**. No publishing.

## Phase map

| Phase | Theme | Findings closed | Size |
|---|---|---|---|
| **1** | Audit (done) | — | — |
| **2** | Close Critical/High security defects | SEC-01, 02, 03, 04, 05*, 06, 07, 09; PERF-02; MF-01 (first checks) | Medium |
| **3** | Credential lifecycle, database & migrations for real projects | DB-01, 02, 04, 06, 07; SEC-05 (migration), 08, 12, 13, 14, 15, 17, 19; MF-04, 05, 07, 11, 12 | Large |
| **4** | Observability & lifecycle | OBS-01…04; ARC-02, 03, 04; DB-03; MF-02, 03, 06, 14, 15, 17; SEC-16 | Large |
| **5** | Deployment | DEP-01…05; SEC-10, 11; PERF-03; MF-10, 13, 16 | Medium |
| **6** | Performance & scale validation | PERF-01, 04, 05, 07; DB-05 decision; MF-08, 09, 20 | Medium |
| **7** | CI, typing, docs, repository hygiene | DX-01…04; SEC-18; ARC-05, 06; PERF-06; MF-18 | Medium |
| **8** | Real-world validation | everything, end to end | Medium |

\* SEC-05 is split: normalisation in Phase 2, the unique index migration in Phase 3.

Order rationale: security defects that are exploitable today go first (small, high value). Project-owned migrations
(DB-01) must precede any new schema (verification tokens, permissions) so the new tables ship through the same path real
projects use. Observability precedes deployment because Docker health checks need the readiness endpoints. Performance
tuning (Phase 6) needs the metrics from Phase 4 and the Docker stack from Phase 5. CI (Phase 7) is placed late only so
that it encodes the final shape; a minimal workflow can be added earlier if wanted (see open questions).

---

## Phase 2 — Close Critical/High security defects (proposed implementation scope)

**Goal:** a default installation no longer has a known takeover path, a known signing secret, or unlimited credential
guessing. Smallest correct changes only; no redesign.

| # | Change | Finding | Tests to add (written first) |
|---|---|---|---|
| 2.1 | Role-rank rule: only a strictly higher-ranked caller (or the user themself) may modify another user; only `super_admin` may change another user's password/e-mail/active flag/roles | SEC-01 | admin→super_admin 403 (password, e-mail, `is_active`); admin→admin 403; admin→user 200; super_admin→admin 200; self-update 200; delete/role-assign unchanged |
| 2.2 | Revoke all refresh tokens when password, e-mail or `is_active` changes (same transaction); add `POST /auth/logout-all` | SEC-04 | refresh after password change → 401; refresh after deactivate → 401; other users unaffected |
| 2.3 | Reject the placeholder secret in every environment except `development`/`testing`; in development, warn once at startup | SEC-02 | `staging` + default secret → settings error; `development` accepted + warning; custom secret accepted |
| 2.4 | Normalise e-mail (`strip().lower()`) in schemas, lookups and bootstrap; **no** schema change yet | SEC-05 | `Alice@x` then `alice@x` → 409; login is case-insensitive; bootstrap idempotent across case |
| 2.5 | Constant-cost login: verify against a dummy Argon2 hash for unknown users | SEC-06 | timing ratio existing/unknown within a loose bound (not a flaky absolute); behaviour tests for messages |
| 2.6 | One shared password validator (≥ 10 chars; no composition rules), used by register/create/update/bootstrap; `check_needs_rehash` after verify; Argon2 parameters configurable | SEC-07 | create/update reject short passwords; rehash happens when parameters change; existing hashes still verify |
| 2.7 | `ENABLE_DOCS` defaults to off in production unless explicitly set | SEC-09 | production default → `/docs` 404; explicit `true` → 200 |
| 2.8 | Rate limiting: second `login` bucket keyed by normalised e-mail; startup **warning** (not failure) when `auth` is active and rate limiting is disabled | SEC-03 | per-account limit across different IPs; warning logged; disabled path unchanged |
| 2.9 | Bounded concurrency around password hashing | PERF-02 | concurrent hashing never exceeds the cap |
| 2.10 | `fastapi-modular check --deploy` (first checks: secret, environment, docs, rate limiting, memory drivers, CORS, DEBUG), `--json`, exit code | MF-01 | each check pass/fail; output never contains secret values |

**Compatibility decisions (need a yes/no — see open questions Q1–Q3):**
* 2.1 changes behaviour that was arguably a bug; it will be listed under "Security" in the changelog, not "Breaking".
* 2.3 can break a staging deployment that runs the default secret. That is the point; the error message names the fix.
* 2.6 raises the minimum password length for *new* passwords only; existing users are never forced to change.

**Out of scope for Phase 2:** new tables (e-mail verification, permissions), the unique index on `lower(email)`, JWT
rotation, Docker, metrics.

**Exit criteria:** every Phase 2 test fails before the change and passes after; the PoC script from this audit
(`/tmp/audit_poc/poc.py`, to be copied into `tests/` as proper tests) shows P1–P7 closed; full suite green with no
existing test modified except where a test asserted the old insecure behaviour (to be listed explicitly).

## Phase 3 — Credential lifecycle, database, migrations

* **Project-owned migrations (DB-01, MF-05)** — the largest item. Naming convention on `Base`. Bundled revisions
  untouched; project revisions start fresh.
* Migration **0008**: unique index on `lower(email)` after a collision report (SEC-05); indexes/columns required by the
  features below. Advisory lock + `compare_type` + `migrate --check` (DB-04).
* Pool and timeout settings (DB-02); deterministic ordering and keyset helper (DB-06); role caching decision.
* Session management: `/auth/sessions`, token pruning command and scheduler task (SEC-13, MF-11).
* JWT: key fallbacks, `kid`, `iss`/`aud`, HKDF sub-keys (SEC-08, MF-12); Redis TLS, `DATABASE_SSLMODE` (SEC-12).
* Permission registry (MF-07) and — as an optional feature — e-mail verification and password reset (MF-04, SEC-19).
* CORS verbs/headers/max-age; header options (SEC-14, SEC-15).
* **Validated against real PostgreSQL and Redis** from this phase on.

## Phase 4 — Observability and lifecycle

* `/health/live`, `/health/ready` (MF-02, OBS-02); provider startup/shutdown async hooks and status (ARC-02).
* Metrics module (MF-03, OBS-01); `ErrorReporter` + Sentry adapter + `traceparent` + job correlation (MF-17, OBS-03).
* Logging: static context fields, client IP, health excluded from access log, logger rename (OBS-04, ARC-06 part).
* Container-resolved auth services and the user/claims provider contract (ARC-04, MF-06); unit of work (MF-15, DB-03).
* `routes:list`, `about`, `config:show`, `shell` (MF-14); health sample route trimmed (SEC-16).

## Phase 5 — Deployment

* Dockerfile, compose stack, systemd/Kubernetes examples, `create:project --with-docker` (MF-10, DEP-01).
* Trusted-proxy + allowed-host + body-limit middleware and `docs/deployment.md` (MF-13, SEC-10, SEC-11, DEP-02).
* Secret-file support, `config:show --masked` (MF-16, DEP-04); draining state and shutdown docs (DEP-03).
* Memory-driver-with-workers warning promoted to a deploy check (PERF-03); extended `check --deploy` (MF-01).
* `migrate --check`, `--json` outputs (DEP-05).

## Phase 6 — Performance and scale validation

* `tools/benchmark.py` + Docker stack; measure: requests/s and latency percentiles for health, login, authenticated read,
  list; pool saturation; queue throughput with 1/4/8 workers; Redis vs memory limiter; memory over a 1-hour soak;
  workers × pool vs PostgreSQL `max_connections` (PERF-01, 04, 05, 07).
* **Decision gate:** named connections (MF-09/DB-05) and async SQLAlchemy — build only if Phase 8 candidates or the
  measurements demand it; otherwise document the limits.
* Factories/seeders, pagination helper (MF-08, MF-20).

## Phase 7 — CI, typing, documentation, repository hygiene

* GitHub Actions matrix incl. PostgreSQL + Redis services, `pip-audit`, build/twine/`verify_packaging.py` (no publishing).
* `py.typed`, ruff + mypy configuration and cleanup of the 46 `# type: ignore` comments (DX-01).
* `LICENSE` (owner's choice), `SECURITY.md`, `CONTRIBUTING.md` (DX-03); README split; Deployment/Operations/Security/
  Upgrading guides; generated settings reference (DX-04, MF-16).
* Deprecation notice for legacy `*_ENABLED` mode and the module-level `settings` (ARC-03, ARC-05).
* Lock/constraints file; confirm the provenance of the `httpx2` test dependency (SEC-18).

## Phase 8 — Real-world validation

Build two or three small but realistic applications **with the released-style wheel in clean environments**, not from the
checkout:

1. *Blog/CMS API* — users, roles, CRUD, file upload (local + S3-compatible), caching.
2. *Order/notification service* — queue + scheduler + mail, retries, failure handling, multiple workers.
3. *Multi-tenant or admin-heavy API* — exercises RBAC/permissions, pagination, custom models and migrations.

For each: scaffold with `create:project`, add models and migrations through the project-owned path, deploy with the
Phase 5 stack, run the Phase 6 benchmarks, kill-and-restart tests (database down, Redis down, worker killed mid-job,
SIGTERM during requests), upgrade test from the previous wheel, and a short external-style security pass against the
Phase 2/3 findings. Output: a validation report with defects found, fixed, or consciously accepted.

---

## Proposed Phase 2 implementation scope (summary)

**In:** 2.1–2.10 above — the Critical finding (SEC-01), the three High security findings (SEC-02, SEC-03, SEC-04), the
cheap Medium findings that share the same code (SEC-05 normalisation, SEC-06, SEC-07, SEC-09, PERF-02) and the first
version of the deployment check (MF-01). Estimated change footprint: `controllers/user_controller.py`,
`services/user_service.py`, `services/auth_service.py`, `core/security.py`, `core/config.py`, `schemas/{auth,user}.py`,
`providers/rate_limit.py`, `scripts/bootstrap_super_admin.py`, a new `cli/commands/check.py`, one authorization helper
module, docs and changelog, plus new tests. **No migration, no new dependency, no new table.**

**Out:** everything in Phases 3–8.

## Open questions for the project owner

| # | Question | Why it matters | Default if not answered |
|---|---|---|---|
| Q1 | May Phase 2 tighten defaults (placeholder secret rejected in `staging`, docs off in production, 10-character minimum for new passwords) in a 1.0.x security release? | These are behaviour changes | Yes, listed under "Security" in the changelog |
| Q2 | Should `admin` be allowed to modify other `admin` accounts (peers), or only `super_admin`? | Defines the rank rule in 2.1 | Only strictly higher rank may modify; admins manage `user`s only |
| Q3 | Rate limiting on by default when `auth` is active, or warning-only? | Enabling needs a working default driver; memory is per-process | Warning-only in Phase 2; deploy check fails in production |
| Q4 | Which license (MIT, Apache-2.0, other) and which copyright holder? | Required before anything is published; not decided by me | None added |
| Q5 | Are PostgreSQL and Redis available (Docker) for Phase 3 testing? | Phase 3 acceptance needs them | Assume Docker is installable |
| Q6 | Is a minimal CI workflow wanted before Phase 7? | It would protect Phases 2–6 | No — keep Phase 7 |
| Q7 | Preferred production server recipe: uvicorn with `--workers`, or gunicorn + uvicorn workers? | Drives Phase 5 assets | Decide from Phase 6 measurements; start with uvicorn |

## Risks to the roadmap itself

* **DB-01 is the largest unknown.** Project-owned migrations touch the CLI, the generator and the packaging verification;
  it may need to be split in two phases.
* Real-backend testing (Phases 3, 6, 8) depends on Docker or installed PostgreSQL/Redis, which this environment does not
  currently provide for PostgreSQL.
* Python 3.12 and 3.13 have never been executed against the suite; failures may appear when CI lands (Phase 7). Running
  them earlier would reduce that risk.
* Changing the logger name or `/health` payloads can break operators' dashboards; both need a compatibility note.
