"""STEP 8 Phase 4: ``create:project`` - naming, generation, safety, CLI and the generated application."""

import ast
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.generators import file_generator
from fastapi_modular_framework.cli.generators.project import (
    PROJECT_FILES,
    ProjectGenerator,
    resolve_destination,
)
from fastapi_modular_framework.cli.generators.template_engine import TemplateEngine
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.registry import get_command_specs
from fastapi_modular_framework.cli.utils.errors import (
    FileExistsCLIError,
    InvalidNameError,
    ProjectGenerationError,
    TemplateError,
    UnsafePathError,
)
from fastapi_modular_framework.cli.utils.project_names import parse_project_name
from tests.helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()

EXPECTED_FILES = {
    "blog_api/__init__.py", "blog_api/main.py", "blog_api/api/__init__.py", "blog_api/api/router.py",
    "blog_api/api/routes/__init__.py", "blog_api/api/routes/health.py",
    "config/__init__.py", "config/settings.py",
    "tests/__init__.py", "tests/test_health.py",
    ".env.example", ".gitignore", "requirements.txt", "pyproject.toml", "manage.py", "README.md",
}


def generate(tmp_path: Path, name: str = "BlogAPI", **kwargs) -> Path:
    return ProjectGenerator(tmp_path).generate(name, **kwargs).target


def invoke(*args: str):
    return runner.invoke(create_cli(), ["create:project", *args])


def tree(path: Path) -> set[str]:
    return {p.relative_to(path).as_posix() for p in path.rglob("*")}


# --------------------------------------------------------------------------- naming
@pytest.mark.parametrize(
    "raw,slug,package,title",
    [
        ("BlogAPI", "blog-api", "blog_api", "Blog API"),
        ("BlogApi", "blog-api", "blog_api", "Blog Api"),
        ("blog-api", "blog-api", "blog_api", "Blog Api"),
        ("blog_api", "blog-api", "blog_api", "Blog Api"),
        ("blogApi", "blog-api", "blog_api", "Blog Api"),
        ("EcommerceAPI", "ecommerce-api", "ecommerce_api", "Ecommerce API"),
        ("URLShortener", "url-shortener", "url_shortener", "URL Shortener"),
        ("Blog2API", "blog2-api", "blog2_api", "Blog2 API"),
        ("shop", "shop", "shop", "Shop"),
    ],
)
def test_project_names_are_normalised(raw: str, slug: str, package: str, title: str) -> None:
    names = parse_project_name(raw)
    assert (names.slug, names.package, names.title) == (slug, package, title)
    assert names.package.isidentifier()


@pytest.mark.parametrize(
    "raw",
    ["", "   ", "../../important", "..", ".", "/etc", "a/b", "a\\b", "~", "blog.api", "bl@g", "blog api!", "1blog",
     "-blog", "class", "import", "con", "nul", "com1", "app", "config", "tests", "test", "manage", "os", "sys", "json",
     "fastapi", "tmp", "etc", "x" * 65, "blog\x00", "blog:api"],
)
def test_invalid_and_reserved_names_are_rejected(raw: str) -> None:
    with pytest.raises(InvalidNameError):
        parse_project_name(raw)


def test_every_generated_package_name_is_importable_syntax() -> None:
    for raw in ("BlogAPI", "URLShortener", "a", "x1", "My Blog"):
        ast.parse(f"import {parse_project_name(raw).package}")


# ------------------------------------------------------------------------ generation
def test_generates_the_expected_structure(tmp_path: Path) -> None:
    target = generate(tmp_path)
    assert target == tmp_path.resolve() / "blog-api"
    files = {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}
    assert files == EXPECTED_FILES
    assert {path for path, _ in PROJECT_FILES} == {f.replace("blog_api", "{{ package }}") for f in EXPECTED_FILES}
    assert not [p for p in tmp_path.iterdir() if p.name != "blog-api"]  # no staging leftovers


def test_generated_python_compiles_and_nothing_is_left_unsubstituted(tmp_path: Path) -> None:
    target = generate(tmp_path, "URLShortener")
    for path in target.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "{{ " not in text, path
            if path.suffix == ".py":
                compile(text, str(path), "exec")
    assert (target / "url_shortener" / "main.py").is_file()


def test_values_are_substituted(tmp_path: Path) -> None:
    target = generate(tmp_path)
    readme = (target / "README.md").read_text()
    assert readme.startswith("# Blog API") and "uvicorn blog_api.main:app --reload" in readme
    assert "blog-api/" in readme and "http://127.0.0.1:8000/docs" in readme and "pytest -q" in readme
    assert "Phase" not in readme  # user-facing text says "a later release"
    settings = (target / "config" / "settings.py").read_text()
    assert 'APP_NAME: str = "Blog API"' in settings and "FRAMEWORK_MODULES" in settings and "= []" in settings
    env = (target / ".env.example").read_text()
    assert "APP_NAME=Blog API" in env and "FRAMEWORK_MODULES=[]" in env and "FRAMEWORK_PATH" not in env
    main = (target / "blog_api" / "main.py").read_text()
    assert "from fastapi_modular_framework.core.application import create_application" in main and "create_application(settings)" in main
    assert "from blog_api.api.router import register_routes" in main
    assert "blog_api" in (target / "tests" / "test_health.py").read_text()


def test_generated_files_carry_no_secrets_or_machine_paths(tmp_path: Path) -> None:
    target = generate(tmp_path)
    env = (target / ".env.example").read_text()
    for forbidden in ("PASSWORD", "SECRET", "TOKEN", "API_KEY", "postgresql"):
        assert forbidden not in env
    assert not (target / "config" / "framework.py").exists()  # no development integration module any more
    for path in target.rglob("*"):
        if path.is_file():
            assert str(tmp_path) not in path.read_text(), path


def test_requirements_are_minimal(tmp_path: Path) -> None:
    text = (generate(tmp_path) / "requirements.txt").read_text().lower()
    for optional in ("sqlalchemy", "alembic", "psycopg", "redis", "boto3", "jwt", "argon2", "jinja2", "cronsim", "firebase"):
        assert optional not in text
    # the framework package brings fastapi, uvicorn, pydantic-settings and typer with it
    for needed in ("fastapi-modular-framework>=", "pytest", "httpx"):
        assert needed in text
    assert "my-framework" not in "\n".join(l for l in text.splitlines() if not l.startswith("#"))  # no invented package


def test_manage_py_is_executable(tmp_path: Path) -> None:
    assert os.access(generate(tmp_path) / "manage.py", os.X_OK)


def test_generation_is_reproducible(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = generate(tmp_path / "a")
    b = generate(tmp_path / "b")
    assert {p.relative_to(a).as_posix(): p.read_text() for p in a.rglob("*") if p.is_file() and p.name != ".env.example"} == {
        p.relative_to(b).as_posix(): p.read_text() for p in b.rglob("*") if p.is_file() and p.name != ".env.example"
    }


def test_the_shared_template_engine_is_used(tmp_path: Path) -> None:
    calls: list[str] = []

    class Spy(TemplateEngine):
        def render(self, name, context):  # noqa: ANN001
            calls.append(name)
            return super().render(name, context)

    ProjectGenerator(tmp_path, engine=Spy()).generate("BlogAPI")
    assert len(calls) == len(PROJECT_FILES) and all(c.startswith("project/") for c in calls)


def test_template_values_are_never_re_expanded() -> None:
    assert TemplateEngine.render_string("{{ title }}", {"title": "{{ package }}"}) == "{{ package }}"


def test_invalid_python_from_a_template_is_never_written(tmp_path: Path) -> None:
    class Broken(TemplateEngine):
        def render(self, name, context):  # noqa: ANN001
            return "def broken(:\n" if name.endswith("main.py.tpl") else super().render(name, context)

    with pytest.raises(TemplateError, match="invalid Python"):
        ProjectGenerator(tmp_path, engine=Broken()).generate("BlogAPI")
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------- safety
def test_existing_project_directory_is_refused_and_untouched(tmp_path: Path) -> None:
    existing = tmp_path / "blog-api"
    existing.mkdir()
    (existing / "keep.txt").write_text("precious")
    for force in (False, True):
        with pytest.raises(FileExistsCLIError, match="not empty"):
            generate(tmp_path, force=force)
    assert tree(existing) == {"keep.txt"} and (existing / "keep.txt").read_text() == "precious"
    assert [p.name for p in tmp_path.iterdir()] == ["blog-api"]


def test_existing_file_with_the_project_name_is_refused(tmp_path: Path) -> None:
    (tmp_path / "blog-api").write_text("a file")
    with pytest.raises(FileExistsCLIError, match="not a directory"):
        generate(tmp_path, force=True)
    assert (tmp_path / "blog-api").read_text() == "a file"


def test_existing_empty_directory_needs_force(tmp_path: Path) -> None:
    (tmp_path / "blog-api").mkdir()
    with pytest.raises(FileExistsCLIError, match="--force"):
        generate(tmp_path)
    assert list((tmp_path / "blog-api").iterdir()) == []
    target = generate(tmp_path, force=True)
    assert {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} == EXPECTED_FILES


def test_force_never_replaces_hidden_files(tmp_path: Path) -> None:
    existing = tmp_path / "blog-api"
    existing.mkdir()
    (existing / ".env").write_text("SECRET=1")
    with pytest.raises(FileExistsCLIError):
        generate(tmp_path, force=True)
    assert (existing / ".env").read_text() == "SECRET=1"


def test_symlink_targets_are_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "blog-api").symlink_to(real, target_is_directory=True)
    with pytest.raises(FileExistsCLIError, match="symbolic link"):
        generate(tmp_path, force=True)
    assert list(real.iterdir()) == []


def test_unrelated_files_in_the_destination_are_untouched(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("mine")
    (tmp_path / "other-project").mkdir()
    (tmp_path / "other-project" / "a.py").write_text("x = 1")
    generate(tmp_path)
    assert (tmp_path / "notes.txt").read_text() == "mine" and (tmp_path / "other-project" / "a.py").read_text() == "x = 1"


@pytest.mark.parametrize("path", ["../elsewhere", "a/../../b", "..", ""])
def test_destination_traversal_is_refused(tmp_path: Path, path: str) -> None:
    with pytest.raises(UnsafePathError):
        resolve_destination(path, cwd=tmp_path)


def test_destination_must_exist_and_be_a_directory(tmp_path: Path) -> None:
    with pytest.raises(ProjectGenerationError, match="does not exist"):
        resolve_destination(str(tmp_path / "missing"))
    (tmp_path / "f").write_text("x")
    with pytest.raises(ProjectGenerationError, match="not a directory"):
        resolve_destination(str(tmp_path / "f"))


def test_home_directory_is_expanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Projects").mkdir()
    assert resolve_destination("~/Projects/") == (tmp_path / "Projects").resolve()


def test_relative_destination_is_resolved_against_the_working_directory(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    assert resolve_destination("sub", cwd=tmp_path) == (tmp_path / "sub").resolve()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory permissions")
def test_unwritable_destination_fails_safely(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with pytest.raises(ProjectGenerationError, match="not writable"):
            resolve_destination(str(locked))
        with pytest.raises(ProjectGenerationError):
            ProjectGenerator(locked).generate("BlogAPI")
    finally:
        locked.chmod(0o700)
    assert list(locked.iterdir()) == []


def test_partial_failure_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_write = file_generator.FileGenerator.write
    count = {"n": 0}

    def flaky(self, directory, filename, content, *, force=False):  # noqa: ANN001
        count["n"] += 1
        if count["n"] == 7:
            raise OSError(28, "No space left on device")
        return real_write(self, directory, filename, content, force=force)

    monkeypatch.setattr(file_generator.FileGenerator, "write", flaky)
    with pytest.raises(ProjectGenerationError, match="Nothing was left behind"):
        generate(tmp_path)
    assert count["n"] == 7
    assert list(tmp_path.iterdir()) == []  # neither the project nor the staging directory


def test_failure_in_an_existing_empty_directory_keeps_the_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "blog-api").mkdir()
    monkeypatch.setattr(Path, "rename", lambda self, target: (_ for _ in ()).throw(OSError(13, "denied")))
    with pytest.raises(ProjectGenerationError):
        generate(tmp_path, force=True)
    assert (tmp_path / "blog-api").is_dir() and list((tmp_path / "blog-api").iterdir()) == []
    assert [p.name for p in tmp_path.iterdir()] == ["blog-api"]


def test_keyboard_interrupt_also_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(self, *a, **k):  # noqa: ANN001
        raise KeyboardInterrupt

    monkeypatch.setattr(file_generator.FileGenerator, "write", interrupted)
    with pytest.raises(KeyboardInterrupt):
        generate(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_file_that_appears_during_generation_is_not_overwritten(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original_install = ProjectGenerator._install

    def racing_install(self, staging, target, *, force):  # noqa: ANN001
        target.mkdir()
        (target / "mine.txt").write_text("keep")
        return original_install(self, staging, target, force=force)

    monkeypatch.setattr(ProjectGenerator, "_install", racing_install)
    with pytest.raises(FileExistsCLIError):
        generate(tmp_path)
    assert (tmp_path / "blog-api" / "mine.txt").read_text() == "keep"
    assert [p.name for p in tmp_path.iterdir()] == ["blog-api"]


# --------------------------------------------------------------------------------- CLI
def test_help_describes_the_command() -> None:
    result = invoke("--help")
    assert result.exit_code == 0
    for text in ("PROJECT_NAME", "--path", "--force", "EMPTY directory"):
        assert text in result.output


def test_cli_creates_a_project(tmp_path: Path) -> None:
    result = invoke("BlogAPI", "--path", str(tmp_path))
    assert result.exit_code == 0, result.output
    assert "Project 'Blog API' created." in result.output
    assert "uvicorn blog_api.main:app --reload" in result.output and "blog-api/README.md" in result.output
    assert (tmp_path / "blog-api" / "blog_api" / "main.py").is_file()


def test_cli_defaults_to_the_current_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert invoke("EcommerceAPI").exit_code == 0
    assert (tmp_path / "ecommerce-api" / "ecommerce_api").is_dir()


@pytest.mark.parametrize("name", ["../../important", "/abs/path", "con", "1bad", "app"])
def test_cli_invalid_names_exit_2(tmp_path: Path, name: str) -> None:
    result = invoke(name, "--path", str(tmp_path))
    assert result.exit_code == 2
    assert list(tmp_path.iterdir()) == []


def test_cli_missing_argument_is_a_usage_error() -> None:
    assert invoke().exit_code == 2


def test_cli_existing_project_exit_1(tmp_path: Path) -> None:
    assert invoke("BlogAPI", "--path", str(tmp_path)).exit_code == 0
    again = invoke("BlogAPI", "--path", str(tmp_path), "--force")
    assert again.exit_code == 1 and "not empty" in again.output.replace("\n", " ")


def test_cli_unsafe_destination_exit_2(tmp_path: Path) -> None:
    assert invoke("BlogAPI", "--path", "../up").exit_code == 2


def test_cli_missing_destination_exit_1(tmp_path: Path) -> None:
    assert invoke("BlogAPI", "--path", str(tmp_path / "nope")).exit_code == 1


def test_cli_force_into_empty_directory(tmp_path: Path) -> None:
    (tmp_path / "blog-api").mkdir()
    assert invoke("BlogAPI", "--path", str(tmp_path)).exit_code == 1
    assert invoke("BlogAPI", "--path", str(tmp_path), "-f").exit_code == 0


def test_command_is_available_in_a_core_only_cli() -> None:
    assert "create:project" in {s.display_name for s in get_command_specs(make_settings(FRAMEWORK_MODULES=[]))}
    result = runner.invoke(create_cli(make_settings(FRAMEWORK_MODULES=[])), ["--help"])
    assert "create:project" in result.output


def test_existing_commands_are_unchanged() -> None:
    names = {s.display_name for s in get_command_specs(make_settings())}
    assert len(names) == 46
    for existing in ("make:controller", "migrate", "queue:work", "cache:check", "list", "version", "rate-limit:check"):
        assert existing in names


# ---------------------------------------------------------------- the generated application
def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_PATH", "FRAMEWORK_MODULES", "PYTHONPATH"}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


@pytest.fixture(scope="module")
def sample(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("generated")
    target = generate(base, "BlogAPI")
    (target / ".env").write_text((target / ".env.example").read_text())  # README step: cp .env.example .env
    return target


def test_generated_project_compiles(sample: Path) -> None:
    result = subprocess.run([sys.executable, "-m", "compileall", "-q", str(sample)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_generated_project_test_suite_passes(sample: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=sample, env=_env(), capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    assert "4 passed" in result.stdout and "warning" not in result.stdout.lower()


def test_generated_application_starts_and_serves(sample: Path) -> None:
    code = textwrap.dedent(
        f"""
        import sys, json
        sys.path.insert(0, {str(sample)!r})
        from fastapi.testclient import TestClient
        from blog_api.main import app
        with TestClient(app) as client:
            health = client.get("/api/v1/health")
            details = client.get("/api/v1/health/app")
            schema = client.get("/openapi.json")
            docs = client.get("/docs")
        print(json.dumps([health.status_code, details.json()["app"], schema.status_code, docs.status_code,
                          sorted(schema.json()["paths"]), [type(p).__name__ for p in app.state.providers.providers]]))
        """
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=sample, env=_env(), capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-3000:]
    import json

    health, app_name, schema, docs, paths, providers = json.loads(result.stdout.strip().splitlines()[-1])
    assert (health, app_name, schema, docs) == (200, "Blog API", 200, 200)
    assert paths == ["/", "/api/v1/health", "/api/v1/health/app"]
    assert providers == ["CoreServiceProvider"]  # core only: no database/auth/cache/queue...


def test_generated_application_needs_no_optional_library(sample: Path) -> None:
    """The generated requirements are enough: importing and serving never touches an optional package."""
    code = textwrap.dedent(
        f"""
        import sys
        for blocked in ("sqlalchemy", "alembic", "psycopg", "psycopg2", "jwt", "argon2", "redis", "boto3", "botocore",
                        "email_validator", "jinja2", "cronsim", "phonenumbers", "firebase_admin"):
            sys.modules[blocked] = None  # any import of these now raises ImportError
        sys.path.insert(0, {str(sample)!r})
        from fastapi.testclient import TestClient
        from blog_api.main import app
        with TestClient(app) as client:
            assert client.get("/api/v1/health").status_code == 200
        print("ok")
        """
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=sample, env=_env(), capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0 and result.stdout.strip().endswith("ok"), result.stderr[-3000:]


def test_generated_manage_py_runs_the_framework_cli(sample: Path) -> None:
    result = subprocess.run([sys.executable, "manage.py", "list"], cwd=sample, env=_env(), capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    assert "create:project" in result.stdout and "version" in result.stdout and "migrate" not in result.stdout


def test_generated_project_has_no_checkout_integration(sample: Path) -> None:
    """The framework is an installed dependency: no FRAMEWORK_PATH, no sys.path edits, no framework.py."""
    for path in sample.rglob("*"):
        if path.is_file() and ".pytest_cache" not in path.parts and "__pycache__" not in path.parts:
            text = path.read_text()
            assert "FRAMEWORK_PATH" not in text and "ensure_framework" not in text and "sys.path" not in text, path
    assert (sample / "requirements.txt").read_text().count("fastapi-modular-framework") == 1
    assert "fastapi-modular-framework" in (sample / "pyproject.toml").read_text()


def test_framework_repository_itself_is_untouched_by_generation(tmp_path: Path) -> None:
    before = sorted(p.name for p in ROOT.iterdir() if p.name not in {"__pycache__", ".pytest_cache"})
    generate(tmp_path)
    assert sorted(p.name for p in ROOT.iterdir() if p.name not in {"__pycache__", ".pytest_cache"}) == before
