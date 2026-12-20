# STEP 9 – Phase 3.4: Migration Execution & Rollback Management — Architecture Review

Status: **PLAN / REVIEW ONLY (revision 1).** No implementation, no migration run, no test executed, no phase marked completed. Phases 3.5 and 3.6 are not started.
Companions: `STEP_9_PHASE_3_4_IMPLEMENTATION_PLAN.md`, `STEP_9_PHASE_3_4_TEST_PLAN.md`.
Method: the approved Phase 3.1 documents were compared with the code as it exists after Phase 3.3 (files and line evidence are cited in the implementation plan §1).
Nothing below changes an approved decision; limitations are listed separately (§3) as the request requires.

## 1. Current implementation findings (summary; details in the implementation plan §1)
* Implemented and verified in code: independent scopes and version tables; `migrate/status/history --scope`; read-only collision pre-flight (CF-1/2/3) and `framework_requires`
  enforcement for upgrades; transaction-scoped advisory lock (key from the server-reported database name, same for both scopes and both directions, no session locks, configurable
  timeouts); one explicit transaction per scope; ownership filter, FK contract, `drop_table` suppression; atomic no-clobber revision creation; redacted errors.
* **Defects relative to the approved design (not new decisions):**
  1. `rollback` and `migrate:reset` ignore the project scope entirely and act on the **framework** chain (`for_project` ⇒ framework). With project migrations configured, `rollback` can undo `users`/`roles` migrations. AD-5 requires project as the default.
  2. `rollback` has **no production protection**; AD-5/Q6 require framework rollback to be blocked completely and OD-4 requires typed target confirmation for project rollback.
  3. No static irreversible list: `0003` fails *during* execution; OD-7 requires refusal *before* changing anything (reset) and Arch §5.3 requires it for rollback.
  4. No "applied project revision requires the revision being undone" check (Arch §5.4); only upgrades enforce `framework_requires`.
  5. Rollback uses a relative Alembic target resolved after the lock (race between confirmation and execution).
  6. `migrate:check` does not exist (scheduled for 3.5); no migration command emits JSON.
* Unverifiable today: any PostgreSQL or PgBouncer behaviour (by design, Phase 3.6); SQLite transactional-DDL behaviour on failure (to be characterised, not assumed).

## 2. Compliance with the approved decisions (table the owner can audit)
| Approved decision / constraint | Phase 3.4 treatment | Change? |
|---|---|---|
| Two independent Alembic environments, independent version tables | unchanged; tests X6, X7, X18 | no |
| Framework revisions 0001–0007 unchanged, additive within a major version | unchanged; RG3 hash comparison; new irreversible list is **derived from**, not applied to, the files | no |
| Project revision chains must not reference framework revisions | **strengthened**: CF-6 refuses `down_revision`/`depends_on` naming a framework id; `framework_requires` stays a non-Alembic annotation (see L-1) | no (enforcement added) |
| Ownership by mapped-class module; shared `Base` | untouched | no |
| No `drop_table` for framework/unknown tables from autogenerate; downgrades drop only same-revision tables | untouched; generation not modified | no |
| FK targets limited to `users.id`/`roles.id` | enforced additionally for **hand-written** revisions (CF-7) | no (enforcement added) |
| Project data migrations must not import framework models/services | already checked post-generation; reused in pre-flight for existing files | no |
| Transaction-scoped advisory lock, one key per database, configurable timeouts, no session locks | reused as is; coverage extended to rollback/reset (LK1–LK7); PostgreSQL/PgBouncer proof deferred to 3.6 | no |
| AD-5: `rollback` default = project when configured; `all` not accepted; framework rollback blocked in production, no override; project rollback in production needs typed target | **implemented** (currently missing) | closes a gap |
| OD-4 typed target / `--yes --confirm-revision`; `--yes` alone fails | implemented | closes a gap |
| OD-7 reset pre-flight before any change | implemented | closes a gap |
| `migrate:reset` blocked in production | kept, extended to all scopes | no |
| `migrate:check` in Phase 3.5 | not implemented in 3.4 unless owner decides (D-1) | no |

## 3. Limitations and open points found (documented separately; none silently changed)
| ID | Finding | Effect | Proposed handling |
|---|---|---|---|
| L-1 | Wording tension: "project migrations must never depend on framework revision IDs" vs Arch §5.4/AD-10 `framework_requires = "<framework revision>"`, which stores a framework revision **id** inside a project revision file. | None technically: it is a module-level string read statically; it adds no Alembic edge and no shared chain. But it does couple a project file to a framework id, and the framework's ids are a compatibility surface. | Keep AD-10 (approved) and state the clarification in the docs: *dependency edges are forbidden; a documented minimum-framework annotation is allowed.* CF-6 enforces the edge rule. **Owner to confirm the interpretation.** |
| L-2 | The expected-current guard is a **new runtime attribute** (small, backward-compatible) — not in Phase 3.1. It exists only because Alembic resolves a relative target (`-N`) after the lock. | Without it the executed target can differ from the confirmed one under concurrency. | D-4: approve a guard; it neither changes the lock design nor the env contract; absent ⇒ unchanged behaviour. |
| L-3 | Production/irreversible protections apply to the **framework scope in every layout**, including projects that own an `alembic.ini` (framework checkouts). | Slight behaviour change for legacy layouts in production. | Intended by AD-5 (framework rollback blocked completely); documented; asserted in RG6. Owner to confirm that legacy layouts are included. |
| L-4 | `rollback --to REVISION` and `--confirm-revision` are new options; AD-5/OD-4 define the confirmation but not an explicit-target flag. | CLI surface grows. | D-2 (recommended yes); one resolver shared with `--steps`. |
| L-5 | CF-5 (refuse a pending project revision creating an already-existing table) goes beyond 3.3's CF-2. It is consistent with OD-C but not literally listed in Phase 3.1. | Earlier, clearer failure; possible rejection of setups that previously failed only at DDL time. | D-3 (recommended yes). Dynamic names only warn. |
| L-6 | Static (AST) analysis cannot see table names/foreign keys built dynamically or by helper functions. | Pre-flight can miss collisions; the database error remains the last line of defence (rolled back on PostgreSQL, possibly partial on SQLite). | Warnings, never silent success; documented limitation (also in 3.3). |
| L-7 | SQLite DDL transactionality on failure is **unknown** for this stack; "partial migration" behaviour on SQLite is therefore characterised by tests, not promised. | Failed rollback/reset/upgrade may leave partial state on SQLite/other dialects. | Pre-flight moves foreseeable failures before DDL; messages state the limitation; recovery = backup restore; no automatic `stamp`. |
| L-8 | Exit code for an invalid `--scope` was 1 in 3.3 (`MigrationError`); 2 is the CLI's usage convention. | One exit-code change. | D-6 (recommended yes). |
| L-9 | `health` and `deploy_check` inspect the framework scope only; with project migrations configured they may report "up to date" while project revisions are pending. | Operational blind spot until 3.5. | Out of scope; recorded here so the 3.5 plan includes it. |
| L-10 | Multi-application databases: pending-revision collision checks see only **this** application's revisions; another application's pending revision cannot be seen. | Two applications creating the same table name still fail at DDL on the second. | CF-5 catches it **after** the first application created the table (tested X19); advisory lock serialises them; documented. |
| L-11 | JSON output does not exist for migration commands. | None today. | D-5; dataclasses carry `as_dict()` either way. |
| L-12 | The 64-bit lock key can in theory collide with a foreign advisory lock (approved in 3.1; harmless wait). | none new | unchanged |

## 4. Decisions requested (identical IDs to the implementation plan §9)
D-1 `migrate:check` command stays in 3.5 (service now) · D-2 `rollback --to` · D-3 CF-5 · D-4 expected-current guard · D-5 JSON only for read-only commands · D-6 exit 2 for invalid scope · D-7 project-only `migrate:reset` allowed outside production.
Additionally to confirm: **L-1** interpretation and **L-3** legacy-layout coverage.

## 5. Proposed changes, files, sequence, dependencies
Authoritative lists are in the implementation plan (§3 files, §4 sequence T0–T13 with dependencies). In summary:
* shared services (`migration_plan.py`, `migration_report.py`, extensions of `migrations.py` and `migration_preflight.py`) hold all logic; the five commands become thin;
* `runtime.py` gains the expected-current guard; `names.py` gains `IRREVERSIBLE_FRAMEWORK_REVISIONS`; `errors.py` gains `MigrationUsageError`;
* tests first (T1), then T2–T9 in the dependency order shown; docs and packaging scenarios (T11–T12); full regression and delivery (T13).

## 6. Risks and mitigations
Full register in the implementation plan §5 (R-1…R-10). The ones that matter most for approval:
| Risk | Why it matters | Mitigation |
|---|---|---|
| Default-scope change of `rollback`/`reset` | behaviour change for projects with project migrations | it is the approved AD-5; affects only projects generated/initialised in 3.3+; release note; `--scope framework` remains |
| Protections accidentally weakening framework-rollback blocking | owner restriction: never weaken | block evaluated **first**, before database access, ignores every flag; tests RB8 (four variants) and PK3 |
| False positives of static checks | could block legitimate revisions | literal-only checks; warnings for dynamic; each rule has negative tests |
| Concurrency claims without PostgreSQL | easy to over-claim | PG/PB scenarios are specifications only; reports state "not tested"; SQLite tests are characterisation |
| Partial state on SQLite | data safety | pre-flight before DDL; explicit messages; no automatic repair |

## 7. Acceptance criteria (review level)
The owner can approve implementation when: the decisions D-1…D-7, L-1 and L-3 are answered; the compliance table (§2) shows no weakened decision; the test plan's PG/PB rows are
accepted as **specifications for 3.6**; and the plan's acceptance list (implementation plan §6) is accepted as the definition of done for Phase 3.4.

## 8. Confirmation
This review, the implementation plan and the test plan were produced by reading code and documents only. **No application source, migration revision, test or configuration was modified; no database migration or test was run; no PostgreSQL, PgBouncer or Docker was used; no phase is marked completed; Phase 3.4 implementation, Phase 3.5 and Phase 3.6 were not started.**
