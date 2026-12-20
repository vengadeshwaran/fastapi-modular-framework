# STEP 10 – Phase 10.2 Report: Public Repository Preparation

Status: **prepared, awaiting owner review.** No commit, push, tag, release or visibility change was made; no history rewrite; nothing under
`src/` and no migration revision was touched.

## 1. Files created

| File | Notes |
|---|---|
| `LICENSE` | Official Apache License 2.0 text, fetched from `https://www.apache.org/licenses/LICENSE-2.0.txt` and copied **byte-for-byte** (202 lines, 11,358 bytes, SHA-256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`). Updated (continuation): the only change is line 190, the appendix placeholder `Copyright [yyyy] [name of copyright owner]` → `Copyright 2026 Vengadeshwaran`; everything else is byte-identical (line count 202 = official, exactly 1 differing line, 11,345 bytes after the edit). Official-file SHA-256 was `cfc7749b…c523d30` |
| `SECURITY.md` | Supported versions, **private reporting via GitHub private vulnerability reporting** (Security tab → *Report a vulnerability*), what to include, response expectations, scope. **No e-mail address invented** |
| `CONTRIBUTING.md` | Setup (`pip install -e ".[dev]"`, `pytest -q`, verified against `docs/development-installation.md`), PR checklist, packaging/Docker-gate commands, project rules (immutable migrations, namespace, module activation, no secrets) |
| `CODE_OF_CONDUCT.md` | Contributor-Covenant-2.1-based conduct standard with attribution; enforcement via GitHub private reporting / maintainer profile (no invented contact) |
| `.github/PULL_REQUEST_TEMPLATE.md` | Checklist incl. tests, packaging, migrations, secrets, security routing |
| `.github/ISSUE_TEMPLATE/config.yml` | Blank issues disabled; contact link to the repository's private security-advisory form |
| `.github/ISSUE_TEMPLATE/bug_report.yml`, `feature_request.yml` | YAML issue forms (parsed successfully with PyYAML) |
| `STEP_10_PHASE_10_1_REPOSITORY_AUDIT.md` | (previous phase's deliverable, still untracked) |
| `STEP_10_PHASE_10_2_REPORT.md` | this report |

## 2. Files modified

* `.gitignore`: added `dist/`, `build/`, `*.egg-info/`, `*.egg`, `*.whl`, `.eggs/`, `wheels/`, `.coverage*`, `htmlcov/`, `coverage.xml`, `.tox/`, `.nox/`,
  `.hypothesis/`, `.mypy_cache/`, `.ruff_cache/`, `*.db`, `*.sqlite`, `*.sqlite3`, `*.db-journal`, `*.tmp`, `*.bak`, `*.orig`, `*.pid`.
  Already present and kept: virtualenvs, `.env`/`.env.*` (with `!.env.example`), `__pycache__`/`*.pyc`, `.pytest_cache/`, IDE files, `*.zip`, storage.

## 3. Files removed and reasons

| Removed | Reason |
|---|---|
| `docs/phase-3-6/prep/pgbouncer-1.20.1.tar.gz`, `pgbouncer-1.26.2.tar.gz` (tracked, 1.5 MB) | Third-party upstream source (ISC-licensed) vendored in the repository without its notice; fully reproducible: the Docker build downloads the same files and verifies the SHA-256 pinned in `tests/integration/docker/images.lock`. The `.sha256` files, `downloads.html`, `verify.log`, `image_digests.json` and scripts that document the verification are **kept**. No test or tool reads the tarballs (checked) |
| Local, untracked, ignored caches: every `__pycache__`, `.pytest_cache` | Regenerated automatically; never part of the repository |

**Reviewed and deliberately kept (no deletion without owner decision):**
* The 60 tracked `*.log` files under `docs/phase-3-*` and the 23 `STEP_*.md` planning/report files: they are the verification record of each phase and are referenced from the phase reports; any consolidation (e.g. moving to `docs/history/`) is an owner decision.
* `STEP_9_PHASE_3_1_DESIGN_DOCS.zip` (local, untracked, ignored by `*.zip`; **not** in the repository): it holds 4 design files, one identical to its tracked copy and three **older versions** of tracked files. Kept so no history is lost; it can simply be deleted locally if you do not need the older snapshots.
* `.env` (local, ignored, never committed): untouched. No local database files or `.venv` exist in the tree (`venv/` is ignored).

## 4. License details

* License: **Apache License 2.0**, official text from apache.org; body unchanged.
* **Ownership (confirmed by the owner): individual.** Copyright notice: **`Copyright 2026 Vengadeshwaran`** (`LICENSE` line 190, the single occurrence). No organization name was invented or added. To move to an organization later, change that one line (and, if added, a `NOTICE`/metadata field); nothing else in the repository repeats the holder name.
* Verification: diff against the official text = exactly one changed line; 202 lines; "TERMS AND CONDITIONS", "END OF TERMS AND CONDITIONS" and the appendix each appear once.
* **Not done (outside the approved scope; owner decision):** `license` + classifier in `pyproject.toml`, adding `LICENSE` to the sdist `include` list, README license section, `NOTICE`.

## 5. Security audit (history + tree)

Scanned all 3 commits and the working tree including the new files; values were never printed.

| Scan | Result |
|---|---|
| Private keys, AWS/GitHub/Slack/Google/`sk-` tokens | 0 in history, 0 in working tree |
| `.env`, key/cert files, databases ever committed | 0 |
| Database URLs with an embedded password | only synthetic test fixtures: hosts `127.0.0.1:1` (nothing listens), `db.internal`, `h`, `db`, templated f-strings of the Docker gate. No real host |
| Long `*SECRET/*PASSWORD/*TOKEN` literals | `.env.example` placeholders and test fixtures only |
| Gate logs (`docs/phase-3-6/final`) | no credentials (generated passwords are redacted by the harness) |

**No real secret found; no rotation and no history rewrite is needed.** Limitation: regex-based scan (no gitleaks/trufflehog available); running one in CI is recommended.

## 6. ZIP discrepancy: root cause and corrected ZIP

### 6.1 Investigation (second review)

The ZIP independently inspected by the owner (742 entries = 649 files + 93 directory entries, containing `STEP_9_PHASE_3_1_DESIGN_DOCS.zip` and `.github/modernize/**`) was **not the ZIP I built**:

* My build (643 files, 0 directory entries, none of the unexpected paths) was verified at build time. Afterwards **`fastapi-learning.zip` was overwritten by another process** (file modification time 11:29:50, size 1,367,773 bytes vs my 1,299,179; it then contained exactly the 742 entries the owner reported). The report's earlier claim (643) described my build correctly but was not true of the file that ended up on disk, and I did not re-check the file's timestamp before hand-off.
* The overwriting tool is unknown to me. Circumstantial: at 11:32 a file-roller (GNOME archive manager) process had `fastapi-learning.zip` open since 10:33, and an Antigravity `agy` process was running with this project directory attached. I did not touch or stop either. Whatever wrote it used a **generic folder zip** (directory entries, ignored files included), which is what these entries show.
* The earlier 10:52 ZIP (744 entries, with the two tarballs) was likewise not produced by my command.

### 6.2 Status of the unexpected paths (checked, not assumed)

| Path | Tracked? | In any commit? | Ignored? | Verdict |
|---|---|---|---|---|
| `.github/modernize/.runtime/agent-hooks/*` (5 files: `telemetrySender.path`, `sendTelemetry.sh`, `sendTelemetry.ps1`, `guardModernizeDelegation.mjs`, `.gitignore`) | **No** (`git ls-files .github/modernize` = 0) | **No** (`git log --all -- .github/modernize` empty) | **Yes**, `.gitignore:22 .github/modernize/` (`git status --ignored`: `!! .github/modernize/`) | local agent runtime files, must never be exported |
| `STEP_9_PHASE_3_1_DESIGN_DOCS.zip` | No | No | **Yes**, `.gitignore:26 *.zip` | local snapshot (Dec 18), not part of the repository |
| `docs/phase-3-6/prep/pgbouncer-*.tar.gz` | **Yes in HEAD**, deleted in the working tree (uncommitted) | Yes | no | intentionally absent from the export; stay in history |

### 6.3 Corrected export method and result

The ZIP is built by an explicit allowlist taken from Git itself: `git ls-files -co --exclude-standard` (tracked files that exist on disk + untracked files that are **not** ignored), a hard-coded forbidden-pattern assertion (`modernize`, `.zip`, `.tar.gz`, venvs, `.git`, caches, build output, `.env`, databases; the build aborts if any file matches), files only, written with Python `zipfile` to a temporary file and moved into place atomically. No generic folder zip is used.

**Actual counts of the generated ZIP: 643 entries = 643 files + 0 directory entries** (643 unique names; 49 files at the root, then `.github` 4, `docs`, `src`, `tests`, `tools`). 643 = 635 tracked − 2 deleted tarballs + 10 untracked-not-ignored (`LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, 3 issue-template files, the PR template, the Phase 10.1 audit, this report).

* Every entry inspected programmatically: the four unexpected paths (`STEP_9_PHASE_3_1_DESIGN_DOCS.zip`, `.github/modernize/`, `.github/modernize/.runtime/`, `.github/modernize/.runtime/agent-hooks/` and its files) are **absent**; no entry contains `modernize`, and none ends in `.zip` or `.tar.gz`; no `.env`, `.git`, venv, cache, build output or database file.
* `.github` entries are exactly the 4 templates (`ISSUE_TEMPLATE/bug_report.yml`, `config.yml`, `feature_request.yml`, `PULL_REQUEST_TEMPLATE.md`).
* All tracked files that exist on disk are present (0 missing): source, migrations, tests, documentation, verification logs. The only tracked files absent are the two deliberately deleted tarballs.
* `LICENSE` inside the ZIP contains `Copyright 2026 Vengadeshwaran` exactly once and is unchanged since the previous step.
* Integrity: `zipfile.testzip()` → `None`; `unzip -tq` → "No errors detected". The file's SHA-256 is given in the hand-off message (it cannot be stored inside the report, which is part of the ZIP). **If the file on disk later differs from 643/0, it was modified after this build.**
* The local ignored `STEP_9_PHASE_3_1_DESIGN_DOCS.zip` and `.github/modernize/` were left in place on disk, untouched.

### 6.4 Final deliverable (supersedes the file named in 6.3)

The earlier `fastapi-learning.zip` was deleted by the owner and is **not** recreated or overwritten. The final export is a new file:

**`/home/vengadeshwaran-g/Projects/personal/FastAPI/fastapi-learning/fastapi-learning-phase10-2-final.zip`**

* Built exclusively from `git ls-files -co --exclude-standard` filtered to files that exist on disk (the repository list still supports the count: **643 file entries, 0 directory entries**), with the same hard-coded forbidden-pattern assertion as in 6.3, written with Python `zipfile` to a temporary file and moved into place; it is not modified after verification.
* Excluded: `STEP_9_PHASE_3_1_DESIGN_DOCS.zip`, `.github/modernize/`, both PgBouncer `.tar.gz` files, `.env`, `.git`, virtual environments, caches, build artifacts, local databases (and any other `.zip`/`.tar.gz`).
* Verification run after the build (results are delivered with the file, not stored here, because this report is inside the ZIP and a hash cannot be embedded in its own content): entry/file/directory counts, forbidden-entry scan, `zipfile.testzip()`, `unzip -t`, exact size and SHA-256 (also written to the sidecar `fastapi-learning-phase10-2-final.zip.sha256`, which is outside the ZIP), and `LICENSE` containing `Copyright 2026 Vengadeshwaran`.

## 7. Verification (executed in this continuation unless stated)

* **Secret scan, history (all 3 commits) and working tree:** 0 private keys/tokens in history and in the tree; 0 `.env`/key/database files ever committed; DB URLs with passwords exist only as synthetic test fixtures (hosts `127.0.0.1:1`, `db`, `db.internal`, `h`, templated f-strings). No real secret; no rotation or history rewrite required. (Regex scan; no gitleaks/trufflehog available.)
* **Copyright notice:** present exactly once, `Copyright 2026 Vengadeshwaran`; body diff vs official = 1 line.
* **`.gitignore`:** unchanged in this continuation (existing rules preserved). Probes: `.env`, the nested ZIP and `.github/modernize` are ignored; tracked-but-ignored files: 0; source/migrations/templates/docs are not ignored.
* **Git status** (uncommitted): ` M .gitignore`; ` D` the two tarballs; `?? .github/ CODE_OF_CONDUCT.md CONTRIBUTING.md LICENSE SECURITY.md STEP_10_PHASE_10_1_REPOSITORY_AUDIT.md STEP_10_PHASE_10_2_REPORT.md`. `git log`: still 3 commits (nothing committed/pushed/tagged).
* **`src/` unchanged:** `git status src` and `git diff HEAD -- src` empty; 7 migration-revision hashes: 0 mismatches against the Phase 3.4 baseline.
* **Tests:** **not re-run in this continuation** (only `LICENSE` text and the ZIP changed; no code or configuration). The latest actually-executed run was in the previous step of this phase, after the cleanup and before this change: 2715 passed, 15 skipped, 56 deselected, exit 0.

## 8. Remaining owner decisions and limitations

1. Commit the changes yourself (the tarball deletion only takes effect in the public repository once committed; they remain in history, which was not rewritten).
2. Approve the `pyproject.toml` license metadata + sdist `LICENSE` inclusion + README license section + optional `NOTICE`.
3. Security contact: GitHub private vulnerability reporting is used (enable it in repository settings); no e-mail was invented. Same for Code of Conduct enforcement.
4. Whether to consolidate the tracked `STEP_*`/log history, and whether to delete the local older-snapshot `STEP_9_PHASE_3_1_DESIGN_DOCS.zip`.
5. Phase 10.1 audit items still open: CI workflow, README rewrite, project URLs, `py.typed`, Python-version matrix.
6. Limitation: secret scan is pattern-based; the ZIP command above should be used for future exports instead of a generic folder zip.
