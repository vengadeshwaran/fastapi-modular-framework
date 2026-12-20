"""Phase 3.6 E/F - project models/autogenerate on PostgreSQL types, ownership checks and validation under limited roles."""

from __future__ import annotations

import json
import textwrap

import pytest

from tests.integration.fixtures import run_cli
from tests.integration.probes import make_role, make_table, observe, project, revision_source

pytestmark = pytest.mark.postgres
FW_HEAD = "0007_create_notifications_table"

PG_MODEL = textwrap.dedent('''
    import datetime, enum, decimal
    from sqlalchemy import Boolean, DateTime, Enum, Integer, Numeric, String, ForeignKey
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
    from sqlalchemy.orm import Mapped, mapped_column
    from fastapi_modular_framework.database import Base


    class Status(enum.Enum):
        draft = "draft"
        live = "live"


    class Post(Base):
        __tablename__ = "posts"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        title: Mapped[str] = mapped_column(String(120), nullable=False)
        created_at: Mapped[datetime.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
        meta: Mapped[dict] = mapped_column(JSONB, nullable=True)
        price: Mapped[decimal.Decimal] = mapped_column(Numeric(10, 2), nullable=True)
        published: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
        status: Mapped[Status] = mapped_column(Enum(Status, name="post_status"), nullable=False)
        tags: Mapped[list] = mapped_column(ARRAY(String), nullable=True)
        author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
''')


def with_models(tmp_path, source=PG_MODEL):  # type: ignore[no-untyped-def]
    root = project(tmp_path, {})
    (root / "blogapp" / "models" / "post.py").write_text(source)
    (root / "blogapp" / "models" / "__init__.py").write_text("from blogapp.models.post import *  # noqa\n")
    return root


def test_ow1_autogenerate_with_postgresql_types_round_trips_without_phantom_drift(pg_db, tmp_path):
    root = with_models(tmp_path)
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "make:migration", "create_posts")
    observe("OW1 make:migration output", out)
    assert code == 0, out
    versions = list((root / "migrations" / "versions").glob("*.py"))
    assert len(versions) == 1
    text = versions[0].read_text()
    for needle in ("JSONB", "ARRAY", "post_status", "timezone=True", "Numeric", "ForeignKey"):
        assert needle in text, needle
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")[0] == 0
    cols = dict(pg_db.sql("SELECT column_name, data_type FROM information_schema.columns WHERE table_name='posts'"))
    assert cols["meta"] == "jsonb" and cols["tags"] == "ARRAY" and cols["created_at"] == "timestamp with time zone" and cols["status"] == "USER-DEFINED"
    code, out = run_cli(root, pg_db.direct_url, "migrate:check", "--models", "--json")
    data = json.loads(out[out.index("{"):])
    observe("OW1 migrate:check --models", json.dumps([(f["id"], f["severity"]) for f in data["findings"]]))
    assert code == 0 and not [f for f in data["findings"] if f["severity"] in ("error", "warning")], data["findings"]
    code, out = run_cli(root, pg_db.direct_url, "make:migration", "second")
    second = [p for p in (root / "migrations" / "versions").glob("*.py") if p not in versions]
    if second:
        body = second[0].read_text().split("def upgrade")[1].split("def downgrade")[0]
        assert "create_table" not in body and "add_column" not in body and "alter_column" not in body, body   # no phantom changes


def test_ow2_project_fk_to_framework_users_is_enforced_by_postgres(pg_db, tmp_path):
    body = ('op.create_table("posts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), '
            'sa.ForeignKey("users.id", ondelete="CASCADE")))')
    root = project(tmp_path, {"0001_a.py": revision_source("p1", None, body, 'op.drop_table("posts")', "posts")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    with pytest.raises(Exception) as excinfo:
        pg_db.sql("INSERT INTO posts (id, user_id) VALUES (1, 999)")
    assert "ForeignKeyViolation" in type(excinfo.value).__name__
    pg_db.sql("INSERT INTO users (id, name, email, password_hash) VALUES (1, 'a', 'a@example.com', 'x')")
    pg_db.sql("INSERT INTO posts (id, user_id) VALUES (1, 1)")
    pg_db.sql("DELETE FROM users WHERE id = 1")
    assert pg_db.sql("SELECT count(*) FROM posts") == [(0,)]                                             # ON DELETE CASCADE


def test_ow5_collision_with_a_framework_table_name_is_refused(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "users")})
    code, out = run_cli(root, pg_db.direct_url, "migrate", "--scope", "project")
    observe("OW5 collision", out)
    assert code != 0 and "Traceback" not in out and "alembic_version_blogapp" not in pg_db.tables()


def test_ow7_unknown_tables_are_reported_by_check_models(pg_db, tmp_path):
    root = with_models(tmp_path, PG_MODEL.replace("class Post", "class Post"))
    assert run_cli(root, pg_db.direct_url, "migrate", "--scope", "framework")[0] == 0
    pg_db.sql("CREATE TABLE stray_table (id integer)")
    code, out = run_cli(root, pg_db.direct_url, "migrate:check", "--models", "--json")
    data = json.loads(out[out.index("{"):])
    observe("OW7 findings", json.dumps([(f["id"], f["severity"]) for f in data["findings"]]))
    assert "Traceback" not in out and all(f["id"].startswith("MC-") for f in data["findings"])


def test_vc1_status_and_check_work_for_a_read_only_role_and_migrate_fails_cleanly(pg_db, pg_stack, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    url = make_role(pg_stack, pg_db, "reader", read_only=True)
    for command in (("migrate:status",), ("migrate:check",), ("migrate:history",)):
        code, out = run_cli(root, url, *command)
        assert code == 0 and "Traceback" not in out and pg_stack.password not in out, (command, out)
    root2 = project(tmp_path / "second", {"0001_a.py": make_table("p1", None, "t1"), "0002_b.py": make_table("p2", "p1", "t2")})
    code, out = run_cli(root2, url, "migrate", "--scope", "project")
    observe("VC1 read-only role migrate", out)
    assert code != 0 and "Traceback" not in out and "t2" not in pg_db.tables()


def test_vc3_health_json_does_not_leak_the_url(pg_db, tmp_path):
    root = project(tmp_path, {"0001_a.py": make_table("p1", None, "t1")})
    assert run_cli(root, pg_db.direct_url, "migrate")[0] == 0
    code, out = run_cli(root, pg_db.direct_url, "migrate:check", "--json")
    assert code == 0 and pg_db.direct_url not in out and "fmf_test_admin" not in out
