"""STEP 8 Phase 5: generated FRAMEWORK_MODULES, dynamic requirements.txt, safety and isolation."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import textwrap

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
from fastapi_modular_framework.cli.generators.project import ProjectGenerator, normalise_modules
from fastapi_modular_framework.cli.generators.requirements import (
    CORE_REQUIREMENTS,
    DEVELOPMENT_REQUIREMENTS,
    DISTRIBUTIONS,
    MODULE_RUNTIME,
    canonical,
    implied_settings,
    manifest_distributions,
    optional_integrations,
    render_requirements,
    runtime_requirements,
)
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.utils.errors import ProjectGenerationError
from fastapi_modular_framework.framework.modules.drivers import PACKAGE_RULES
from fastapi_modular_framework.framework.modules.manifest import MANIFEST

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()
#: top-level import name of each distribution (the audit's mapping; import names are NOT distribution names)
IMPORT_NAMES = {
    "sqlalchemy": "sqlalchemy", "alembic": "alembic", "psycopg": "psycopg", "argon2-cffi": "argon2", "pyjwt": "jwt",
    "email-validator": "email_validator", "cronsim": "cronsim", "redis": "redis", "boto3": "boto3",
    "jinja2": "jinja2", "firebase-admin": "firebase_admin"
}


def generate(tmp_path: Path, modules: list[str] | None, name: str = "BlogAPI") -> Path:
    resolved = None if modules is None else resolve_selection(modules).modules
    return ProjectGenerator(tmp_path, modules=resolved).generate(name).target


def framework_closure(requirement: str) -> list[str]:
    """What ``pip install <requirement>`` installs from the framework's own metadata (``pyproject.toml``):
    the core dependencies followed by the requirements of every requested extra (self references expanded)."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    match = re.fullmatch(r"fastapi-modular-framework(?:\[([^\]]*)\])?[<>=!~].*", requirement)
    assert match, requirement
    pending = [e.strip() for e in (match.group(1) or "").split(",") if e.strip()]
    lines = list(project["dependencies"])
    seen: set[str] = set()
    while pending:
        extra = pending.pop(0)
        if extra in seen:
            continue
        seen.add(extra)
        for line in project["optional-dependencies"][extra]:
            self_ref = re.fullmatch(r"fastapi-modular-framework\[([^\]]*)\]", line)
            if self_ref:
                pending += [e.strip() for e in self_ref.group(1).split(",")]
            elif line not in lines:
                lines.append(line)
    return lines


def split_requirements(text: str) -> tuple[list[str], list[str]]:
    """(runtime lines, development lines) of a generated requirements.txt (comments dropped). The framework
    requirement is expanded through the framework's published extras, so what is compared is what gets installed."""
    runtime, _, development = text.partition("# Development and tests")
    lines = lambda block: [l for l in block.splitlines() if l.strip() and not l.startswith("#")]  # noqa: E731
    expanded: list[str] = []
    for line in lines(runtime):
        expanded += framework_closure(line) if line.startswith("fastapi-modular-framework") else [line]
    return expanded, lines(development)


def names_of(lines: list[str]) -> set[str]:
    return {canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in lines}


def requirements_of(tmp_path: Path, modules: list[str] | None) -> list[str]:
    return split_requirements((generate(tmp_path, modules) / "requirements.txt").read_text())[0]


# ------------------------------------------------------------------ D. generated configuration
@pytest.mark.parametrize(
    ("modules", "expected"),
    [(["core"], '["core"]'), (["database"], '["core","database"]'),
     (["auth"], '["core","database","auth"]'), (["scheduler"], '["core","database","queue","scheduler"]')],
)
def test_framework_modules_in_env_example(tmp_path: Path, modules: list[str], expected: str) -> None:
    env = (generate(tmp_path, modules) / ".env.example").read_text()
    assert f"\nFRAMEWORK_MODULES={expected}\n" in env


def test_the_original_default_is_unchanged(tmp_path: Path) -> None:
    target = generate(tmp_path, None)
    assert "FRAMEWORK_MODULES=[]" in (target / ".env.example").read_text()
    assert "= []" in (target / "config" / "settings.py").read_text()


def test_settings_default_matches_the_environment_example(tmp_path: Path) -> None:
    target = generate(tmp_path, ["auth", "cache"])
    settings = (target / "config" / "settings.py").read_text()
    assert 'NoDecode] = ["core", "database", "auth", "cache"]' in settings
    assert "# The modules selected at project creation (modules: core, database, auth, cache)" in settings


def test_serialisation_is_deterministic_and_input_order_free(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = generate(tmp_path / "a", ["cache", "auth", "database"])
    second = generate(tmp_path / "b", ["database", "auth", "cache", "auth"])
    for file in ("requirements.txt", ".env.example", "config/settings.py", "README.md"):
        assert (first / file).read_text() == (second / file).read_text(), file


def test_the_generator_requires_a_dependency_complete_list(tmp_path: Path) -> None:
    with pytest.raises(Exception, match="missing required dependencies: database"):
        ProjectGenerator(tmp_path, modules=["core", "auth"])
    with pytest.raises(Exception, match="Unknown module"):
        ProjectGenerator(tmp_path, modules=["nope"])
    assert normalise_modules(["auth", "core", "database"]) == ("core", "database", "auth")
    assert normalise_modules(None) is None


def test_generated_settings_load_with_pydantic(tmp_path: Path) -> None:
    target = generate(tmp_path, ["auth", "cache"])
    (target / ".env").write_text((target / ".env.example").read_text())
    code = textwrap.dedent(
        """
        import json, sys
        sys.path.insert(0, ".")
        from config.settings import get_project_settings
        s = get_project_settings()
        print(json.dumps([s.FRAMEWORK_MODULES, s.APP_NAME]))
        """
    )
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_PATH", "FRAMEWORK_MODULES", "ENVIRONMENT"}}
    env["FRAMEWORK_PATH"] = str(ROOT)
    result = subprocess.run([sys.executable, "-c", code], cwd=target, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    assert json.loads(result.stdout.strip().splitlines()[-1]) == [["core", "database", "auth", "cache"], "Blog API"]


def test_env_example_has_no_secrets_and_commented_hints(tmp_path: Path) -> None:
    env = (generate(tmp_path, ["auth"]) / ".env.example").read_text()
    assert "# --- database ---" in env and "# --- auth ---" in env
    for line in env.splitlines():
        if re.match(r"(DATABASE_PASSWORD|JWT_SECRET_KEY)", line):
            pytest.fail(f"secret setting is not commented out: {line}")
    assert "postgresql://" not in env


def test_queue_without_database_uses_redis(tmp_path: Path) -> None:
    assert implied_settings(["core", "queue"]) == {"QUEUE_DRIVER": "redis"}
    assert implied_settings(["core", "database", "queue"]) == {}
    target = generate(tmp_path, ["queue"])
    assert "\nQUEUE_DRIVER=redis\n" in (target / ".env.example").read_text()
    assert 'QUEUE_DRIVER: str = "redis"' in (target / "config" / "settings.py").read_text()
    assert "redis" in names_of(split_requirements((target / "requirements.txt").read_text())[0])


# ---------------------------------------------------------------------- E. requirements
def test_core_only_requirements_are_exactly_the_core_set(tmp_path: Path) -> None:
    runtime, development = split_requirements((generate(tmp_path, ["core"]) / "requirements.txt").read_text())
    assert runtime == list(CORE_REQUIREMENTS)
    assert development == list(DEVELOPMENT_REQUIREMENTS)
    assert names_of(runtime) == {"fastapi", "uvicorn", "pydantic", "pydantic-settings", "typer", "rich", "python-dotenv"}


def test_database_requirements(tmp_path: Path) -> None:
    runtime = requirements_of(tmp_path, ["database"])
    assert names_of(runtime) - names_of(list(CORE_REQUIREMENTS)) == {"sqlalchemy", "alembic", "psycopg"}
    assert "psycopg[binary]>=3.1.0,<4.0.0" in runtime and "SQLAlchemy>=2.0.30,<2.1.0" in runtime


def test_auth_requirements_include_the_database_ones(tmp_path: Path) -> None:
    runtime = requirements_of(tmp_path, ["auth"])
    extra = names_of(runtime) - names_of(list(CORE_REQUIREMENTS))
    assert extra == {"sqlalchemy", "alembic", "psycopg", "argon2-cffi", "pyjwt", "email-validator"}
    assert "PyJWT>=2.15.0,<3.0.0" in runtime and "argon2-cffi>=23.1.0,<26.0.0" in runtime


def test_scheduler_requirements(tmp_path: Path) -> None:
    extra = names_of(requirements_of(tmp_path, ["scheduler"])) - names_of(list(CORE_REQUIREMENTS))
    assert extra == {"sqlalchemy", "alembic", "psycopg", "cronsim"}  # queue/scheduler use the database, not Redis


def test_other_modules_need_nothing_extra_by_default(tmp_path: Path) -> None:
    core = names_of(list(CORE_REQUIREMENTS))
    expected = {"cache": core, "events": core, "storage": core, "rate_limiting": core | {"pyjwt"}}
    for module, names in expected.items():
        (tmp_path / module).mkdir()
        assert names_of(requirements_of(tmp_path / module, [module])) == names, module


def test_no_duplicates_when_modules_share_a_distribution() -> None:
    lines = runtime_requirements(resolve_selection(["auth", "notifications", "rate_limiting"]).modules)
    names = [canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in lines]
    assert len(names) == len(set(names))
    assert names.count("email-validator") == names.count("pyjwt") == 1


def test_ordering_is_deterministic_core_first_then_module_order() -> None:
    modules = resolve_selection(["notifications", "auth", "scheduler"]).modules
    first = runtime_requirements(modules)
    assert first == runtime_requirements(modules)
    assert list(first[: len(CORE_REQUIREMENTS)]) == list(CORE_REQUIREMENTS)
    order = [canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in first[len(CORE_REQUIREMENTS):]]
    assert order == ["sqlalchemy", "alembic", "psycopg", "argon2-cffi", "pyjwt", "email-validator", "cronsim"]


def test_optional_integrations_are_not_installed_but_documented() -> None:
    everything = resolve_selection(list(MODULE_RUNTIME)).modules
    text = render_requirements("Demo", everything)
    runtime, development = split_requirements(text)
    installed = names_of(runtime)
    for optional in ("redis", "boto3", "firebase-admin"):
        assert optional not in installed
    assert "jinja2" in installed  # D-1: the notifications starter templates need it, so the `templates` extra is installed
    comments = [l for l in text.splitlines() if l.startswith("#   pip install")]
    mentioned = " ".join(comments)
    for needed, why in (("redis", "CACHE_DRIVER=redis"), ("boto3", "STORAGE_DEFAULT_DISK=s3"), ("firebase-admin", "PUSH_DRIVER=fcm")):
        assert needed in mentioned and why in mentioned
    assert "Jinja2" not in mentioned  # installed, so no longer an "optional, not installed" note
    assert not {"pytest", "httpx", "httpx2"} & installed
    assert names_of(development) == {"pytest", "httpx2", "httpx"}


def test_core_only_mentions_no_optional_package(tmp_path: Path) -> None:
    text = (generate(tmp_path, ["core"]) / "requirements.txt").read_text().lower()
    for word in ("redis", "boto3", "firebase", "jinja2", "sqlalchemy", "psycopg", "optional"):
        assert word not in text


def test_development_dependencies_are_a_separate_trailing_section(tmp_path: Path) -> None:
    text = (generate(tmp_path, ["database"]) / "requirements.txt").read_text()
    head, marker, tail = text.partition("# Development and tests")
    assert marker and "pytest" not in head and "httpx" not in head
    assert "pytest" in tail and "SQLAlchemy" not in tail


def test_driver_specific_requirements_follow_the_selected_driver() -> None:
    assert "redis" not in names_of(list(runtime_requirements(["core", "database", "queue"])))
    assert "redis" in names_of(list(runtime_requirements(["core", "queue"])))  # QUEUE_DRIVER=redis is implied
    assert "redis" in names_of(list(runtime_requirements(["core", "cache"], {"CACHE_DRIVER": "redis"})))
    assert "boto3" in names_of(list(runtime_requirements(["core", "storage"], {"STORAGE_DEFAULT_DISK": "s3"})))
    assert "boto3" not in names_of(list(runtime_requirements(["core", "storage"])))
    assert optional_integrations(["core", "storage"]) == (("boto3", "STORAGE_DEFAULT_DISK=s3"),)


def test_distribution_names_are_real_pypi_names_not_import_names() -> None:
    assert DISTRIBUTIONS["pyjwt"].startswith("PyJWT") and DISTRIBUTIONS["argon2-cffi"].startswith("argon2-cffi")
    assert DISTRIBUTIONS["psycopg"].startswith("psycopg[binary]")
    assert DISTRIBUTIONS["firebase-admin"].startswith("firebase-admin")
    for wrong in ("jwt", "argon2", "firebase_admin", "email_validator", "yaml"):
        assert wrong not in DISTRIBUTIONS
    for line in DISTRIBUTIONS.values():
        assert re.fullmatch(r"[A-Za-z0-9._-]+(\[[a-z]+\])?>=[0-9][^,]*,<[0-9][^,]*", line), line


def test_mapping_agrees_with_the_manifest() -> None:
    specs = {spec.name: spec for spec in MANIFEST}
    for module, runtime in MODULE_RUNTIME.items():
        declared = set(manifest_distributions(module))
        assert {canonical(d) for d in runtime} <= declared, module  # runtime packages are declared by the module
    for spec in MANIFEST:
        for distribution in spec.extra_dependencies:
            if spec.name != "testing":
                assert canonical(distribution) in DISTRIBUTIONS, distribution  # every declared package has a requirement
    for _module, _setting, _value, _import, pip_name in PACKAGE_RULES:
        assert canonical(pip_name) in DISTRIBUTIONS
    assert set(MODULE_RUNTIME) == {name for name, spec in specs.items() if spec.provider}
    assert {canonical(k) for k in IMPORT_NAMES} == set(DISTRIBUTIONS)


def test_an_unknown_distribution_is_an_error() -> None:
    from fastapi_modular_framework.cli.generators import requirements as module

    with pytest.raises(ProjectGenerationError, match="No requirement is defined"):
        module._distribution_line("left-pad")


# --------------------------- the requirements are sufficient (imports verified in a subprocess)
PROBE = textwrap.dedent(
    """
    import importlib.abc, json, os, sys
    root, modules, allowed = sys.argv[1], json.loads(sys.argv[2]), set(json.loads(sys.argv[3]))
    names = json.loads(sys.argv[4])
    sys.path.insert(0, root); os.chdir(root)
    blocked = set(names) - allowed
    class Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name.split(".")[0] in blocked:
                raise ImportError("BLOCKED " + name)
    sys.meta_path.insert(0, Blocker())
    os.environ["FRAMEWORK_MODULES"] = json.dumps(modules)
    os.environ["ENVIRONMENT"] = "development"
    from fastapi_modular_framework.core.config import Settings
    from fastapi_modular_framework.core.application import create_application
    from fastapi_modular_framework.cli.registry import get_command_specs
    settings = Settings(_env_file=None)
    application = create_application(settings)
    for spec in get_command_specs(application.state.settings):
        spec.callback
    print(json.dumps(sorted(m for m in sys.modules if m.startswith("fastapi_modular_framework.providers.") and m != "fastapi_modular_framework.providers.base")))
    """
)


@pytest.mark.parametrize(
    "selection",
    [["core"], ["cache"], ["events"], ["storage"], ["rate_limiting"], ["database"], ["auth"], ["queue", "database"],
     ["scheduler"], ["notifications"], ["rate_limiting", "cache", "events", "storage", "auth", "scheduler", "notifications"]],
)
def test_requirements_are_sufficient_and_disabled_modules_are_not_imported(selection: list[str]) -> None:
    modules = resolve_selection(selection).modules
    allowed = [IMPORT_NAMES[canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0])]
               for line in runtime_requirements(modules) if canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) in IMPORT_NAMES]
    result = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, str(ROOT), json.dumps(list(modules)), json.dumps(allowed), json.dumps(sorted(IMPORT_NAMES.values()))],
        capture_output=True, text=True, timeout=120, check=False,
        env={k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_MODULES"}},
    )
    assert result.returncode == 0, f"{selection}: {result.stderr[-1500:]}"
    imported = {m.rsplit(".", 1)[-1] for m in json.loads(result.stdout.strip().splitlines()[-1])}
    disabled = {"cache", "queue", "scheduler", "notifications", "storage", "rate_limit", "authentication", "database", "events"}
    expected = {"cache": "cache", "queue": "queue", "scheduler": "scheduler", "notifications": "notifications",
                "storage": "storage", "rate_limiting": "rate_limit", "auth": "authentication", "database": "database",
                "events": "events"}
    enabled = {expected[m] for m in modules if m in expected}
    assert not (imported & disabled) - enabled, f"disabled providers were imported: {(imported & disabled) - enabled}"


# --------------------------------------------------------------------------- F. safety
def test_generation_never_touches_the_network_or_other_modules() -> None:
    code = textwrap.dedent(
        """
        import socket, sys, tempfile
        from pathlib import Path
        def refuse(*a, **k):
            raise AssertionError("network access")
        socket.socket.connect = refuse
        socket.create_connection = refuse
        from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
        from fastapi_modular_framework.cli.generators.project import ProjectGenerator
        modules = resolve_selection(["auth", "scheduler", "notifications", "storage", "rate_limiting"]).modules
        with tempfile.TemporaryDirectory() as tmp:
            ProjectGenerator(Path(tmp), modules=modules).generate("Demo")
        heavy = [m for m in sys.modules if m.split(".")[0] in {"sqlalchemy", "alembic", "redis", "psycopg", "boto3", "jwt", "argon2", "jinja2", "cronsim", "firebase_admin"}
                 or m.startswith(("fastapi_modular_framework.providers", "fastapi_modular_framework.database", "fastapi_modular_framework.cache", "fastapi_modular_framework.queue", "fastapi_modular_framework.scheduler", "fastapi_modular_framework.notifications", "fastapi_modular_framework.storage", "fastapi_modular_framework.rate_limiting", "fastapi_modular_framework.events", "fastapi_modular_framework.models"))]
        print(sorted(heavy))
        """
    )
    result = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + code],
                            capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == "[]"


def test_a_failed_generation_with_modules_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.generators import project

    calls = {"n": 0}
    original = project.FileGenerator.write

    def flaky(self, directory, filename, content):
        calls["n"] += 1
        if calls["n"] == 5:
            raise OSError(28, "No space left on device")
        return original(self, directory, filename, content)

    monkeypatch.setattr(project.FileGenerator, "write", flaky)
    with pytest.raises(ProjectGenerationError, match="Nothing was left behind"):
        ProjectGenerator(tmp_path, modules=resolve_selection(["auth"]).modules).generate("BlogAPI")
    assert list(tmp_path.iterdir()) == []


def test_requirements_failure_happens_before_anything_is_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.generators import requirements

    monkeypatch.setitem(requirements.MODULE_RUNTIME, "cache", ("left-pad",))
    with pytest.raises(ProjectGenerationError, match="No requirement is defined"):
        ProjectGenerator(tmp_path, modules=resolve_selection(["cache"]).modules).generate("BlogAPI")
    assert list(tmp_path.iterdir()) == []


def test_modules_do_not_change_the_path_protections(tmp_path: Path) -> None:
    result = runner.invoke(create_cli(), ["create:project", "../../x", "--path", str(tmp_path), "--modules", "cache"])
    assert result.exit_code == 2 and list(tmp_path.iterdir()) == []
    assert runner.invoke(create_cli(), ["create:project", "BlogAPI", "--path", "a/../b", "--modules", "cache"]).exit_code == 2


def test_generation_does_not_mutate_global_state(tmp_path: Path) -> None:
    before = (dict(DISTRIBUTIONS), dict(MODULE_RUNTIME), tuple(MANIFEST))
    generate(tmp_path, ["auth"])
    assert (dict(DISTRIBUTIONS), dict(MODULE_RUNTIME), tuple(MANIFEST)) == before


PACKAGE = "src/fastapi_modular_framework"
MIGRATION_HASHES = {
    f"{PACKAGE}/migrations/versions/0001_create_users_table.py": "45f86cec09ee8c6cd60735a8debc6ba190ed2d0b6306e6358708f1865660c5f0",
    f"{PACKAGE}/migrations/versions/0002_rename_password_to_password_hash.py": "5752ea4e611f340637cef1ce0e0c3bcd4722d86ca5b82be9f8c2a51f2d5ae235",
    # Phase 7: the ONLY change to an existing migration is its import path (``app.core.security`` ->
    # ``fastapi_modular_framework.core.security``). Revision ids, order and behaviour are unchanged. The previous
    # hash was d1fff45797e935ecdccbdbd26604d4abc2addba82852aa978ff8eeed5a08df64.
    f"{PACKAGE}/migrations/versions/0003_hash_existing_plaintext_passwords.py": "6074a9029813e639b1b4d2744ad5ec08b19b294a1e01f8fd5ee438ea6f84e3ef",
    f"{PACKAGE}/migrations/versions/0004_add_rbac_and_refresh_tokens.py": "2d334ae95cf210e173744b9f26832b9aa8901a548ea142733d8f10d5abf23590",
    f"{PACKAGE}/queue/migrations/0005_create_queue_tables.py": "9829a193444da73fc357ebd065fbb795efa883a948ad5472370d609835943a81",
    f"{PACKAGE}/scheduler/migrations/0006_create_scheduler_tables.py": "1c688d79fb52995349cfa8907292efe8d6f8c0e999939f7cfdd89c9893191e5b",
    f"{PACKAGE}/notifications/migrations/0007_create_notifications_table.py": "aae936f583c092d03cd3cded1399f04a878dcbe452e988fa2f4274e339fbbc69",
}


def test_migration_files_are_untouched() -> None:
    """Hashes recorded after Phase 5 (one documented import-path change in 0003, see above)."""
    for relative, digest in MIGRATION_HASHES.items():
        assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest, relative
    assert sorted(p.name for p in (ROOT / PACKAGE / "migrations" / "versions").glob("0*.py")) == sorted(
        Path(r).name for r in MIGRATION_HASHES if "/migrations/versions/" in r
    )


def test_a_generated_database_and_auth_project_works(tmp_path: Path) -> None:
    target = generate(tmp_path, ["auth"])
    (target / ".env").write_text((target / ".env.example").read_text())
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_PATH", "FRAMEWORK_MODULES"}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=target, env=env,
                            capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    assert "6 passed" in result.stdout  # the 4 core tests + the 2 module tests generated since Phase 6


def test_documentation_describes_module_selection() -> None:
    doc = (ROOT / "docs" / "architecture" / "project-generator.md").read_text()
    for text in ("--modules", "--no-interaction", "--yes", "requirements.txt", "QUEUE_DRIVER", "optional"):
        assert text in doc


def test_core_cli_modules_do_not_import_database_packages_eagerly() -> None:
    import ast

    banned = {"sqlalchemy", "alembic", "fastapi_modular_framework.cli.services.database", "fastapi_modular_framework.cli.services.migrations", "fastapi_modular_framework.cli.commands.rollback"}
    for relative in ("cli/services/health.py", "cli/commands/storage_admin.py", "cli/commands/queue_admin.py",
                     "cli/commands/schedule_admin.py"):
        tree = ast.parse((ROOT / PACKAGE / relative).read_text())
        top = {alias.name for n in tree.body if isinstance(n, ast.Import) for alias in n.names}
        top |= {n.module for n in tree.body if isinstance(n, ast.ImportFrom) and n.module}
        assert not any(name == b or name.startswith(b + ".") for name in top for b in banned), relative


def test_ask_confirmation_is_still_available_from_rollback() -> None:
    from fastapi_modular_framework.cli.commands import rollback, runner

    assert rollback.ask_confirmation is runner.ask_confirmation


def test_every_manifest_dependency_is_classified() -> None:
    """Each declared package is (a) a default runtime dependency, (b) a driver-specific optional dependency
    of that module, (c) an explicitly documented optional integration, or (d) test tooling of a dev-only module."""
    from fastapi_modular_framework.cli.generators.requirements import EXTRA_NOTES

    driver = {(module, canonical(pip)) for module, _s, _v, _i, pip in PACKAGE_RULES}
    documented = {(module, canonical(name)) for module, notes in EXTRA_NOTES.items() for name, _why in notes}
    development = {canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in DEVELOPMENT_REQUIREMENTS}
    for spec in MANIFEST:
        runtime = {canonical(d) for d in MODULE_RUNTIME.get(spec.name, ())}
        for raw in spec.extra_dependencies:
            name = canonical(raw)
            classes = [name in runtime, (spec.name, name) in driver, (spec.name, name) in documented,
                       spec.development_only and name in development]
            assert sum(classes) >= 1, f"{spec.name}: '{raw}' is declared but not classified (unused package?)"


def test_no_distribution_is_defined_without_a_use() -> None:
    from fastapi_modular_framework.cli.generators.requirements import EXTRA_NOTES

    used = {canonical(d) for deps in MODULE_RUNTIME.values() for d in deps}
    used |= {canonical(pip) for *_rest, pip in PACKAGE_RULES}
    used |= {canonical(name) for notes in EXTRA_NOTES.values() for name, _ in notes}
    assert set(DISTRIBUTIONS) == used
    declared = {canonical(d) for spec in MANIFEST for d in spec.extra_dependencies}
    assert set(DISTRIBUTIONS) <= declared  # nothing is generated that no module declares


def test_phonenumbers_is_not_declared_or_generated() -> None:
    assert "phonenumbers" not in {canonical(d) for spec in MANIFEST for d in spec.extra_dependencies}
    assert "phonenumbers" not in DISTRIBUTIONS
    sources = "".join(p.read_text() for p in (ROOT / "src" / "fastapi_modular_framework" / "notifications").rglob("*.py"))
    assert "import phonenumbers" not in sources and "from phonenumbers" not in sources
    everything = resolve_selection(list(MODULE_RUNTIME)).modules
    assert "phonenumbers" not in render_requirements("Demo", everything).lower()


# ------------------------------------------------------------------ D-1: notifications starter templates need Jinja2
def test_d1_notifications_projects_install_the_templates_extra() -> None:
    from fastapi_modular_framework.cli.generators.requirements import framework_extras, framework_requirement

    assert "templates" in framework_extras(["core", "database", "notifications"])
    assert framework_requirement("0.1.0", ["core", "database", "notifications"]) == (
        "fastapi-modular-framework[database,notifications,templates]>=0.1.0,<0.2.0"
    )
    assert "jinja2" in names_of(split_requirements("fastapi-modular-framework[notifications,templates]>=0.1.0,<0.2.0\n")[0])


@pytest.mark.parametrize("modules", [["database", "auth"], ["cache"], ["queue"], ["scheduler"], ["storage"], ["rate_limiting"]])
def test_d1_other_modules_do_not_get_the_templates_extra(modules: list[str]) -> None:
    from fastapi_modular_framework.cli.generators.requirements import framework_extras

    assert "templates" not in framework_extras(resolve_selection(modules).modules)


def test_d1_generated_notifications_project_is_consistent_and_ships_its_template(tmp_path: Path) -> None:
    import tomllib

    target = generate(tmp_path, ["notifications"])
    text = (target / "requirements.txt").read_text()
    requirement = [l for l in text.splitlines() if l.startswith("fastapi-modular-framework")]
    project = tomllib.loads((target / "pyproject.toml").read_text())["project"]["dependencies"]
    assert requirement == project and len(requirement) == 1
    assert requirement[0].endswith(">=0.1.0,<0.2.0") and "templates" in requirement[0] and "notifications" in requirement[0]
    assert "jinja2" in names_of(split_requirements(text)[0])
    assert list(target.rglob("welcome.html"))  # the template that needs Jinja2 is still generated
    assert "Jinja2" not in text.split("# Development and tests")[0].replace("fastapi-modular-framework", "")  # no stale optional note
