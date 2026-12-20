"""Helpers for the Phase 3.5 tests (SQLite only; no PostgreSQL, PgBouncer or Docker)."""

from __future__ import annotations

from pathlib import Path

from fastapi_modular_framework.cli.services import migration_validation as mv

from tests.phase34_helpers import (  # noqa: F401
    FRAMEWORK_HEAD,
    Recorder,
    applied_project,
    create_table_revision,
    database_bytes,
    invoke,
    isolate,
    project_with,
    requires,
    revision_source,
    use_database,
    write_project,
)


def check(root: Path, scope: str = "all", **kwargs) -> "mv.Report":  # type: ignore[no-untyped-def]
    """Validate offline unless a database was asked for explicitly."""
    kwargs.setdefault("offline", True)
    return mv.validate(root, scope, **kwargs)


def ids(report: "mv.Report", severity: str | None = None) -> set[str]:
    return {f.id for f in report.findings if severity is None or f.severity == severity}


def of(report: "mv.Report", finding_id: str) -> list["mv.Finding"]:
    return [f for f in report.findings if f.id == finding_id]


def tree_snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


def rev(rev_id: str, down: str | None, upgrade: str = "pass", downgrade: str = "pass", extra: str = "") -> str:
    source = revision_source(rev_id, down, upgrade, downgrade, rev_id)
    return source + ("\n" + extra + "\n" if extra else "")


def table_rev(rev_id: str, down: str | None, table: str) -> str:
    return create_table_revision(rev_id, down, table)
