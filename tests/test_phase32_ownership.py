"""STEP 9 Phase 3.2 - metadata ownership, FK-safe contract and autogenerate protection (fresh interpreters, SQLite)."""

import json
from pathlib import Path
import re

import pytest

from fastapi_modular_framework.database import ownership

from tests.phase32_helpers import run_python

PINNED = {"users", "roles", "user_roles", "refresh_tokens", "queued_jobs", "failed_jobs", "scheduler_locks", "scheduler_runs", "notifications"}
MIGRATIONS = Path(__file__).resolve().parent.parent / "src" / "fastapi_modular_framework"


def test_pinned_table_set() -> None:
    assert ownership.PINNED_FRAMEWORK_TABLES == frozenset(PINNED)
    assert ownership.FRAMEWORK_VERSION_TABLE == "alembic_version"


def test_reserved_registry_maps_tables_to_creating_revisions() -> None:
    assert ownership.RESERVED_FRAMEWORK_TABLES == {
        "users": "0001_create_users",
        "roles": "0004_rbac_refresh_tokens",
        "user_roles": "0004_rbac_refresh_tokens",
        "refresh_tokens": "0004_rbac_refresh_tokens",
        "queued_jobs": "0005_create_queue_tables",
        "failed_jobs": "0005_create_queue_tables",
        "scheduler_locks": "0006_create_scheduler_tables",
        "scheduler_runs": "0006_create_scheduler_tables",
        "notifications": "0007_create_notifications_table",
    }


def test_reserved_registry_matches_the_create_table_calls_of_the_chain() -> None:
    found: dict[str, str] = {}
    for path in sorted(MIGRATIONS.glob("**/migrations/**/*.py")):
        if not re.match(r"000\d_", path.name):
            continue
        text = path.read_text()
        revision = re.search(r'^revision: str = "([a-z0-9_]+)"', text, re.M).group(1)
        for table in re.findall(r'create_table\(\s*"([a-z_]+)"', text):
            found.setdefault(table, revision)
    assert found == dict(ownership.RESERVED_FRAMEWORK_TABLES)


def test_fk_contract_lists_all_nine_tables_and_supports_only_users_and_roles() -> None:
    assert set(t for t, _ in ownership.FK_TARGET_CONTRACT) == PINNED
    supported = {key for key, entry in ownership.FK_TARGET_CONTRACT.items() if entry.supported}
    assert supported == {("users", "id"), ("roles", "id")} == set(ownership.SUPPORTED_FK_TARGETS)
    for key, entry in ownership.FK_TARGET_CONTRACT.items():
        assert entry.reason, key
    unsupported = {key for key, entry in ownership.FK_TARGET_CONTRACT.items() if not entry.supported}
    assert {("user_roles", "id"), ("refresh_tokens", "id"), ("queued_jobs", "id"), ("failed_jobs", "id"), ("scheduler_locks", "key"), ("scheduler_runs", "id"), ("notifications", "id")} == unsupported


CLASSIFY = """
import json, sys
order = sys.argv[1].split(",")
import importlib
mods = {"models": "fastapi_modular_framework.models", "queue": "fastapi_modular_framework.queue.models",
        "scheduler": "fastapi_modular_framework.scheduler.models", "notifications": "fastapi_modular_framework.notifications.models"}
for key in order:
    if key != "none":
        importlib.import_module(mods[key])
from fastapi_modular_framework.database import ownership
from fastapi_modular_framework.database.base import Base
report = ownership.classify(Base.metadata)
print(json.dumps({"framework": sorted(report.framework), "project": sorted(report.project), "unclassified": sorted(report.unclassified)}))
"""


@pytest.mark.parametrize("order", ["none", "models", "notifications,queue", "scheduler,notifications,queue,models", "models,queue,scheduler,notifications"])
def test_classification_is_independent_of_import_order(tmp_path: Path, order: str) -> None:
    proc = run_python(CLASSIFY, order, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert set(data["framework"]) == PINNED and data["project"] == [] and data["unclassified"] == []


PROJECT_MODELS = """
import json, sys
from sqlalchemy import ForeignKey, Integer, String, Table, Column
from sqlalchemy.orm import Mapped, mapped_column
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database import ownership

class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))

Table("orphan_table", Base.metadata, Column("id", Integer, primary_key=True))
report = ownership.classify(Base.metadata)
print(json.dumps({"framework": sorted(report.framework), "project": sorted(report.project), "unclassified": sorted(report.unclassified)}))
"""


def test_project_tables_are_classified_by_mapper_module_not_import_order(tmp_path: Path) -> None:
    proc = run_python(PROJECT_MODELS, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["project"] == ["posts"] and set(data["framework"]) == PINNED
    assert data["unclassified"] == ["orphan_table"]  # mapper-less: excluded and reported, never guessed


COLLISION = """
from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database import ownership
try:
    class MyUser(Base):
        __tablename__ = "users"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ownership.import_framework_models()
except ownership.OwnershipError as exc:
    print("OWNERSHIP:", exc)
except Exception as exc:
    print("OTHER:", type(exc).__name__)
"""


def test_a_project_model_reusing_a_framework_table_name_gives_an_actionable_error(tmp_path: Path) -> None:
    proc = run_python(COLLISION, cwd=tmp_path)
    out = proc.stdout
    assert "OWNERSHIP:" in out, (out, proc.stderr)
    assert "users" in out and "reserved" in out.lower() and "0001_create_users" in out
    assert "Traceback" not in out


FK_CHECK = """
import json
from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database import ownership
ownership.import_framework_models()

class A(Base):
    __tablename__ = "a"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    u: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    r: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"))
class B(Base):
    __tablename__ = "b"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    n: Mapped[str] = mapped_column(String(36), ForeignKey("notifications.id"))
class C(Base):
    __tablename__ = "c"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    u: Mapped[int] = mapped_column(ForeignKey("users.email"))
problems = ownership.validate_foreign_keys(Base.metadata)
print(json.dumps(sorted(problems)))
"""


def test_fk_validation_flags_only_unsupported_targets(tmp_path: Path) -> None:
    proc = run_python(FK_CHECK, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    problems = json.loads(proc.stdout.strip().splitlines()[-1])
    text = " ".join(problems)
    assert "notifications.id" in text and "users.email" in text
    assert "users.id" not in text.replace("users.email", "") and "roles.id" not in text
    assert "ondelete" not in text  # explicit ondelete is present on A


NO_ONDELETE = FK_CHECK.replace('ForeignKey("users.id", ondelete="CASCADE")', 'ForeignKey("users.id")')


def test_fk_to_users_without_explicit_ondelete_is_reported(tmp_path: Path) -> None:
    proc = run_python(NO_ONDELETE, cwd=tmp_path)
    problems = json.loads(proc.stdout.strip().splitlines()[-1])
    assert any("ondelete" in p and "users.id" in p for p in problems), problems


# ---- autogenerate protection --------------------------------------------------------------------------------------

AUTOGEN = """
import json, sys
import sqlalchemy as sa
from alembic.autogenerate import produce_migrations, render_python_code
from alembic.migration import MigrationContext
from sqlalchemy import ForeignKey, Integer, String, Index
from sqlalchemy.orm import Mapped, mapped_column
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database import ownership
ownership.import_framework_models()

mode = sys.argv[1]
engine = sa.create_engine("sqlite://")
with engine.begin() as c:
    # database already has the framework tables (as after `migrate`), both version tables, and an unknown foreign table
    Base.metadata.create_all(c)
    c.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR(32))"))
    c.execute(sa.text("CREATE TABLE alembic_version_blogapp (version_num VARCHAR(32))"))
    c.execute(sa.text("CREATE TABLE somebody_elses_table (id INTEGER PRIMARY KEY)"))
    c.execute(sa.text("CREATE TABLE old_project_table (id INTEGER PRIMARY KEY)"))

if mode != "empty":
    class Post(Base):
        __tablename__ = "posts"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        author_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
        title: Mapped[str] = mapped_column(String(50))
        __table_args__ = (Index("ix_posts_title", "title"),)

flt = ownership.OwnershipFilter(version_tables=("alembic_version", "alembic_version_blogapp"))
with engine.connect() as c:
    ctx = MigrationContext.configure(c, opts={"include_object": flt, "process_revision_directives": ownership.strip_drop_table_ops,
                                              "target_metadata": Base.metadata, "compare_type": True})
    script = produce_migrations(ctx, Base.metadata)
    code = render_python_code(script.upgrade_ops)
    down = render_python_code(script.downgrade_ops)
print(json.dumps({"up": code, "down": down}))
"""


def _autogen(tmp_path: Path, mode: str) -> dict:
    proc = run_python(AUTOGEN, mode, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_autogenerate_creates_only_project_tables(tmp_path: Path) -> None:
    out = _autogen(tmp_path, "posts")
    up = out["up"]
    assert 'op.create_table("posts"' in up.replace("'", '"') and "ForeignKeyConstraint" in up and "users.id" in up
    for name in PINNED | {"alembic_version", "alembic_version_blogapp", "somebody_elses_table", "old_project_table"}:
        assert f'"{name}"' not in up.replace("'", '"').replace('"users.id"', "").replace("users.id", ""), name
    assert "drop_table" not in up and "drop_index" not in up and "drop_column" not in up and "drop_constraint" not in up


def test_autogenerate_never_drops_tables_even_when_the_database_has_extras(tmp_path: Path) -> None:
    out = _autogen(tmp_path, "empty")  # no project models at all, DB has unknown tables
    assert "drop_table" not in out["up"]
    assert "somebody_elses_table" not in out["up"] + out["down"]
    for name in PINNED:
        assert f'"{name}"' not in (out["up"] + out["down"]).replace("'", '"')


def test_downgrade_may_only_drop_tables_created_by_the_same_revision(tmp_path: Path) -> None:
    down = _autogen(tmp_path, "posts")["down"].replace("'", '"')
    assert down.count("drop_table") == 1 and 'op.drop_table("posts")' in down
    assert "somebody_elses_table" not in down and "users" not in down.replace("users.id", "")


def test_filter_unit_behaviour() -> None:
    flt = ownership.OwnershipFilter(version_tables=("alembic_version", "alembic_version_blogapp"), project_tables={"posts"})
    table = lambda name: type("T", (), {"name": name, "info": {}})()
    assert flt(table("posts"), "posts", "table", True, None) is True
    for name in ("users", "alembic_version", "alembic_version_blogapp", "unknown", "notifications"):
        assert flt(table(name), name, "table", True, None) is False
    # reflected-only object (compare_to set, not in metadata) is never selected, so it can never be dropped
    assert flt(table("posts"), "posts", "table", True, table("posts")) is True
    assert flt(table("old"), "old", "table", True, table("old")) is False
    # children follow their parent table
    parent_ok, parent_bad = table("posts"), table("users")
    for kind in ("index", "unique_constraint", "foreign_key_constraint", "column"):
        assert flt(type("O", (), {"table": parent_ok, "name": "x"})(), "x", kind, False, None) is True
        assert flt(type("O", (), {"table": parent_bad, "name": "x"})(), "x", kind, False, None) is False


def test_drop_table_hook_strips_upgrade_drops_and_foreign_downgrade_drops() -> None:
    from alembic.operations import ops
    import sqlalchemy as sa

    created = ops.CreateTableOp("posts", [sa.Column("id", sa.Integer())])
    upgrade = ops.UpgradeOps(ops=[created, ops.DropTableOp("gone")])
    downgrade = ops.DowngradeOps(ops=[ops.DropTableOp("posts"), ops.CreateTableOp("gone", [sa.Column("id", sa.Integer())]), ops.DropTableOp("stray")])
    script = ops.MigrationScript("r1", upgrade, downgrade)
    ownership.strip_drop_table_ops(None, None, [script])
    assert [type(o) for o in script.upgrade_ops.ops] == [ops.CreateTableOp]
    assert [(type(o), o.table_name) for o in script.downgrade_ops.ops] == [(ops.DropTableOp, "posts")]
