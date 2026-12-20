"""STEP 8 Phase 7: packaging and distribution (static checks; the clean-environment installs are in
``tools/verify_packaging.py``)."""

import ast
import importlib
import importlib.metadata
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

import pytest

import fastapi_modular_framework
from fastapi_modular_framework import _version
from fastapi_modular_framework.cli.generators.requirements import (
    DISTRIBUTIONS,
    FRAMEWORK_DISTRIBUTION,
    MODULE_EXTRAS,
    MODULE_RUNTIME,
    canonical,
    framework_extras,
    framework_requirement,
    runtime_requirements,
)
from fastapi_modular_framework.cli.generators.template_engine import TEMPLATES_DIR, TemplateEngine
from fastapi_modular_framework.cli.services.migrations import MigrationService, bundled_config
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "fastapi_modular_framework"
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
SUBPACKAGES = (
    "api cache cli controllers core database dependencies events framework main models notifications providers "
    "queue rate_limiting repositories schemas scripts services storage testing scheduler"
).split()


def name_of(requirement: str) -> str:
    return canonical(re.split(r"[\[<>=!~ ;]", requirement, maxsplit=1)[0])


def closure(extras: list[str]) -> set[str]:
    """Distribution names installed by ``pip install fastapi-modular-framework[extras]`` (core + extras)."""
    names = {name_of(r) for r in PYPROJECT["dependencies"]}
    pending, seen = list(extras), set()
    while pending:
        extra = pending.pop()
        if extra in seen:
            continue
        seen.add(extra)
        for requirement in PYPROJECT["optional-dependencies"][extra]:
            if name_of(requirement) == FRAMEWORK_DISTRIBUTION:
                pending += re.search(r"\[(.*)\]", requirement).group(1).split(",")  # type: ignore[union-attr]
            else:
                names.add(name_of(requirement))
    return names


# ------------------------------------------------------------------------------ naming and version
def test_distribution_and_import_names() -> None:
    assert PYPROJECT["name"] == FRAMEWORK_DISTRIBUTION == "fastapi-modular-framework"
    assert fastapi_modular_framework.__name__ == "fastapi_modular_framework"
    assert (ROOT / "src" / "fastapi_modular_framework" / "__init__.py").is_file()
    assert not (ROOT / "app").exists(), "the old top-level 'app' package must not come back"


def test_there_is_one_version_source() -> None:
    assert fastapi_modular_framework.__version__ == _version.__version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", _version.__version__)  # MAJOR.MINOR.PATCH
    assert "version" in PYPROJECT["dynamic"] and "version" not in PYPROJECT
    hatch = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["hatch"]["version"]
    assert hatch["path"] == "src/fastapi_modular_framework/_version.py"
    literal = re.compile(rf"""["']{re.escape(_version.__version__)}["']""")
    for path in PACKAGE.rglob("*.py"):
        if path.name == "_version.py" or "templates" in path.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if literal.search(line) and "APP_VERSION" not in line:  # APP_VERSION is the *application's* default
                pytest.fail(f"hard-coded framework version at {path.relative_to(ROOT)}:{number}")


def test_cli_reports_the_framework_version() -> None:
    from typer.testing import CliRunner

    from fastapi_modular_framework.cli.main import create_cli

    output = CliRunner().invoke(create_cli(), ["version"]).output
    assert f"Framework CLI {_version.__version__}" in output
    assert "(application version, not the framework version)" in output  # the second line is the application's own version


def test_changelog_records_the_current_version() -> None:
    text = (ROOT / "CHANGELOG.md").read_text()
    assert f"## [{_version.__version__}]" in text
    assert "## [1.0.0]" not in text  # an unpublished milestone must not look like a release


def test_generated_projects_pin_the_compatible_range() -> None:
    assert _version.__version__ == "0.1.0"  # first public release (owner decision, Phase 10.6)
    assert framework_requirement(_version.__version__, ["core"]) == "fastapi-modular-framework>=0.1.0,<0.2.0"
    assert framework_requirement("0.1.0", ["core", "database", "auth"]) == "fastapi-modular-framework[auth,database]>=0.1.0,<0.2.0"
    assert framework_requirement("0.7.3", ["core"]) == "fastapi-modular-framework>=0.7.3,<0.8.0"
    assert framework_requirement("1.4.2", ["core", "database", "auth"]) == "fastapi-modular-framework[auth,database]>=1.4.2,<2.0.0"


# -------------------------------------------------------------------------------------- namespace
def test_no_reference_to_the_old_app_namespace_is_left() -> None:
    """Imports and dotted strings use ``fastapi_modular_framework``; only user-owned template lines keep ``app.``."""
    pattern = re.compile(r"""(?:from|import)\s+app(?:\.|\s)|["']app\.(?:%s)\b""" % "|".join(SUBPACKAGES))
    offenders = []
    for path in [*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.tpl"), *(ROOT / "tests").glob("*.py")]:
        if path == Path(__file__):
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if pattern.search(line) and "{{" not in line and "make_app_project" not in line:
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    # lines of the make:* generators and their tests that refer to the user's own ``app/`` layout are allowed
    allowed = ("app/", "project / \"app", "app.models.", "app.repositories.", "app.events.", "app.api.routes.", "app.controllers.",
               "app.services.", "app.schemas.", "app.jobs.", "app.providers.", "app.middleware.", "app.notification_types.", "app.demo_tasks")
    unexpected = [o for o in offenders if not any(a in o for a in allowed)]
    assert not unexpected, "\n".join(unexpected[:10])


def test_the_framework_package_never_imports_a_top_level_app() -> None:
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for name in names:
                assert name != "app" and not name.startswith("app."), f"{path.relative_to(ROOT)}: {name}"


def test_no_checkout_path_integration_remains() -> None:
    for path in [*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.tpl")]:
        text = path.read_text()
        assert "FRAMEWORK_PATH" not in text and "ensure_framework" not in text, path.relative_to(ROOT)


def test_importing_the_package_loads_no_optional_modules() -> None:
    code = (
        "import sys, fastapi_modular_framework\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in {'sqlalchemy','alembic','psycopg','jwt','argon2','redis','boto3','cronsim','jinja2'}]\n"
        "assert not bad, bad\n"
        "assert [m for m in sys.modules if m.startswith('fastapi_modular_framework.')] == ['fastapi_modular_framework._version'], 'package import must be light'\n"
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr[-800:]


# ----------------------------------------------------------------------------------------- extras
def test_core_dependencies_are_minimal_and_match_the_generator() -> None:
    from fastapi_modular_framework.cli.generators.requirements import CORE_REQUIREMENTS

    assert list(PYPROJECT["dependencies"]) == list(CORE_REQUIREMENTS)
    assert not {"sqlalchemy", "alembic", "psycopg", "pyjwt", "argon2-cffi", "redis", "boto3", "cronsim", "jinja2", "firebase-admin",
                "pytest", "httpx"} & closure([])


def test_every_module_has_an_extra_that_installs_exactly_its_runtime_packages() -> None:
    registry = ModuleRegistry(MANIFEST)
    core = closure([])
    for module, extra in MODULE_EXTRAS.items():
        assert extra in PYPROJECT["optional-dependencies"], extra
        required = {name_of(d) for dep in registry.resolve([module], include_dependencies=True) for d in MODULE_RUNTIME.get(dep, ())}
        assert closure([extra]) - core == required, f"{module}: extra '{extra}' installs {closure([extra]) - core}, needs {required}"


def test_extras_follow_the_module_dependency_graph() -> None:
    assert {"sqlalchemy", "alembic", "psycopg"} <= closure(["auth"])  # auth -> database
    assert {"sqlalchemy", "alembic", "psycopg", "cronsim"} <= closure(["scheduler"])  # scheduler -> database, queue
    assert closure(["queue"]) == closure([]) and closure(["cache"]) == closure([]) and closure(["storage"]) == closure([])


def test_optional_integrations_stay_out_of_module_extras() -> None:
    for extra in MODULE_EXTRAS.values():
        assert not {"redis", "boto3", "firebase-admin", "jinja2"} & closure([extra]), extra
    assert "redis" in closure(["redis"]) and "boto3" in closure(["s3"]) and "firebase-admin" in closure(["fcm"])
    assert "jinja2" in closure(["templates"])


def test_dev_and_test_dependencies_are_not_runtime() -> None:
    runtime = closure(list(MODULE_EXTRAS.values()))
    assert not {"pytest", "httpx", "httpx2", "build", "twine", "hatchling"} & runtime
    assert {"pytest", "httpx2"} <= closure(["test"]) and {"build", "twine", "pytest"} <= closure(["dev"])


def test_extras_use_the_same_requirement_lines_as_the_generator() -> None:
    declared = {name_of(r): r for extra in PYPROJECT["optional-dependencies"].values() for r in extra if name_of(r) != FRAMEWORK_DISTRIBUTION}
    for distribution, line in DISTRIBUTIONS.items():
        if distribution in declared:
            assert declared[distribution].replace(" ", "") == line.replace(" ", ""), distribution


def test_generated_extras_cover_what_the_modules_need() -> None:
    from fastapi_modular_framework.cli.generators.module_selection import resolve_selection

    for module in MODULE_EXTRAS:
        modules = resolve_selection([module]).modules
        extras = list(framework_extras(modules))
        generated = {name_of(r) for r in runtime_requirements(modules)}
        assert generated <= closure(extras), (module, generated - closure(extras))


def test_installing_an_extra_never_enables_a_module() -> None:
    """Activation reads settings only; nothing in the framework asks which distributions are installed."""
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text()
        assert "importlib.metadata" not in text and "pkg_resources" not in text, path.relative_to(ROOT)


# ------------------------------------------------------------------------------------- resources
def test_templates_are_package_resources_independent_of_the_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert TEMPLATES_DIR.is_dir() and TEMPLATES_DIR.resolve().is_relative_to(PACKAGE.resolve())
    engine = TemplateEngine()
    assert "class" in engine.load("model.py.tpl")
    assert "FRAMEWORK_MODULES" in engine.load("project/env.example.tpl")
    assert len(list(TEMPLATES_DIR.rglob("*.tpl"))) >= 75


def test_bundled_migrations_resolve_without_alembic_ini_or_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "manage.py").write_text("")
    service = MigrationService.for_project(tmp_path)
    assert service.bundled and not (tmp_path / "alembic.ini").exists()
    revisions = [info.revision for info in service.history()]
    assert revisions == [
        "0001_create_users", "0002_rename_password_hash", "0003_hash_plaintext_passwords", "0004_rbac_refresh_tokens",
        "0005_create_queue_tables", "0006_create_scheduler_tables", "0007_create_notifications_table",
    ]
    assert service.heads() == ("0007_create_notifications_table",)
    assert len(set(revisions)) == 7  # no duplicate revision ids


def test_bundled_config_points_into_the_package() -> None:
    config = bundled_config()
    script = Path(config.get_main_option("script_location"))
    assert script == PACKAGE / "migrations" and (script / "env.py").is_file() and (script / "script.py.mako").is_file()
    for location in config.get_main_option("version_locations").split(os.pathsep):
        assert Path(location).resolve().is_relative_to(PACKAGE.resolve()) and Path(location).is_dir(), location


def test_bundled_migrations_are_never_modified_by_make_migration(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.utils.errors import MigrationError

    service = MigrationService(tmp_path, bundled_config())
    before = sorted(p.name for p in (PACKAGE / "migrations" / "versions").iterdir())
    with pytest.raises(MigrationError, match="never modified"):
        service.create_revision("add things", autogenerate=False)
    assert sorted(p.name for p in (PACKAGE / "migrations" / "versions").iterdir()) == before


def test_alembic_ini_of_the_checkout_uses_the_packaged_locations() -> None:
    ini = (ROOT / "alembic.ini").read_text()
    assert "src/fastapi_modular_framework/migrations" in ini and "src/fastapi_modular_framework/queue/migrations" in ini
    assert not (ROOT / "alembic").exists()  # one copy of the migrations only


def test_manifest_migration_directories_exist_in_the_package() -> None:
    for spec in MANIFEST:
        for directory in spec.migrations:
            assert (PACKAGE / directory).is_dir(), directory


# ----------------------------------------------------------------------------------- entry points
def test_console_script_and_manage_py_share_one_command_registry() -> None:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts == {"fastapi-modular": "fastapi_modular_framework.cli.main:main"}
    module, _, attr = scripts["fastapi-modular"].partition(":")
    from fastapi_modular_framework.cli.main import main

    assert getattr(importlib.import_module(module), attr) is main
    for manage in (ROOT / "manage.py", PACKAGE / "cli" / "templates" / "project" / "manage.py.tpl"):
        assert "from fastapi_modular_framework.cli.main import" in manage.read_text()
    assert len([p for p in PACKAGE.rglob("*.py") if "COMMAND_ORDER" in p.read_text()]) == 1  # one registry


# ------------------------------------------------------------------------------------------ wheel
@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> zipfile.ZipFile:
    build = pytest.importorskip("hatchling.build")
    out = tmp_path_factory.mktemp("wheel")
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        name = build.build_wheel(str(out))
    finally:
        os.chdir(cwd)
    return zipfile.ZipFile(out / name)


def test_wheel_contains_every_template_and_migration(wheel: zipfile.ZipFile) -> None:
    names = set(wheel.namelist())
    for path in (PACKAGE / "cli" / "templates").rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            assert f"fastapi_modular_framework/{path.relative_to(PACKAGE).as_posix()}" in names, path
    for path in [*PACKAGE.rglob("migrations/*.py"), *PACKAGE.rglob("migrations/versions/*.py"), PACKAGE / "migrations" / "script.py.mako"]:
        assert f"fastapi_modular_framework/{path.relative_to(PACKAGE).as_posix()}" in names, path


def test_wheel_has_no_foreign_content(wheel: zipfile.ZipFile) -> None:
    tops = {n.split("/")[0] for n in wheel.namelist()}
    assert tops == {"fastapi_modular_framework", f"fastapi_modular_framework-{_version.__version__}.dist-info"}, tops
    assert not any("__pycache__" in n or n.endswith(".pyc") or "/tests/" in n or n.endswith(".env") for n in wheel.namelist())


def test_wheel_metadata(wheel: zipfile.ZipFile) -> None:
    dist = f"fastapi_modular_framework-{_version.__version__}.dist-info"
    metadata = wheel.read(f"{dist}/METADATA").decode()
    assert "Name: fastapi-modular-framework" in metadata and f"Version: {_version.__version__}" in metadata
    assert "Requires-Python: >=3.12" in metadata
    for extra in ("database", "auth", "cache", "events", "queue", "scheduler", "notifications", "storage", "rate-limiting", "dev", "test"):
        assert f"Provides-Extra: {extra}" in metadata, extra
    # core requirements carry no extra marker; module packages only appear under their extra
    unconditional = [l for l in metadata.splitlines() if l.startswith("Requires-Dist:") and "extra ==" not in l]
    assert {name_of(l.split(":", 1)[1].strip()) for l in unconditional} == {name_of(r) for r in PYPROJECT["dependencies"]}
    assert wheel.read(f"{dist}/entry_points.txt").decode().strip() == "[console_scripts]\nfastapi-modular = fastapi_modular_framework.cli.main:main"


def test_installed_metadata_matches_when_available() -> None:
    try:
        installed = importlib.metadata.version("fastapi-modular-framework")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("the framework is not installed in this interpreter (run from a source checkout)")
    assert installed == _version.__version__


# ------------------------------------------------------------------------------ generated projects
def _generate(tmp_path: Path, modules: list[str]) -> Path:
    from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
    from fastapi_modular_framework.cli.generators.project import ProjectGenerator

    return ProjectGenerator(tmp_path, modules=resolve_selection(modules).modules).generate("Blog API").target


@pytest.mark.parametrize("modules", [["core"], ["auth"], ["scheduler"], ["queue"], ["rate_limiting", "cache"], ["notifications"]])
def test_generated_pyproject_and_requirements_state_the_same_framework_requirement(tmp_path: Path, modules: list[str]) -> None:
    target = _generate(tmp_path, modules)
    requirements = [l for l in (target / "requirements.txt").read_text().splitlines() if l.startswith("fastapi-modular-framework")]
    project = tomllib.loads((target / "pyproject.toml").read_text())["project"]
    assert requirements == project["dependencies"] and len(requirements) == 1
    assert requirements[0].endswith(">=0.1.0,<0.2.0")
    assert project["name"] == "blog-api" and project["requires-python"] == ">=3.12"


def test_generated_requirement_extras_follow_the_selected_modules(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert "fastapi-modular-framework>=" in (_generate(tmp_path / "a", ["core"]) / "requirements.txt").read_text()
    text = (_generate(tmp_path / "b", ["auth", "rate_limiting"]) / "requirements.txt").read_text()
    assert "fastapi-modular-framework[auth,database,rate-limiting]>=" in text


def test_a_generated_project_contains_no_framework_code_or_checkout_hooks(tmp_path: Path) -> None:
    target = _generate(tmp_path, ["scheduler"])
    files = [p for p in target.rglob("*") if p.is_file()]
    assert not any(p.name == "framework.py" for p in files)
    for path in files:
        text = path.read_text()
        assert "FRAMEWORK_PATH" not in text and "ensure_framework" not in text and "sys.path" not in text, path.name
        assert "\nfrom app." not in text and "\nimport app" not in text, path.name  # no old namespace
    assert not (target / "fastapi_modular_framework").exists() and not (target / "alembic").exists()


def test_the_generated_project_imports_run_from_a_directory_outside_the_repository(tmp_path: Path) -> None:
    target = _generate(tmp_path, ["core"])
    (target / ".env").write_text((target / ".env.example").read_text())
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "FRAMEWORK_PATH", "FRAMEWORK_MODULES"}}
    code = "import blog_api.main as m, fastapi_modular_framework as f; print(m.app.title, f.__version__)"
    result = subprocess.run([sys.executable, "-c", code], cwd=target, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr[-1500:]
    assert result.stdout.strip().endswith(_version.__version__)


# ----------------------------------------------------------------------------------- documentation
@pytest.mark.parametrize(
    ("document", "needles"),
    [
        ("docs/installation.md", ("pip install fastapi-modular-framework", "fastapi-modular --help", "Upgrading", "FRAMEWORK_PATH")),
        ("docs/packaging.md", ("Hatchling", "python -m build", "twine check", "fastapi-framework")),
        ("docs/development-installation.md", ("pip install -e", "verify_packaging.py")),
        ("docs/module-extras.md", ("database", "rate-limiting", "never activate a module", "redis", "s3", "fcm")),
        ("docs/versioning.md", ("MAJOR.MINOR.PATCH", "_version.py", "CHANGELOG.md")),
        ("docs/migration-packaging.md", ("0003", "bundled_config", "d1fff457", "6074a902", "make:migration")),
        ("docs/project-generation.md", ("create:project", "manage.py", "no `FRAMEWORK_PATH`")),
        ("docs/architecture/package-distribution-audit.md", ("Package boundaries", "Migration risks", "Backward compatibility")),
    ],
)
def test_documentation_exists_and_covers_the_topic(document: str, needles: tuple[str, ...]) -> None:
    text = (ROOT / document).read_text()
    for needle in needles:
        assert needle in text, f"{document}: {needle}"


# ----------------------------------------------------------------- core-only installation (simulated)
_BLOCK_OPTIONAL = """
import importlib.abc, sys
blocked = {"sqlalchemy", "alembic", "psycopg", "jwt", "argon2", "redis", "boto3", "cronsim", "jinja2", "firebase_admin", "email_validator"}
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, Block())
"""


def _core_only(code: str, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_MODULES", "FRAMEWORK_SETTINGS_FACTORY", "FRAMEWORK_PROVIDER_FACTORY"}}
    return subprocess.run([sys.executable, "-I", "-c", _BLOCK_OPTIONAL + code], env={**clean, **env}, capture_output=True, text=True, check=False)


def test_core_only_installation_lists_the_commands_it_can_run() -> None:
    """Legacy mode on a core-only installation skips the commands whose optional packages are missing."""
    result = _core_only(
        "from fastapi_modular_framework.cli.registry import get_command_specs\n"
        "names = {s.display_name for s in get_command_specs()}\n"
        "assert {'list', 'version', 'create:project'} <= names, names\n"
        "assert not {'migrate', 'make:migration', 'db:check'} & names, names\n"
    )
    assert result.returncode == 0, result.stderr[-1500:]


def test_an_explicitly_configured_module_with_missing_packages_is_an_error() -> None:
    result = _core_only(
        "from fastapi_modular_framework.cli.registry import get_command_specs\n"
        "from fastapi_modular_framework.core.config import Settings\n"
        "from fastapi_modular_framework.framework.modules import ModuleLoadError\n"
        "try:\n"
        "    get_command_specs(Settings(_env_file=None, FRAMEWORK_MODULES=['core', 'database']))\n"
        "except ModuleLoadError as exc:\n"
        "    print('ERR', exc)\n"
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert "ERR" in result.stdout and "database" in result.stdout


def test_core_only_cli_and_application_run_without_any_optional_package(tmp_path: Path) -> None:
    target = _generate(tmp_path, ["core"])
    (target / ".env").write_text((target / ".env.example").read_text())
    result = subprocess.run([sys.executable, "-I", "-c", _BLOCK_OPTIONAL + "import os, sys\nsys.path.insert(0, os.getcwd())\n"
                             "import blog_api.main as m\nprint(sorted(m.app.state.active_modules.active))\n"
                             "assert not [n for n in sys.modules if n.split('.')[0] in blocked]\n"
                             "assert not [n for n in sys.modules if n.startswith(('fastapi_modular_framework.queue', "
                             "'fastapi_modular_framework.scheduler', 'fastapi_modular_framework.notifications'))]\n"],
                            cwd=target, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr[-1500:]
    assert "['core']" in result.stdout
