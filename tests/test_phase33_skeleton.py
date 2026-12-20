"""STEP 9 Phase 3.3 - shared project migration skeleton, create:project integration, first-make initialisation (SQLite only)."""

import hashlib
import os
from pathlib import Path
import threading
import tomllib

import pytest

from fastapi_modular_framework.cli.generators.project import ProjectGenerator
from fastapi_modular_framework.cli.services import migration_scopes as scopes
from fastapi_modular_framework.cli.services import project_migration_skeleton as sk
from fastapi_modular_framework.cli.utils.errors import MigrationError, TemplateError

from tests.phase33_helpers import MIGRATIONS_FILES, generate_project, golden, strip_skeleton, tree_digests
from tests.phase32_helpers import SHIM_HEADER, write_project

VERSION_DEPENDENT = {"pyproject.toml", "requirements.txt", "README.md"}  # embed the framework version / compatible range
PYPROJECT = '[project]\nname = "x"\n\n[tool.fastapi-modular]\npackage = "blog"\n'


def bare(root: Path, text: str | bytes = PYPROJECT) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manage.py").write_text("")
    data = text.encode() if isinstance(text, str) else text
    (root / "pyproject.toml").write_bytes(data)
    return root


# ---- CP: create:project ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("modules", [("database",), ("database", "auth")])
def test_cp1_cp2_database_projects_get_the_skeleton(tmp_path: Path, modules: tuple[str, ...]) -> None:
    root, package = generate_project(tmp_path, modules=modules)
    for rel in MIGRATIONS_FILES:
        assert (root / rel).is_file(), rel
    table = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["fastapi-modular"]["migrations"]
    assert table == {"enabled": True, "directory": "migrations", "version_table": f"alembic_version_{package}", "models_module": f"{package}.models"}


def test_cp3_a_module_implying_database_gets_it(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path, modules=("database", "queue"))
    assert (root / "migrations" / ".fastapi-modular-migrations").is_file()


@pytest.mark.parametrize("modules", [None, ("cache",)])
def test_cp4_core_only_projects_get_no_migration_files(tmp_path: Path, modules: tuple[str, ...] | None) -> None:
    root, _ = generate_project(tmp_path, modules=modules)
    assert not (root / "migrations").exists()
    text = (root / "pyproject.toml").read_text()
    assert "migrations" not in text and text.endswith('[tool.fastapi-modular]\npackage = "blog"\n')


def test_cp5_the_generated_project_is_immediately_valid(tmp_path: Path) -> None:
    root, package = generate_project(tmp_path)
    scope = scopes.load_project_scope(root)
    assert scope is not None and scope.package == package
    assert (root / "migrations" / ".fastapi-modular-migrations").read_text() == f'{{"schema": 1, "package": "{package}"}}'
    assert (root / "migrations" / "env.py").read_text().splitlines()[0] == SHIM_HEADER
    packaged = Path(scopes.__file__).parents[2] / "migrations" / "script.py.mako"
    assert (root / "migrations" / "script.py.mako").read_bytes() == packaged.read_bytes()


def test_cp6_long_package_names_use_the_hash_suffix(tmp_path: Path) -> None:
    long_name = "Pkg" + "x" * 60
    root, package = generate_project(tmp_path, name=long_name)
    table = scopes.load_project_scope(root).version_table
    assert len(table) <= 63 and table.endswith("_" + hashlib.sha256(package.encode()).hexdigest()[:8])


def test_cp7_no_alembic_ini_and_no_framework_sources(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path)
    assert not (root / "alembic.ini").exists()
    assert not list(root.rglob("0001_*.py")) and not list(root.rglob("fastapi_modular_framework"))


def test_cp8_generator_output_is_unchanged_apart_from_the_migration_paths(tmp_path: Path) -> None:
    core_root, _ = generate_project(tmp_path / "c", modules=None)
    # The golden digests were recorded with the framework at 1.0.0: only the files that embed the framework version / range may differ now.
    core_now, core_before = tree_digests(core_root), golden("core")
    assert {p for p in core_before if core_now.get(p) != core_before[p]} <= VERSION_DEPENDENT and set(core_now) == set(core_before)
    for key, modules in (("database", ("database",)), ("database_auth", ("database", "auth"))):
        root, _ = generate_project(tmp_path / key, modules=modules)
        now, before = tree_digests(root), golden(key)
        changed = {p for p in before if now.get(p) != before[p]}
        assert changed <= {"pyproject.toml", "README.md", "blog/models/__init__.py"} | VERSION_DEPENDENT, changed
        assert set(now) - set(before) == MIGRATIONS_FILES


def test_cp9_a_failing_skeleton_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(package: str):
        raise TemplateError("skeleton template broken")

    monkeypatch.setattr(sk, "skeleton_files", boom)
    with pytest.raises(TemplateError):
        ProjectGenerator(tmp_path, modules=("database",)).generate("Blog")
    assert list(tmp_path.iterdir()) == []


def test_cp10_cp12_text_describes_project_migrations(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path)
    text = (root / "README.md").read_text() + (root / "blog" / "models" / "__init__.py").read_text()
    assert "make:migration" in text and "not supported" not in text.lower() and "cannot see these models" not in text
    assert "# fastapi-modular: managed model imports" in (root / "blog" / "models" / "__init__.py").read_text()


# ---- SI: one shared definition ------------------------------------------------------------------------------------


def test_si1_both_paths_produce_byte_identical_skeletons(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path / "gen")
    expected = tree_digests(root)
    strip_skeleton(root)
    plan = sk.decide(root)
    result = sk.apply(root, plan)
    assert set(result.created) >= MIGRATIONS_FILES
    assert tree_digests(root) == expected


def test_si2_pyproject_tables_agree_modulo_newline_style() -> None:
    lf, crlf = sk.pyproject_table("blog", "\n"), sk.pyproject_table("blog", "\r\n")
    assert crlf == lf.replace("\n", "\r\n") and "\r\n" not in lf
    assert tomllib.loads(PYPROJECT + lf) == tomllib.loads(PYPROJECT + crlf)


def test_si3_validate_accepts_good_and_rejects_mutated_skeletons(tmp_path: Path) -> None:
    files = {**sk.skeleton_files("blog"), "pyproject.toml": PYPROJECT + sk.pyproject_table("blog")}
    sk.validate(files)
    for drop in (".fastapi-modular-migrations", "env.py", "versions/.gitkeep"):
        broken = {k: v for k, v in files.items() if k != f"migrations/{drop}"}
        with pytest.raises(MigrationError):
            sk.validate(broken)
    with pytest.raises(MigrationError):
        sk.validate({**files, "migrations/env.py": "import os\n"})
    with pytest.raises(MigrationError):
        sk.validate({**files, "migrations/.fastapi-modular-migrations": '{"schema": 1, "package": "other"}'})


def test_si4_the_version_table_is_generated_once_and_stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.migrations import names

    calls = []
    real = names.generate_version_table_name
    monkeypatch.setattr(names, "generate_version_table_name", lambda p: calls.append(p) or real(p))
    root = bare(tmp_path / "p")
    sk.apply(root, sk.decide(root))
    assert calls == ["blog"]
    calls.clear()
    assert scopes.load_project_scope(root).version_table == "alembic_version_blog"
    assert calls == []


def test_si5_the_module_is_standard_library_only_at_import() -> None:
    import subprocess
    import sys

    code = (
        "import sys; import fastapi_modular_framework.cli.services.project_migration_skeleton as m;"
        "bad=[n for n in ('sqlalchemy','alembic','psycopg') if n in sys.modules]; print(bad)"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert proc.stdout.strip() == "[]", proc


def test_si5b_files_are_pure() -> None:
    files = sk.skeleton_files("blog")
    assert set(files) == MIGRATIONS_FILES and files == sk.skeleton_files("blog")


def test_si6_there_is_one_definition_of_the_skeleton_strings() -> None:
    src = Path(sk.__file__).parents[2]
    owners = []
    for path in src.rglob("*.py"):
        text = path.read_text()
        if "managed project migrations environment" in text:
            owners.append(path.name)
    assert sorted(owners) == ["names.py"], owners  # the single stdlib-only definition (re-exported elsewhere)


def test_si7_decision_table_rows(tmp_path: Path) -> None:
    # row 1: own alembic.ini, no project configuration
    legacy = bare(tmp_path / "legacy", '[project]\nname = "x"\n')
    (legacy / "alembic.ini").write_text("[alembic]\n")
    assert sk.decide(legacy).action == sk.LEGACY
    # row 2: configured and valid
    assert sk.decide(write_project(tmp_path / "ok")).action == sk.USE_EXISTING
    # row 3: disabled
    with pytest.raises(sk.SkeletonError, match="enabled"):
        sk.decide(write_project(tmp_path / "off", enabled=False))
    # row 4: initialise
    assert sk.decide(bare(tmp_path / "new")).action == sk.INITIALIZE
    # row 5/6: foreign directory / marker only
    foreign = bare(tmp_path / "foreign")
    (foreign / "migrations").mkdir()
    with pytest.raises(sk.SkeletonError, match="not managed"):
        sk.decide(foreign)
    with pytest.raises(sk.SkeletonError, match="not managed"):
        sk.decide(write_project(tmp_path / "markeronly", configuration=False))
    # row 7: pyproject problems
    with pytest.raises(sk.SkeletonError, match="pyproject"):
        sk.decide(tmp_path)  # no pyproject.toml
    with pytest.raises(sk.SkeletonError, match="package"):
        sk.decide(bare(tmp_path / "nopkg", '[project]\nname = "x"\n'))
    with pytest.raises(sk.SkeletonError, match="pyproject"):
        sk.decide(bare(tmp_path / "bad", "this is [not toml"))


def test_si8_invalid_package_names_are_refused(tmp_path: Path) -> None:
    for bad in ("Blog", "_x", "1x", "a-b", "class"):
        with pytest.raises(sk.SkeletonError, match="package"):
            sk.decide(bare(tmp_path / bad.replace("-", "_") , f'[tool.fastapi-modular]\npackage = "{bad}"\n'))


# ---- I / P: initialisation of an existing project and pyproject preservation --------------------------------------

VARIANTS = {
    "comments": '# top\n[project]\nname   =  "x"   \n\n\n[tool.fastapi-modular]\n  package = "blog"  # c\n[tool.other]\nk = 1\n',
    "no_newline": '[tool.fastapi-modular]\npackage = "blog"',
    "crlf": '[project]\r\nname = "x"\r\n[tool.fastapi-modular]\r\npackage = "blog"\r\n',
    "unicode": '[project]\ndescription = "héllo ✓"\n[tool.fastapi-modular]\npackage = "blog"\n',
}


@pytest.mark.parametrize("variant", sorted(VARIANTS))
def test_p1_p4_pyproject_bytes_are_preserved(tmp_path: Path, variant: str) -> None:
    original = VARIANTS[variant].encode()
    root = bare(tmp_path / "p", original)
    sk.apply(root, sk.decide(root))
    new = (root / "pyproject.toml").read_bytes()
    newline = b"\r\n" if b"\r\n" in original else b"\n"
    prefix = original if original.endswith(b"\n") else original + newline
    assert new.startswith(prefix) and new[len(prefix):] == sk.pyproject_table("blog", newline.decode()).encode()
    tomllib.loads(new.decode())
    assert scopes.load_project_scope(root).version_table == "alembic_version_blog"


def test_p5_p7_refusals_write_nothing(tmp_path: Path) -> None:
    cases = {
        "missing": None,
        "unparsable": "[[[",
        "nopackage": '[project]\nname = "x"\n',
        "disabled": PYPROJECT + "[tool.fastapi-modular.migrations]\nenabled = false\n",
    }
    for name, text in cases.items():
        root = tmp_path / name
        root.mkdir()
        if text is not None:
            (root / "pyproject.toml").write_text(text)
        before = tree_digests(root)
        with pytest.raises(MigrationError):
            sk.apply(root, sk.decide(root))
        assert tree_digests(root) == before and not (root / "migrations").exists(), name


def test_p7_conflicting_configuration_is_surfaced_not_overwritten(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", version_table="Bad-Name")
    before = tree_digests(root)
    with pytest.raises(scopes.ScopeConfigurationError):
        sk.decide(root)
    assert tree_digests(root) == before


def test_p8_a_write_failure_restores_everything(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = bare(tmp_path / "p")
    before = tree_digests(root)

    def fail(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(sk.os, "replace", fail)
    with pytest.raises(MigrationError, match="nothing was changed"):
        sk.apply(root, sk.decide(root))
    assert tree_digests(root) == before and not (root / "migrations").exists()
    assert not [p for p in root.iterdir() if p.name.startswith(".")]


def test_p10_only_new_paths_and_the_table_change(tmp_path: Path) -> None:
    root, _ = generate_project(tmp_path)
    strip_skeleton(root)
    (root / "NOTES.txt").write_text("mine")
    before = tree_digests(root)
    sk.apply(root, sk.decide(root))
    after = tree_digests(root)
    assert {p for p in before if after.get(p) != before[p]} == {"pyproject.toml"}
    assert set(after) - set(before) == MIGRATIONS_FILES


def test_i2_rerun_changes_nothing(tmp_path: Path) -> None:
    root = bare(tmp_path / "p")
    sk.apply(root, sk.decide(root))
    snapshot = tree_digests(root)
    assert sk.decide(root).action == sk.USE_EXISTING
    assert tree_digests(root) == snapshot


def test_i4_i5_no_alembic_ini_and_relative_messages(tmp_path: Path) -> None:
    root = bare(tmp_path / "p")
    result = sk.apply(root, sk.decide(root))
    assert not (root / "alembic.ini").exists()
    assert all(not os.path.isabs(p) and str(tmp_path) not in p for p in result.created)


def test_i7_two_concurrent_first_runs_have_one_winner(tmp_path: Path) -> None:
    root = bare(tmp_path / "p")
    plans = [sk.decide(root), sk.decide(root)]
    barrier, results = threading.Barrier(2), []

    def run(plan):
        barrier.wait()
        try:
            sk.apply(root, plan)
            results.append("ok")
        except MigrationError:
            results.append("refused")

    threads = [threading.Thread(target=run, args=(p,)) for p in plans]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok", "refused"]
    assert scopes.load_project_scope(root) is not None
    assert not [p for p in root.iterdir() if p.name.startswith(".") and p.name != ".fastapi-modular-migrations"]


def test_i8_rollback_after_a_later_failure(tmp_path: Path) -> None:
    root = bare(tmp_path / "p")
    before = tree_digests(root)
    result = sk.apply(root, sk.decide(root))
    result.rollback()
    assert tree_digests(root) == before and not (root / "migrations").exists()


# ---- F: foreign directory protection -----------------------------------------------------------------------------


def test_f1_f3_existing_migrations_paths_are_never_touched(tmp_path: Path) -> None:
    kinds = {}
    own = bare(tmp_path / "own")
    (own / "migrations").mkdir()
    (own / "migrations" / "env.py").write_text("print('mine')\n")
    kinds["own"] = own
    empty = bare(tmp_path / "empty")
    (empty / "migrations").mkdir()
    kinds["empty"] = empty
    afile = bare(tmp_path / "afile")
    (afile / "migrations").write_text("x")
    kinds["file"] = afile
    link = bare(tmp_path / "link")
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", link / "migrations")
    kinds["symlink"] = link
    for name, root in kinds.items():
        before = tree_digests(root)
        with pytest.raises(sk.SkeletonError):
            sk.apply(root, sk.decide(root))
        assert tree_digests(root) == before, name


def test_f6_a_foreign_env_py_is_never_executed(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", env_source=f"open('{tmp_path / 'EXECUTED'}', 'w').write('x')\n")
    with pytest.raises(scopes.ScopeConfigurationError):
        sk.decide(root)
    assert not (tmp_path / "EXECUTED").exists()


def test_f8_own_alembic_ini_keeps_the_legacy_path(tmp_path: Path) -> None:
    root = bare(tmp_path / "p")
    (root / "alembic.ini").write_text("[alembic]\n")
    (root / "migrations").mkdir()  # their own directory: must not matter on the legacy path
    assert sk.decide(root).action == sk.LEGACY


def test_f10_create_project_never_merges_into_an_existing_tree(tmp_path: Path) -> None:
    (tmp_path / "blog").mkdir()
    (tmp_path / "blog" / "keep.txt").write_text("keep")
    from fastapi_modular_framework.cli.utils.errors import FileExistsCLIError

    with pytest.raises(FileExistsCLIError):
        ProjectGenerator(tmp_path, modules=("database",)).generate("Blog")
    assert (tmp_path / "blog" / "keep.txt").read_text() == "keep" and not (tmp_path / "blog" / "migrations").exists()
