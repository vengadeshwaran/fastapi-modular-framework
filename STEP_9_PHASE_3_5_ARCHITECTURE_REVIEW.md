# STEP 9 – Phase 3.5: Migration Validation & Safety Checks — Architecture Review

Status: **PLAN REVIEW ONLY.** Nothing implemented; no source, revision, test or config changed; no migration run. Phase 3.4 is treated as approved on the owner's statement. PostgreSQL/PgBouncer are Phase 3.6 and are not claimed anywhere.

## 1. Compliance with approved decisions and constraints
| Constraint / decision | Plan | Verdict |
|---|---|---|
| Two independent Alembic environments | Chains validated per scope by a static graph; cross-scope checks are a separate stage; no merged graph | Compliant |
| Do not modify migrations 0001–0007 | Read only; SHA-256 comparison against the 3.4 baseline (S5) | Compliant |
| Project migration ownership rules (3.1 §3, AD-4/AD-9) | MC-X-3/4/5/6 enforce them on hand-written files; model-side checks reuse `ownership` | Compliant |
| `framework_requires` never an Alembic edge (L-1) | X3 test; MC-X-1 flags framework ids as edges, MC-X-2 validates the annotation only | Compliant |
| Do not weaken 3.4 rollback protections | No edit to rollback/reset/runtime guard; collision collector is a non-raising twin that the raising API delegates to; all 3.2–3.4 tests run unchanged | Compliant (risk R-7 tracked) |
| No session-level advisory locks | The check takes no lock at all; guard S1 extended | Compliant |
| No PostgreSQL/PgBouncer testing | Section 9 of the test plan lists specs only; MC-DB-8 stub-tested | Compliant |
| Do not change approved 3.1 architecture | Implements §5.2/§7.2 as written; additions (`--offline`, `--json`, extra ids) are optional flags/ids flagged for approval, none alter behaviour of existing commands | Compliant, with the additions listed in §3 |
| Read-only, never executes migrations | Static-by-default analysis; no `upgrade()/downgrade()`, no `command.*`, no `ScriptDirectory`; Recorder + byte-identity + sentinel tests | Compliant |
| Core install has no SQLAlchemy/Alembic | Static stages and `--offline` are stdlib-only; DB/models stages import lazily; test D13/S3 | Compliant |

## 2. Findings that shape the design
1. **The 3.4 "shared validation service" was not actually built.** Detection functions exist and are used by `migrate`/`rollback`/`reset`, but each raises on the first problem. A CI gate needs all problems, so 3.5 adds the aggregating service on top (decision recorded here to keep the history honest). It does not alter 3.4 behaviour.
2. **Alembic's `ScriptDirectory` imports revision modules.** Using it for `migrate:check` would execute module-level code of untrusted/in-development files and stop at the first error. Hence the static AST graph (Q-4). Conformance with Alembic is enforced by test G11 so two parsers cannot silently diverge.
3. **`load_project_scope` is fail-fast.** One configuration problem hides the rest. The plan reports the first configuration error and skips dependent stages explicitly (`SKIP`), rather than guessing.
4. **Existing detectors cover only part of the "operates on reserved tables" rule.** `created_tables` sees `create_table`/`rename_table` only; the approved §3.4(2) rule speaks of `op.*` first arguments. MC-X-4 closes this gap; it will be the main source of false-negative/false-positive risk and is covered by positive and negative cases.
5. **JSON for `migrate:check` is not in the approved design.** Phase 3.4 D-5 limited JSON to status/history. The user's objective says "if specified in the approved design"; it is **not** specified, so JSON is a proposal requiring explicit approval (Q-1). If declined, objective 9 is documented as intentionally not delivered and tests CL9–CL13 are dropped; nothing else changes.
6. **`health` and `deploy_check` see the framework scope only** (3.4 L-9). `health` is listed under 3.5 in the roadmap but not in the owner's objectives (Q-5); `deploy_check` stays out of scope.
7. **Docs debt scheduled for 3.5** (README "0001–0004", additive policy, FK contract) is real and verified in the repo (Q-6).

## 3. Additions beyond the literal approved text (need explicit approval)
| Item | Why | If declined |
|---|---|---|
| `--json` (Q-1) | CI/machine use; consistent with D-5 | Drop CL9–CL13; human output only |
| `--offline` (Q-2) | CI without a database; without it an unreachable DB is an error, so no silent safety-gate skip | Always require DB for MC-DB stage |
| Stable finding ids `MC-*` | machine/CI references; docs | Free-text only (not recommended) |
| MC-X-7/8 heuristic warnings | catch raw SQL / dynamic names static analysis cannot prove | Omit; document blind spot |
| `health` for both scopes (Q-5) | roadmap item; closes L-9 for `health` | Defer; documented gap |

## 4. Limitations (stated, not hidden)
* Static analysis cannot see dynamic table names, raw SQL semantics or operations produced by helper functions; these yield warnings, never a pass guarantee. Runtime pre-flight and the ownership filter remain the enforcement layer.
* `--models` imports project code in the CLI process (side effects possible); opt-in only.
* `compare_metadata` dry run on SQLite only in 3.5; PostgreSQL type-reflection fidelity (false pending operations) is a 3.6 item.
* MC-DB-8 lock-key diagnostic is stub-tested; equality with the real migration key on PostgreSQL is a 3.6 item.
* A check passing proves the configured policy holds, not that the migrations are semantically correct.
* The new static parser handles the constructs Alembic templates generate (and tuples/annotated assignments); exotic forms (computed ids) are reported as errors (G13) rather than guessed.

## 5. Risks (summary; detail in the implementation plan §5)
R-1 false negatives from static analysis; R-2 false positives blocking CI (warnings only for heuristics); R-3 parser divergence from Alembic (conformance test); R-4 project import side effects (opt-in); R-5 silent skips (explicit `--offline`); R-6 write during dry run (read-only connection, Recorder); R-7 preflight refactor regression (raising API pinned by existing tests); R-8 command list/test pins (one planned flip, reported); R-9 scope creep into 3.6; R-10 database-name disclosure.

## 6. Security and privacy review
* No secrets: messages and JSON are built from ids, project-relative paths and table names; DB errors reduced to a fixed message; URL/credential redaction asserted (CL15, S8).
* No writes anywhere: SQLite bytes, project tree and DB statements verified unchanged.
* No lock: cannot block or be blocked by migrations (relevant to PgBouncer transaction pooling, verified in 3.6).
* Works in production by design (read-only); the production framework-rollback block is unchanged.
* Untrusted revision files are parsed, never imported or executed in the default run.

## 7. Decisions requested
| ID | Decision | Recommendation |
|---|---|---|
| Q-1 | JSON output for `migrate:check` (not in approved design) | Approve |
| Q-2 | `--offline`; unreachable DB without it is an error | Approve |
| Q-3 | No project-code import unless `--models` | Approve |
| Q-4 | Static revision graph, no `ScriptDirectory` | Approve |
| Q-5 | Include `health` two-scope status | Approve (minimal) |
| Q-6 | Docs package in 3.5 | Approve |
| Q-7 | Warnings never fail; `--strict` deferred | Approve |
| Q-8 | Pending autogenerate operations under `--models` = error | Approve |
| Q-9 | Print DB name and lock key under `--models` (PostgreSQL) | Approve (diagnostic, 3.1-approved) |
| Q-10 | Severity of an unmet-but-pending `framework_requires` (D6): warning vs error | Warning if the same `migrate --scope all` run would satisfy it, otherwise error |

## 8. Acceptance (see implementation plan §6 for the full list)
Registered read-only command; all catalogue ids tested positive and negative; no import/execution of revision code by default; no lock, no write; independent chains; cross-scope and ownership problems all reported in one run; JSON per decision; docs corrected; regression green except one reported flip; 0001–0007 unchanged; PostgreSQL/PgBouncer explicitly not tested.

## 9. Confirmation
**Nothing was implemented.** Only these three planning documents were created. No source code, migration revision, test, configuration, packaging file or archive was modified; no migration, test or database command was run for this plan; no PostgreSQL, PgBouncer or Docker was used; no phase is marked approved or completed. Awaiting your approval and answers to Q-1…Q-10.
