"""Which framework revision a project revision needs (STEP 9 Phase 3.3; Arch §5.4).

Standard library only. The map is the framework's reserved-table registry (``names.RESERVED_FRAMEWORK_TABLES``): a project table with a
foreign key to ``users`` needs revision ``0001`` to have been applied, one referencing ``roles`` needs ``0004``.
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi_modular_framework.migrations.names import RESERVED_FRAMEWORK_TABLES


def required_framework_revision(tables: Iterable[str]) -> str | None:
    """The newest framework revision (by the chain's numeric prefix) that created any of ``tables``; ``None`` if none is a framework table."""
    revisions = {RESERVED_FRAMEWORK_TABLES[t] for t in tables if t in RESERVED_FRAMEWORK_TABLES}
    return max(revisions, key=lambda r: (int(r.split("_", 1)[0]), r)) if revisions else None
