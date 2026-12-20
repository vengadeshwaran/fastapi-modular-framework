"""Helpers for the Phase 3.3 tests (SQLite only; no PostgreSQL, PgBouncer or Docker)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

from fastapi_modular_framework.cli.generators.project import ProjectGenerator

SECRET = "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"
GOLDEN = Path(__file__).parent / "data" / "phase33_generator_golden.json"
MIGRATIONS_FILES = {
    "migrations/.fastapi-modular-migrations",
    "migrations/env.py",
    "migrations/script.py.mako",
    "migrations/versions/.gitkeep",
    "migrations/README.md",
}


def generate_project(tmp_path: Path, name: str = "Blog", modules: tuple[str, ...] | None = ("database",)) -> tuple[Path, str]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    result = ProjectGenerator(tmp_path, modules=modules).generate(name)
    return result.target, result.names.package


def strip_skeleton(root: Path) -> None:
    """Make a generated project look like one created before Phase 3.3 (no skeleton, no migrations table)."""
    shutil.rmtree(root / "migrations")
    text = (root / "pyproject.toml").read_text()
    (root / "pyproject.toml").write_text(text[: text.index("# Project migrations")])


def tree_digests(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def golden(key: str) -> dict[str, str]:
    return json.loads(GOLDEN.read_text())[key]


def cli(root: Path, *args: str, db: str | None = None, env: dict[str, str] | None = None, input: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run the framework CLI in a fresh interpreter with the project as working directory."""
    full = {k: v for k, v in os.environ.items() if k not in {"DATABASE_URL", "FRAMEWORK_MODULES", "FRAMEWORK_SETTINGS_FACTORY"}}
    full.update({"ENVIRONMENT": "development", "JWT_SECRET_KEY": SECRET, "PYTHONDONTWRITEBYTECODE": "1"})
    if db:
        full["DATABASE_URL"] = db
    full.update(env or {})
    return subprocess.run(
        [sys.executable, "-c", "from fastapi_modular_framework.cli.main import main; main()", *args],
        cwd=root, env=full, capture_output=True, text=True, timeout=180, input=input,
    )


def out(proc: subprocess.CompletedProcess[str]) -> str:
    return proc.stdout + proc.stderr


def sqlite_url(tmp_path: Path, name: str = "db.sqlite") -> str:
    return f"sqlite:///{tmp_path / name}"


def sqlite_tables(url: str) -> set[str]:
    path = url.removeprefix("sqlite:///")
    if not Path(path).exists():
        return set()
    with sqlite3.connect(path) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def sqlite_rows(url: str, table: str) -> list[str]:
    with sqlite3.connect(url.removeprefix("sqlite:///")) as conn:
        return [r[0] for r in conn.execute(f'SELECT version_num FROM "{table}"')]


def revision_files(root: Path) -> list[Path]:
    """Revision files in chain order (oldest first); file names carry random ids, so name order is not chain order."""
    import re

    files = list((root / "migrations" / "versions").glob("*.py"))
    parents: dict[str, str | None] = {}
    by_id: dict[str, Path] = {}
    for path in files:
        text = path.read_text()
        rev = re.search(r"^revision(?:: str)? = ['\"]([^'\"]+)['\"]", text, re.M).group(1)
        down = re.search(r"^down_revision[^=\n]*= (?:['\"]([^'\"]+)['\"]|None)", text, re.M).group(1)
        parents[rev], by_id[rev] = down, path
    ordered: list[Path] = []
    placed: set[str | None] = {None}
    while len(ordered) < len(files):
        step = sorted(r for r, d in parents.items() if d in placed and by_id[r] not in ordered)
        if not step:
            return sorted(files)
        for rev in step:
            ordered.append(by_id[rev])
            placed.add(rev)
    return ordered


def upgrade_body(path: Path) -> str:
    text = path.read_text()
    return text[text.index("def upgrade"): text.index("def downgrade")]


def downgrade_body(path: Path) -> str:
    text = path.read_text()
    return text[text.index("def downgrade"):]


POST_MODEL = '''"""Post model."""

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from fastapi_modular_framework.database.base import Base


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
'''
