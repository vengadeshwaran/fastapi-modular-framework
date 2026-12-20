"""Phase 3.5 - ``--models`` (imports project code, so every case runs in a fresh interpreter)."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import textwrap

from tests.phase33_helpers import cli, out, sqlite_url
from tests.phase35_helpers import isolate, project_with, table_rev  # noqa: F401

MODEL = '''
from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column
from fastapi_modular_framework.database import Base


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
'''


def project(tmp_path: Path, models: str = MODEL, revisions: dict[str, str] | None = None) -> Path:
    root = project_with(tmp_path, revisions if revisions is not None else {"0001_a.py": table_rev("p1", None, "posts")})
    (root / "blogapp" / "models" / "post.py").write_text(textwrap.dedent(models))
    return root


def run(root: Path, *args: str, db: str | None = None):  # type: ignore[no-untyped-def]
    return cli(root, "migrate:check", *args, db=db)


def report(proc) -> dict:  # type: ignore[no-untyped-def]
    return json.loads(proc.stdout)


def finding_ids(proc) -> set[str]:  # type: ignore[no-untyped-def]
    return {f["id"] for f in report(proc)["findings"]}


def test_m2_default_run_does_not_import_project_code(tmp_path: Path) -> None:
    marker = tmp_path / "imported"
    root = project(tmp_path / "p", f'open({str(marker)!r}, "w").write("x")\n' + MODEL)
    proc = run(root, "--offline", "--json")
    assert proc.returncode == 0 and not marker.exists(), out(proc)


def test_m1_clean_models(tmp_path: Path) -> None:
    root = project(tmp_path)
    db = sqlite_url(tmp_path)
    assert cli(root, "migrate", db=db).returncode == 0
    proc = run(root, "--models", "--json", db=db)
    assert proc.returncode == 0 and report(proc)["ok"], out(proc)


def test_m3_models_import_failure_is_named_without_traceback(tmp_path: Path) -> None:
    root = project(tmp_path / "p", "raise RuntimeError('SECRETVALUE')\n")
    proc = run(root, "--models", "--offline", "--json")
    assert proc.returncode == 1 and "MC-MOD-1" in finding_ids(proc)
    assert "SECRETVALUE" not in out(proc) and "Traceback" not in out(proc)


def test_m4_duplicate_table_mapping(tmp_path: Path) -> None:
    root = project(tmp_path / "p", MODEL)
    (root / "blogapp" / "models" / "other.py").write_text(textwrap.dedent(MODEL).replace("class Post", "class Other"))
    proc = run(root, "--models", "--offline", "--json")
    assert proc.returncode == 1 and "MC-MOD-2" in finding_ids(proc)


def test_m5_project_class_maps_framework_table(tmp_path: Path) -> None:
    root = project(tmp_path / "p", MODEL.replace('"posts"', '"users"'))
    proc = run(root, "--models", "--offline", "--json")
    assert proc.returncode == 1 and finding_ids(proc) & {"MC-MOD-3"}


def test_m6_model_foreign_key_contract(tmp_path: Path) -> None:
    fk = MODEL.replace("from sqlalchemy import Integer", "from sqlalchemy import ForeignKey, Integer") + '    q: Mapped[int] = mapped_column(Integer, ForeignKey("queued_jobs.id", ondelete="CASCADE"))\n'
    proc = run(project(tmp_path / "p", fk), "--models", "--offline", "--json")
    assert proc.returncode == 1 and "MC-MOD-4" in finding_ids(proc)


def test_m7_no_project_tables_warns(tmp_path: Path) -> None:
    proc = run(project(tmp_path / "p", "x = 1\n", {}), "--models", "--offline", "--json")
    assert proc.returncode == 0 and "MC-MOD-5" in finding_ids(proc)


def test_m9_m10_pending_autogenerate_operation_is_an_error_and_never_drops(tmp_path: Path) -> None:
    root = project(tmp_path / "p", MODEL, {})  # model without any revision
    db = sqlite_url(tmp_path)
    assert cli(root, "migrate", "--scope", "framework", db=db).returncode == 0
    conn = sqlite3.connect(db.removeprefix("sqlite:///"))
    conn.execute("CREATE TABLE stray (id INTEGER)")
    conn.commit()
    conn.close()
    proc = run(root, "--models", "--json", db=db)
    data = report(proc)
    assert proc.returncode == 1 and "MC-DB-6" in finding_ids(proc), out(proc)
    text = json.dumps(data)
    assert "remove_table" not in text and "drop_table" not in text and "users" not in text
    assert "MC-DB-7" in finding_ids(proc) and "stray" in text  # unknown table is listed (warning)


def test_m11_pending_project_revisions_skip_the_dry_run(tmp_path: Path) -> None:
    root = project(tmp_path / "p")
    db = sqlite_url(tmp_path)
    assert cli(root, "migrate", "--scope", "framework", db=db).returncode == 0
    data = report(run(root, "--models", "--json", db=db))
    assert any(f["id"] == "MC-DB-6" and f["severity"] == "skip" for f in data["findings"])


def test_m12_m14_sqlite_lock_key_skipped_and_database_unchanged(tmp_path: Path) -> None:
    root = project(tmp_path / "p")
    db = sqlite_url(tmp_path)
    assert cli(root, "migrate", db=db).returncode == 0
    path = Path(db.removeprefix("sqlite:///"))
    before = path.read_bytes()
    data = report(run(root, "--models", "--json", db=db))
    assert any(f["id"] == "MC-DB-8" and f["severity"] == "skip" for f in data["findings"])
    assert path.read_bytes() == before
