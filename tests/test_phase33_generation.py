"""STEP 9 Phase 3.3 - project make:migration, model discovery, autogenerate safety, naming (fresh SQLite databases, subprocess CLI)."""

import re
import sqlite3
from pathlib import Path

import pytest

from tests.phase33_helpers import (
    POST_MODEL,
    cli,
    downgrade_body,
    generate_project,
    out,
    revision_files,
    sqlite_rows,
    sqlite_tables,
    sqlite_url,
    strip_skeleton,
    tree_digests,
    upgrade_body,
)


def norm(text: str) -> str:
    return text.replace("'", '"')


@pytest.fixture
def project(tmp_path: Path):
    """A database project on a fresh SQLite database whose framework scope is already at the packaged head."""
    root, package = generate_project(tmp_path / "proj")
    db = sqlite_url(tmp_path)
    done = cli(root, "migrate", "--scope", "framework", db=db)
    assert done.returncode == 0, out(done)
    return root, package, db


def add_model(root: Path, package: str, text: str = POST_MODEL, name: str = "post") -> Path:
    path = root / package / "models" / f"{name}.py"
    path.write_text(text)
    return path


# ---- model discovery and make:model -------------------------------------------------------------------------------


def test_m1_models_are_discovered_without_a_manual_import(project) -> None:
    root, package, db = project
    add_model(root, package)
    assert "post" not in (root / package / "models" / "__init__.py").read_text()
    done = cli(root, "make:migration", "create_posts", db=db)
    assert done.returncode == 0, out(done)
    (rev,) = revision_files(root)
    up = norm(upgrade_body(rev))
    assert 'op.create_table("posts"' in up and "ForeignKeyConstraint" in up and "drop_table" not in up
    assert norm(downgrade_body(rev)).count("drop_table") == 1 and 'op.drop_table("posts")' in norm(downgrade_body(rev))


def test_m2_make_model_appends_its_import_only_with_the_marker(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.generators import ModelGenerator

    root, package = generate_project(tmp_path)
    init = root / package / "models" / "__init__.py"
    ModelGenerator(root).generate("Post")
    ModelGenerator(root).generate("Post", force=True)
    line = f"from {package}.models.post import Post  # noqa: F401"
    assert init.read_text().count(line) == 1


def test_m3_a_user_edited_models_init_is_never_modified(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.generators import ModelGenerator

    root, package = generate_project(tmp_path)
    init = root / package / "models" / "__init__.py"
    init.write_text('"""mine"""\n')
    result = ModelGenerator(root).generate("Post")
    assert init.read_text() == '"""mine"""\n' and any("Import it" in n or "import" in n.lower() for n in result.notes)


def test_m3b_a_missing_models_init_is_not_created(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.generators import ModelGenerator

    root, package = generate_project(tmp_path, modules=None)
    assert not (root / package / "models" / "__init__.py").exists()
    ModelGenerator(root).generate("Post")
    assert not (root / package / "models" / "__init__.py").exists()


def test_m4_nested_model_packages_are_discovered(project) -> None:
    root, package, db = project
    nested = root / package / "models" / "blog"
    nested.mkdir()
    (nested / "__init__.py").write_text("")
    (nested / "post.py").write_text(POST_MODEL)
    done = cli(root, "make:migration", "create_posts", db=db)
    assert done.returncode == 0, out(done)
    assert 'create_table("posts"' in norm(upgrade_body(revision_files(root)[0]))


def test_m6_a_broken_model_module_is_reported_by_name_without_traceback(project) -> None:
    root, package, db = project
    add_model(root, package, "import does_not_exist_anywhere\n", name="broken")
    done = cli(root, "make:migration", "create_x", db=db)
    assert done.returncode != 0 and "broken" in out(done) and "Traceback" not in out(done)
    assert revision_files(root) == []


def test_m9_m10_duplicate_registration_is_actionable(project) -> None:
    root, package, db = project
    add_model(root, package, name="a")
    add_model(root, package, name="b")  # same table name, second class
    done = cli(root, "make:migration", "create_posts", db=db)
    assert done.returncode != 0 and "posts" in out(done) and "Traceback" not in out(done)
    assert revision_files(root) == []


def test_m11_a_project_model_named_like_a_framework_table_is_rejected(project) -> None:
    root, package, db = project
    add_model(root, package, POST_MODEL.replace('"posts"', '"users"').replace("ForeignKey(\"users.id\", ondelete=\"CASCADE\")", "Integer"), name="clash")
    done = cli(root, "make:migration", "create_users", db=db)
    assert done.returncode != 0 and "users" in out(done) and "reserved" in out(done).lower()
    assert revision_files(root) == []


def test_m12_framework_model_packages_stay_lazy() -> None:
    import subprocess
    import sys

    code = (
        "import sys; from fastapi_modular_framework.cli.main import create_cli; create_cli();"
        "names=['fastapi_modular_framework.models','fastapi_modular_framework.queue.models',"
        "'fastapi_modular_framework.scheduler.models','fastapi_modular_framework.notifications.models'];"
        "print([n for n in names if n in sys.modules])"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.stdout.strip() == "[]", proc.stderr


def test_m13_make_crud_has_no_migration_side_effects(project) -> None:
    root, package, db = project
    before = {k: v for k, v in tree_digests(root / "migrations").items()}
    done = cli(root, "make:crud", "Order", db=db)
    assert done.returncode == 0, out(done)
    assert tree_digests(root / "migrations") == before


# ---- first make:migration of an existing project ------------------------------------------------------------------


def test_i1_first_make_migration_initialises_an_existing_project(tmp_path: Path) -> None:
    root, package = generate_project(tmp_path / "p")
    strip_skeleton(root)
    done = cli(root, "make:migration", "create_posts", "--empty")
    assert done.returncode == 0, out(done)
    assert (root / "migrations" / ".fastapi-modular-migrations").is_file() and len(revision_files(root)) == 1
    assert "migrations/env.py" in out(done) and str(tmp_path) not in out(done)
    again = cli(root, "make:migration", "second_one", "--empty")
    assert again.returncode == 0 and (root / "pyproject.toml").read_text().count("[tool.fastapi-modular.migrations]") == 1


def test_g2_empty_works_offline_and_in_an_uninitialised_project(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path / "p")
    strip_skeleton(root)
    done = cli(root, "make:migration", "first", "--empty", db="sqlite:////nonexistent_dir_phase33/none.db")
    assert done.returncode == 0, out(done)
    body = revision_files(root)[0].read_text()
    assert "def upgrade() -> None:" in body and "pass" in upgrade_body(revision_files(root)[0])


def test_f1_a_foreign_migrations_directory_blocks_make_migration(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path / "p")
    strip_skeleton(root)
    (root / "migrations").mkdir()
    (root / "migrations" / "env.py").write_text("print('mine')\n")
    before = tree_digests(root)
    done = cli(root, "make:migration", "x", "--empty")
    assert done.returncode != 0 and "not managed" in out(done) and tree_digests(root) == before


def test_f5_configured_but_missing_is_an_error_not_a_reinitialisation(tmp_path: Path) -> None:
    import shutil

    root, _ = generate_project(tmp_path / "p")
    shutil.rmtree(root / "migrations")
    done = cli(root, "make:migration", "x", "--empty")
    assert done.returncode != 0 and not (root / "migrations").exists()
    for command in (("migrate:status",), ("migrate:history",), ("migrate",)):
        failing = cli(root, *command, db=sqlite_url(tmp_path))
        assert failing.returncode != 0 and "migrations" in out(failing), command


def test_l9_failed_autogenerate_leaves_no_revision_and_no_skeleton(tmp_path: Path) -> None:
    root, package = generate_project(tmp_path / "p")
    strip_skeleton(root)
    before = tree_digests(root)
    done = cli(root, "make:migration", "create_posts", db="sqlite:////nonexistent_dir_phase33/none.db")
    assert done.returncode != 0
    assert tree_digests(root) == before and not (root / "migrations").exists()


def test_i8_a_failure_after_initialisation_restores_the_original_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    root, _ = generate_project(tmp_path / "p")
    strip_skeleton(root)
    before = tree_digests(root)

    def boom(self, *a, **k):
        raise migrations.MigrationError("forced failure")

    monkeypatch.setattr(migrations.MigrationService, "create_revision", boom)
    with pytest.raises(migrations.MigrationError, match="forced failure"):
        migrations.create_project_migration(root, "x", empty=True)
    assert tree_digests(root) == before


# ---- naming, duplicates, guards -------------------------------------------------------------------------------------


def test_g3_g4_g8_g9_naming_and_duplicates(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path / "p")
    first = cli(root, "make:migration", "create_posts", "--empty")
    assert first.returncode == 0, out(first)
    (one,) = revision_files(root)
    assert re.fullmatch(r"\d{4}_\d{2}_\d{2}_[0-9a-f]{12}_create_posts\.py", one.name), one.name
    for message in ("create_posts", "Create Posts", "CREATE-posts"):
        dup = cli(root, "make:migration", message, "--empty")
        assert dup.returncode != 0 and "already" in out(dup).lower(), message
    assert len(revision_files(root)) == 1
    second = cli(root, "make:migration", "add_comments", "--empty")
    assert second.returncode == 0
    files = revision_files(root)
    rev_one = re.search(r'''revision: str = ['"]([0-9a-f]+)['"]''', one.read_text()).group(1)
    other = next(f for f in files if f != one)
    assert f'down_revision: Union[str, Sequence[str], None] = "{rev_one}"' in norm(other.read_text())


@pytest.mark.parametrize("message", ["", "x" * 101, "../x", "a;b", "a b$"])
def test_g5_invalid_messages(tmp_path: Path, message: str) -> None:
    root, _ = generate_project(tmp_path / "p")
    done = cli(root, "make:migration", message, "--empty")
    assert done.returncode != 0 and revision_files(root) == []


def test_g6_revision_id_collisions_are_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    root, _ = generate_project(tmp_path / "p")
    migrations.create_project_migration(root, "first", empty=True)
    (existing,) = revision_files(root)
    taken = re.search(r'''revision: str = ['"]([0-9a-f]+)['"]''', existing.read_text()).group(1)
    ids = iter([taken, taken, "abcabcabcabc"])
    monkeypatch.setattr(migrations, "new_revision_id", lambda: next(ids))
    script, _created = migrations.create_project_migration(root, "second", empty=True)
    assert script.revision == "abcabcabcabc"
    monkeypatch.setattr(migrations, "new_revision_id", lambda: taken)
    with pytest.raises(migrations.MigrationError, match="revision id"):
        migrations.create_project_migration(root, "third", empty=True)
    assert len(revision_files(root)) == 2


def test_o10_o11_o12_guards(tmp_path: Path) -> None:
    root, package = generate_project(tmp_path / "p")
    db = sqlite_url(tmp_path)
    stale = cli(root, "make:migration", "x", db=db)
    assert stale.returncode != 0 and "migrate --scope framework" in out(stale)
    assert cli(root, "migrate", "--scope", "framework", db=db).returncode == 0
    zero = cli(root, "make:migration", "x", db=db)
    assert zero.returncode != 0 and "no project tables" in out(zero).lower()
    assert cli(root, "make:migration", "x", "--empty", db=db).returncode == 0  # --empty bypasses the zero-table guard
    add_model(root, package)
    pending = cli(root, "make:migration", "create_posts", db=db)
    assert pending.returncode != 0 and "pending" in out(pending).lower()


# ---- ownership / autogenerate end to end -----------------------------------------------------------------------------


def test_o1_fk_to_users_stamps_the_framework_requirement(project) -> None:
    root, package, db = project
    add_model(root, package)
    assert cli(root, "make:migration", "create_posts", db=db).returncode == 0
    text = revision_files(root)[0].read_text()
    assert 'framework_requires: str = "0001_create_users"' in norm(text)
    assert "ForeignKeyConstraint(['author_id'], ['users.id']" in text.replace('"', "'")


def test_o2_fk_to_roles_requires_0004(project) -> None:
    root, package, db = project
    add_model(root, package, POST_MODEL.replace("users.id", "roles.id"))
    assert cli(root, "make:migration", "create_posts", db=db).returncode == 0
    assert 'framework_requires: str = "0004_rbac_refresh_tokens"' in norm(revision_files(root)[0].read_text())


def test_o3_o4_foreign_key_contract_is_enforced_before_writing(project) -> None:
    root, package, db = project
    add_model(root, package, POST_MODEL.replace("users.id", "notifications.id"))
    bad = cli(root, "make:migration", "x", db=db)
    assert bad.returncode != 0 and "notifications.id" in out(bad) and revision_files(root) == []
    add_model(root, package, POST_MODEL.replace('ForeignKey("users.id", ondelete="CASCADE")', 'ForeignKey("users.id")'))
    nodel = cli(root, "make:migration", "x", db=db)
    assert nodel.returncode != 0 and "ondelete" in out(nodel) and revision_files(root) == []


def test_o5_framework_unknown_and_version_tables_are_invisible(project) -> None:
    root, package, db = project
    with sqlite3.connect(db.removeprefix("sqlite:///")) as conn:
        conn.execute("CREATE TABLE somebody_elses_table (id INTEGER PRIMARY KEY)")
    add_model(root, package)
    assert cli(root, "make:migration", "create_posts", db=db).returncode == 0
    text = norm(revision_files(root)[0].read_text())
    for name in ("somebody_elses_table", "alembic_version", "users", "roles", "notifications", "queued_jobs"):
        assert f'"{name}"' not in text.replace('"users.id"', ""), name
    assert "drop_table" not in norm(upgrade_body(revision_files(root)[0]))


def test_o6_o8_removed_models_never_produce_a_drop_table(project) -> None:
    root, package, db = project
    add_model(root, package)
    notes = add_model(root, package, POST_MODEL.replace('"posts"', '"notes"').replace("class Post", "class Note"), name="note")
    assert cli(root, "make:migration", "create_both", db=db).returncode == 0
    assert cli(root, "migrate", db=db).returncode == 0 and {"posts", "notes"} <= sqlite_tables(db)
    notes.unlink()
    again = cli(root, "make:migration", "after_removal", db=db)
    assert again.returncode == 0, out(again)
    newest = revision_files(root)[-1]
    assert "after_removal" in newest.name and "drop_table" not in norm(upgrade_body(newest))
    assert "notes" in sqlite_tables(db)


def test_o7_column_changes_only_for_owned_tables(project) -> None:
    root, package, db = project
    add_model(root, package)
    assert cli(root, "make:migration", "create_posts", db=db).returncode == 0
    assert cli(root, "migrate", db=db).returncode == 0
    add_model(root, package, POST_MODEL + '    body: Mapped[str] = mapped_column(String(200), default="")\n')
    assert cli(root, "make:migration", "add_body", db=db).returncode == 0
    newest = revision_files(root)[-1]
    up = norm(upgrade_body(newest))
    assert "add_column" in up and '"posts"' in up and '"users"' not in up and "drop_table" not in up


# ---- adoption guard (OD-C), redaction ------------------------------------------------------------------------------------


def test_g10_g11_existing_project_tables_without_history_are_refused(project) -> None:
    root, package, db = project
    add_model(root, package)
    with sqlite3.connect(db.removeprefix("sqlite:///")) as conn:
        conn.execute("CREATE TABLE posts (id INTEGER PRIMARY KEY)")
    refused = cli(root, "make:migration", "create_posts", db=db)
    assert refused.returncode != 0 and "scratch" in out(refused).lower() and revision_files(root) == []
    assert "stamp" not in (root / "migrations" / "README.md").read_text().lower()
    assert cli(root, "make:migration", "baseline", "--empty", db=db).returncode == 0


def test_e2_secrets_never_appear_in_output(tmp_path: Path) -> None:
    root, package = generate_project(tmp_path / "p")
    url = "postgresql+psycopg://appuser:SENTINELpw9@127.0.0.1:1/appdb"  # port 1: nothing listens; never the developer's server
    add_model(root, package)
    done = cli(root, "make:migration", "create_posts", db=url)
    assert done.returncode != 0
    assert "SENTINELpw9" not in out(done) and "appuser" not in out(done) and str(tmp_path) not in out(done)
    empty = cli(root, "make:migration", "just_a_note", "--empty", db=url)
    assert empty.returncode == 0 and "SENTINELpw9" not in out(empty)


# ---- G7: atomic no-clobber creation -----------------------------------------------------------------------------------


def versions_listing(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (root / "migrations" / "versions").iterdir()}


def test_g7_a_target_appearing_just_before_publication_is_never_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    root, _ = generate_project(tmp_path / "p")
    real = migrations._publish_exclusive
    seen: list[Path] = []

    def racing(temporary: Path, destination: Path) -> None:
        destination.write_bytes(b"# someone else's file\n")  # appears after rendering, immediately before the final creation
        seen.append(destination)
        real(temporary, destination)

    monkeypatch.setattr(migrations, "_publish_exclusive", racing)
    before = versions_listing(root)
    with pytest.raises(migrations.MigrationError, match="already exists"):
        migrations.create_project_migration(root, "first", empty=True)
    (target,) = seen
    assert target.read_bytes() == b"# someone else's file\n"
    after = versions_listing(root)
    assert set(after) - set(before) == {target.name} and after[target.name] == b"# someone else's file\n"
    assert not [n for n in after if n.endswith(".tmp")]


def test_g7_the_race_in_autogenerate_mode_is_equally_safe(tmp_path: Path) -> None:
    import subprocess
    import sys

    root, package = generate_project(tmp_path / "p")
    db = sqlite_url(tmp_path)
    assert cli(root, "migrate", "--scope", "framework", db=db).returncode == 0
    add_model(root, package)
    code = (
        "from pathlib import Path\n"
        "from fastapi_modular_framework.cli.services import migrations\n"
        "real = migrations._publish_exclusive\n"
        "def racing(t, d):\n    Path(d).write_bytes(b'# mine\\n'); real(t, d)\n"
        "migrations._publish_exclusive = racing\n"
        "try:\n    migrations.create_project_migration(Path('.'), 'create_posts', empty=False)\n"
        "except migrations.MigrationError as exc:\n    print('REFUSED', 'already exists' in str(exc))\n"
    )
    import os

    env = {**os.environ, "DATABASE_URL": db}
    done = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True)
    assert "REFUSED True" in done.stdout, done.stdout + done.stderr
    names = [p.name for p in (root / "migrations" / "versions").iterdir()]
    assert len([n for n in names if n.endswith(".py")]) == 1 and not [n for n in names if n.endswith(".tmp")]
    assert next((root / "migrations" / "versions").glob("*.py")).read_bytes() == b"# mine\n"


def no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(PermissionError("no links")))


def atomic_rename_double(seen: list[tuple[bool, bytes | None]]):  # type: ignore[no-untyped-def]
    """A deterministic stand-in for the platform no-replace rename: records what the destination looked like around it."""
    import os

    def rename(temporary: Path, destination: Path) -> bool:
        if destination.exists():
            raise FileExistsError(17, "File exists", str(destination))
        os.replace(temporary, destination)  # one step: the destination never exists half-written
        seen.append((True, destination.read_bytes()))
        return True

    return rename


def visible_versions(root: Path) -> tuple[list[str], list[str]]:
    """(suffixes of the entries of ``migrations/versions`` apart from ``.gitkeep`` and the bytecode cache, names inside the cache).

    Alembic *imports* a revision it has just written; with bytecode writing enabled (the Python default, so on CI) the
    interpreter then creates ``__pycache__/<revision>.cpython-3XX.pyc`` next to it. That cache directory is not a leftover
    of the atomic writer, so it is reported separately (and must hold nothing but ``.pyc`` files).
    """
    versions = root / "migrations" / "versions"
    entries = [p for p in versions.iterdir() if p.name not in {".gitkeep", "__pycache__"}]
    cache = versions / "__pycache__"
    return sorted(p.suffix for p in entries), sorted(p.name for p in cache.iterdir()) if cache.is_dir() else []


@pytest.mark.parametrize("write_bytecode", [False, True])
def test_g7_normal_generation_leaves_no_temporary_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_bytecode: bool) -> None:
    import sys

    from fastapi_modular_framework.cli.services import migrations

    monkeypatch.setattr(sys, "dont_write_bytecode", not write_bytecode)  # the result must not depend on PYTHONDONTWRITEBYTECODE
    root, _ = generate_project(tmp_path / "p")
    migrations.create_project_migration(root, "first", empty=True)
    suffixes, cached = visible_versions(root)
    assert suffixes == [".py"]  # exactly the revision file: no temporary, partial or extensionless file
    assert all(name.endswith(".pyc") for name in cached)  # only interpreter bytecode may exist next to it
    if not write_bytecode:
        assert cached == []


def test_g7_fallback_publishes_the_complete_file_atomically_when_links_are_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    no_hard_links(monkeypatch)
    seen: list[tuple[bool, bytes | None]] = []
    monkeypatch.setattr(migrations, "_rename_noreplace", atomic_rename_double(seen))
    root, _ = generate_project(tmp_path / "p")
    script, _created = migrations.create_project_migration(root, "second", empty=True)
    published = Path(script.path)
    assert seen == [(True, published.read_bytes())] and b"revision" in published.read_bytes()
    assert not [p for p in (root / "migrations" / "versions").iterdir() if p.name.endswith(".tmp")]
    # the fallback does not write into the destination: nothing opened it for writing before the single rename
    temporary = tmp_path / "t.tmp"
    temporary.write_bytes(b"complete")
    target = tmp_path / "complete.py"
    migrations._publish_exclusive(temporary, target)
    assert target.read_bytes() == b"complete"


def test_g7_fallback_refuses_to_replace_an_existing_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    no_hard_links(monkeypatch)
    monkeypatch.setattr(migrations, "_rename_noreplace", atomic_rename_double([]))
    existing = tmp_path / "x.py"
    existing.write_bytes(b"keep")
    temporary = tmp_path / "t.tmp"
    temporary.write_bytes(b"new")
    with pytest.raises(FileExistsError):
        migrations._publish_exclusive(temporary, existing)
    assert existing.read_bytes() == b"keep" and temporary.read_bytes() == b"new"


def test_g7_fallback_collision_during_generation_is_reported_and_cleaned_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    no_hard_links(monkeypatch)
    double = atomic_rename_double([])

    def racing(temporary: Path, destination: Path) -> bool:
        destination.write_bytes(b"# someone else's file\n")
        return double(temporary, destination)

    monkeypatch.setattr(migrations, "_rename_noreplace", racing)
    root, _ = generate_project(tmp_path / "p")
    before = versions_listing(root)
    with pytest.raises(migrations.MigrationError, match="already exists"):
        migrations.create_project_migration(root, "first", empty=True)
    after = versions_listing(root)
    assert not [n for n in after if n.endswith(".tmp")]
    assert [v for k, v in after.items() if k not in before] == [b"# someone else's file\n"]


def test_g7_without_any_atomic_no_replace_strategy_nothing_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    no_hard_links(monkeypatch)
    monkeypatch.setattr(migrations, "_rename_noreplace", lambda temporary, destination: False)
    root, _ = generate_project(tmp_path / "p")
    before = versions_listing(root)
    with pytest.raises(migrations.MigrationError, match="atomic"):
        migrations.create_project_migration(root, "first", empty=True)
    assert versions_listing(root) == before  # no revision file, no leftover temporary file


def test_g7_a_failure_inside_the_fallback_removes_the_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    no_hard_links(monkeypatch)

    def explode(temporary: Path, destination: Path) -> bool:
        raise OSError(5, "disk error password=hunter2")

    monkeypatch.setattr(migrations, "_rename_noreplace", explode)
    root, _ = generate_project(tmp_path / "p")
    before = versions_listing(root)
    with pytest.raises(migrations.MigrationError) as caught:
        migrations.create_project_migration(root, "first", empty=True)
    assert "hunter2" not in str(caught.value) and versions_listing(root) == before


def test_g7_the_real_platform_rename_never_replaces_and_publishes_the_whole_file(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services import migrations

    temporary = tmp_path / "t.tmp"
    temporary.write_bytes(b"complete revision")
    target = tmp_path / "rev.py"
    if not migrations._rename_noreplace(temporary, target):
        pytest.skip("no atomic no-replace rename on this platform/filesystem (the publisher then refuses; covered above)")
    assert target.read_bytes() == b"complete revision" and not temporary.exists()
    other = tmp_path / "u.tmp"
    other.write_bytes(b"new")
    with pytest.raises(FileExistsError):
        migrations._rename_noreplace(other, target)
    assert target.read_bytes() == b"complete revision" and other.read_bytes() == b"new"


def test_g7_a_failing_template_leaves_no_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.services import migrations

    root, _ = generate_project(tmp_path / "p")
    before = versions_listing(root)

    def explode(temporary: Path, destination: Path) -> None:
        raise OSError("disk full password=hunter2")

    monkeypatch.setattr(migrations, "_publish_exclusive", explode)
    with pytest.raises(migrations.MigrationError) as caught:
        migrations.create_project_migration(root, "first", empty=True)
    assert "hunter2" not in str(caught.value) and versions_listing(root) == before


@pytest.mark.parametrize("write_bytecode", [False, True])
def test_g7_a_failed_generation_leaves_no_revision_or_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_bytecode: bool) -> None:
    import sys

    from fastapi_modular_framework.cli.services import migrations

    monkeypatch.setattr(sys, "dont_write_bytecode", not write_bytecode)
    root, _ = generate_project(tmp_path / "p")

    def explode(temporary: Path, destination: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(migrations, "_publish_exclusive", explode)
    with pytest.raises(migrations.MigrationError):
        migrations.create_project_migration(root, "first", empty=True)
    assert visible_versions(root) == ([], [])  # no revision, no partial file, no extensionless leftover, no bytecode
