"""Human and JSON renderings of migration state, shared by ``migrate:status`` and ``migrate:history`` (STEP 9 Phase 3.4)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi_modular_framework.cli.utils import console

if TYPE_CHECKING:
    from fastapi_modular_framework.cli.services.migrations import MigrationStatus, RevisionInfo


def print_status(status: "MigrationStatus") -> None:
    console.info(f"Current Revision: {', '.join(status.current) or 'none (no migrations applied)'}")
    console.info(f"Latest Revision: {', '.join(status.heads) or 'none (no migrations found)'}")
    console.info(f"Applied Migrations: {len(status.applied)}")
    console.info(f"Pending Migrations: {len(status.pending)}")

    if status.has_multiple_heads:
        console.info(f"Branches: {len(status.heads)} heads ({', '.join(status.heads)})")
    if status.applied:
        console.info("Applied:")
        for info in status.applied:
            console.info(f"  ✔ {info.revision}  {info.message}")
    if status.pending:
        console.info("Pending:")
        for info in status.pending:
            console.info(f"  → {info.revision}  {info.message}")

    if status.unknown_current:
        console.warning(f"Database revision(s) not found in scripts: {', '.join(status.unknown_current)}")
        console.info("Status: Database revision is unknown to this project.")
    elif status.has_multiple_heads:
        console.warning("Multiple migration heads: merge them with 'alembic merge heads'.")
        console.info("Status: Branched migration history.")
    elif not status.heads:
        console.info("Status: No migrations found.")
    elif status.pending:
        console.info("Status: Pending migrations available.")
    else:
        console.info("Status: Database is up to date.")


def print_history(history: "list[RevisionInfo]") -> None:
    if not history:
        console.info("No migrations found.")
        return
    console.info("Migration History (oldest first)")
    for info in history:
        parents = ", ".join(info.parents) or "-"
        markers = []
        if info.is_head:
            markers.append("head")
        if len(info.parents) > 1:
            markers.append("merge")
        if info.branch_labels:
            markers.append("branch: " + ",".join(info.branch_labels))
        suffix = f"  [{'; '.join(markers)}]" if markers else ""
        console.info(f"{info.order:>3}. {info.revision}  <- {parents}  {info.message}{suffix}")
    heads = [i.revision for i in history if i.is_head]
    if len(heads) > 1:
        console.warning(f"Multiple heads: {', '.join(heads)}")


def status_dict(name: str, status: "MigrationStatus") -> dict[str, object]:
    def entries(items: "tuple[RevisionInfo, ...]") -> list[dict[str, str]]:
        return [{"revision": i.revision, "message": i.message} for i in items]

    return {
        "name": name,
        "current": list(status.current),
        "heads": list(status.heads),
        "applied": entries(status.applied),
        "pending": entries(status.pending),
        "unknown": list(status.unknown_current),
    }


def history_dict(name: str, history: "list[RevisionInfo]") -> dict[str, object]:
    return {
        "name": name,
        "revisions": [
            {
                "order": i.order,
                "revision": i.revision,
                "parents": list(i.parents),
                "message": i.message,
                "is_head": i.is_head,
                "branch_labels": list(i.branch_labels),
            }
            for i in history
        ],
    }


# ---------------------------------------------------------------------------------------------------- migrate:check (Phase 3.5)

_LABELS = {"error": "FAIL", "warning": "WARN", "info": "INFO", "skip": "SKIP"}


def print_check(report: "object") -> None:
    """Human rendering of a :class:`migration_validation.Report` (the JSON form is ``Report.to_dict``)."""
    findings = report.findings  # type: ignore[attr-defined]
    console.info("Migration Check" + (" (offline: database checks skipped)" if report.offline else ""))  # type: ignore[attr-defined]
    for scope in ("framework", "project", "all"):
        group = [f for f in findings if f.scope == scope]
        if not group:
            continue
        console.info()
        console.info({"framework": "Framework migrations", "project": "Project migrations", "all": "Database"}[scope])
        for f in group:
            where = f"  [{f.file}]" if f.file else ""
            console.info(f"  [{_LABELS[f.severity]}] {f.id}  {f.message}{where}")
            if f.fix and f.severity in ("error", "warning"):
                console.info(f"         fix: {f.fix}")
    console.info()
    d = report.to_dict()  # type: ignore[attr-defined]
    s = d["summary"]
    console.info(f"Result: {s['errors']} errors, {s['warnings']} warnings, {s['info']} info, {s['skipped']} skipped")
