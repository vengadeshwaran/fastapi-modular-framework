"""STEP 8 Phase 4 corrections: module-aware production validation and generated env-file resolution."""

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

from pydantic import SecretStr, ValidationError
import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.cli.generators.project import ProjectGenerator

ROOT = Path(__file__).resolve().parents[1]
STRONG = SecretStr("9f8e7d6c5b4a3928172635445362718099aabbccddeeff")
WEAK = SecretStr("change-this-dev-only-secret-key-value-0000")


def production(**overrides: object) -> Settings:
    """Production settings with NO database password and a weak JWT secret unless overridden."""
    values: dict[str, object] = {"ENVIRONMENT": "production", "DEBUG": False, "JWT_SECRET_KEY": WEAK}
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


# ------------------------------------------------------------------ production security
def test_core_only_production_needs_no_database_credentials_and_no_jwt_secret() -> None:
    settings = production(FRAMEWORK_MODULES=[])
    assert settings.is_production and settings.FRAMEWORK_MODULES == []
    app = create_application(settings)  # and the application really starts
    assert [type(p).__name__ for p in app.state.providers.providers] == ["CoreServiceProvider"]


def test_core_only_production_keeps_the_general_checks() -> None:
    with pytest.raises(ValidationError, match="DEBUG must be disabled"):
        production(FRAMEWORK_MODULES=[], DEBUG=True)
    with pytest.raises(ValidationError, match="Wildcard CORS_ORIGINS"):
        production(FRAMEWORK_MODULES=[], CORS_ORIGINS="*")
    with pytest.raises(ValidationError, match="CORS"):
        production(FRAMEWORK_MODULES=[], CORS_ORIGINS="*", CORS_ALLOW_CREDENTIALS=True)
    with pytest.raises(ValidationError, match="CORS_ALLOW_CREDENTIALS"):  # credentialed wildcard: every environment
        Settings(_env_file=None, ENVIRONMENT="development", CORS_ORIGINS="*", CORS_ALLOW_CREDENTIALS=True)


def test_database_only_production_requires_database_credentials_not_a_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):
        production(FRAMEWORK_MODULES=["database"])
    assert production(FRAMEWORK_MODULES=["database"], DATABASE_PASSWORD=SecretStr("pw")).is_production  # weak JWT is fine
    assert production(FRAMEWORK_MODULES=["database"], DATABASE_URL=SecretStr("postgresql://u:p@h/db")).is_production


def test_auth_production_requires_database_credentials_and_a_secure_secret() -> None:
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):  # database comes in as a required dependency
        production(FRAMEWORK_MODULES=["auth"], JWT_SECRET_KEY=STRONG)
    with pytest.raises(ValidationError, match="Insecure default JWT_SECRET_KEY"):
        production(FRAMEWORK_MODULES=["auth"], DATABASE_PASSWORD=SecretStr("pw"))
    assert production(FRAMEWORK_MODULES=["auth"], DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG).is_production


def test_other_modules_do_not_pull_in_secrets_they_do_not_use() -> None:
    assert production(FRAMEWORK_MODULES=["cache"]).is_production
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):  # scheduler requires the database
        production(FRAMEWORK_MODULES=["scheduler"])


def test_legacy_production_behaviour_is_unchanged() -> None:
    assert production(DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG).FRAMEWORK_MODULES is None
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD|Insecure"):
        production()  # weak secret and no password: refused exactly as before
    with pytest.raises(ValidationError, match="Insecure default JWT_SECRET_KEY"):
        production(DATABASE_PASSWORD=SecretStr("pw"))
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):
        production(JWT_SECRET_KEY=STRONG)
    assert production(DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG).is_production
    with pytest.raises(ValidationError, match="DEBUG must be disabled"):
        production(DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG, DEBUG=True)
    # the *_ENABLED flags still decide the active modules in legacy mode
    assert production(DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG, QUEUE_ENABLED=True).QUEUE_ENABLED


def test_unresolvable_module_list_is_validated_strictly_then_reported_by_activation() -> None:
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):
        production(FRAMEWORK_MODULES=["nope"], JWT_SECRET_KEY=STRONG)  # never weaker than legacy
    settings = production(FRAMEWORK_MODULES=["nope"], DATABASE_PASSWORD=SecretStr("pw"), JWT_SECRET_KEY=STRONG)
    from fastapi_modular_framework.framework.modules import UnknownModuleError

    with pytest.raises(UnknownModuleError):
        create_application(settings)


def test_non_production_environments_are_unaffected() -> None:
    assert Settings(_env_file=None, ENVIRONMENT="development", FRAMEWORK_MODULES=["auth"]).ENVIRONMENT == "development"


def test_validation_does_not_mutate_settings_or_import_providers() -> None:
    code = """
        import sys
        from fastapi_modular_framework.core.config import Settings
        s = Settings(_env_file=None, ENVIRONMENT="production", DEBUG=False, FRAMEWORK_MODULES=[])
        print(s.FRAMEWORK_MODULES, [m for m in sys.modules if m.startswith(("fastapi_modular_framework.providers", "sqlalchemy", "fastapi_modular_framework.models"))])
    """
    out = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + textwrap.dedent(code)],
                         cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert out.returncode == 0, out.stderr[-1500:]
    assert out.stdout.strip().endswith("[] []")


# --------------------------------------------------------------- generated env resolution
@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return ProjectGenerator(tmp_path_factory.mktemp("envproj")).generate("BlogAPI").target


ENV_FILE_NAMES = (".env", ".env.development", ".env.production", ".env.staging", ".env.testing")


def run_in(
    project: Path,
    code: str,
    *,
    files: dict[str, str | bytes] | None = None,
    env: dict[str, str] | None = None,
    root: Path | None = None,
) -> object:
    """Run ``code`` (printing one JSON line) in the generated project; ``files`` are written into ``root``
    (default: the project itself). ``ROOT`` is available to the code. The environment is isolated."""
    where = root or project
    for name in ENV_FILE_NAMES:
        (where / name).unlink(missing_ok=True)
        (project / name).unlink(missing_ok=True)  # never leak files between tests (the project's own .env is exported on import)
    for name, content in (files or {}).items():
        (where / name).write_bytes(content if isinstance(content, bytes) else content.encode())
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("FRAMEWORK_", "DATABASE_", "JWT_", "APP_", "API_", "ENVIRONMENT", "DEBUG"))}
    # FRAMEWORK_MODULES=[] as a real variable keeps the framework's own import-time settings core-only
    clean.update({"FRAMEWORK_PATH": str(ROOT), "FRAMEWORK_MODULES": "[]", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    script = f"import sys, json; from pathlib import Path; ROOT = Path({str(where)!r}); sys.path.insert(0, {str(project)!r})\n" + textwrap.dedent(code)
    result = subprocess.run([sys.executable, "-c", script], cwd=project, env=clean, capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-2500:]
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    return tmp_path


FILES_CODE = """
    from config.settings import resolve_env_files, resolve_environment
    print(json.dumps([resolve_environment(ROOT), [p.name for p in resolve_env_files(ROOT)]]))
"""


def test_environment_from_the_process_environment(project: Path, scratch: Path) -> None:
    assert run_in(project, FILES_CODE, env={"ENVIRONMENT": "staging"}, root=scratch) == ["staging", [".env", ".env.staging"]]


def test_environment_from_dotenv_selects_the_matching_file(project: Path, scratch: Path) -> None:
    assert run_in(project, FILES_CODE, files={".env": "ENVIRONMENT=production\n"}, root=scratch) == ["production", [".env", ".env.production"]]
    assert run_in(project, FILES_CODE, files={".env": "ENVIRONMENT=development\n"}, root=scratch) == ["development", [".env", ".env.development"]]


def test_default_environment_is_development(project: Path, scratch: Path) -> None:
    assert run_in(project, FILES_CODE, root=scratch) == ["development", [".env", ".env.development"]]


def test_process_environment_beats_dotenv_for_file_selection(project: Path, scratch: Path) -> None:
    result = run_in(project, FILES_CODE, files={".env": "ENVIRONMENT=production\n"}, env={"ENVIRONMENT": "testing"}, root=scratch)
    assert result == ["testing", [".env", ".env.testing"]]


@pytest.mark.parametrize(
    "line,expected",
    [
        ('ENVIRONMENT="production"', "production"),
        ("ENVIRONMENT='staging'", "staging"),
        ("export ENVIRONMENT=production", "production"),
        ("ENVIRONMENT=production  # live", "production"),
        ("ENVIRONMENT = Production", "production"),
        ("ENVIRONMENT=", "development"),
    ],
)
def test_dotenv_syntax_variants(project: Path, scratch: Path, line: str, expected: str) -> None:
    assert run_in(project, FILES_CODE, files={".env": f"# comment\nAPP_NAME=x\n{line}\n"}, root=scratch)[0] == expected


def test_last_assignment_in_dotenv_wins(project: Path, scratch: Path) -> None:
    assert run_in(project, FILES_CODE, files={".env": "ENVIRONMENT=staging\nENVIRONMENT=production\n"}, root=scratch)[0] == "production"


@pytest.mark.parametrize("bad", ["../../etc/passwd", "prod/uction", "x" * 80, "has space", "a;rm -rf", "Prod.uction", "1abc"])
def test_malformed_environment_never_becomes_a_file_name(project: Path, scratch: Path, bad: str) -> None:
    assert run_in(project, FILES_CODE, files={".env": f"ENVIRONMENT={bad}\n"}, root=scratch) == [None, [".env"]]


def test_dotenv_that_is_not_text_is_ignored_for_selection(project: Path, scratch: Path) -> None:
    assert run_in(project, FILES_CODE, files={".env": b"\xff\xfe\x00garbage"}, root=scratch) == ["development", [".env", ".env.development"]]


def test_malformed_dotenv_lines_are_ignored_for_selection(project: Path, scratch: Path) -> None:
    junk = "this is not\n=== an env file\n\n  \nKEY\nENVIRONMENT\nENVIRONMENT=staging\n"
    assert run_in(project, FILES_CODE, files={".env": junk}, root=scratch)[0] == "staging"


SETTINGS_CODE = """
    from config.settings import ProjectSettings, resolve_env_files, _require_text_files
    files = resolve_env_files(ROOT)
    _require_text_files(files)
    s = ProjectSettings(_env_file=files)
    print(json.dumps({"env": s.ENVIRONMENT, "app": s.APP_NAME, "db_set": bool(s.DATABASE_PASSWORD.get_secret_value()),
                      "prefix": s.API_PREFIX, "debug": s.DEBUG}))
"""


def test_environment_file_overrides_dotenv_and_core_only_production_loads(project: Path, scratch: Path) -> None:
    files = {".env": "ENVIRONMENT=production\nAPP_NAME=Base\nAPI_PREFIX=/v1\n", ".env.production": "APP_NAME=Prod\n"}
    result = run_in(project, SETTINGS_CODE, files=files, root=scratch)
    assert result == {"env": "production", "app": "Prod", "db_set": False, "prefix": "/v1", "debug": False}


def test_production_file_values_are_loaded(project: Path, scratch: Path) -> None:
    files = {".env": "ENVIRONMENT=production\n", ".env.production": "DATABASE_PASSWORD=test-only-not-real\nAPP_NAME=Prod\n"}
    assert run_in(project, SETTINGS_CODE, files=files, root=scratch)["db_set"] is True


def test_development_file_is_selected_for_development(project: Path, scratch: Path) -> None:
    files = {".env": "ENVIRONMENT=development\nAPP_NAME=Base\n", ".env.development": "APP_NAME=Dev\n", ".env.production": "APP_NAME=Prod\n"}
    assert run_in(project, SETTINGS_CODE, files=files, root=scratch)["app"] == "Dev"


def test_real_environment_variables_always_win(project: Path, scratch: Path) -> None:
    files = {".env": "ENVIRONMENT=production\nAPP_NAME=Base\n", ".env.production": "APP_NAME=Prod\n"}
    assert run_in(project, SETTINGS_CODE, files=files, env={"APP_NAME": "FromProcess"}, root=scratch)["app"] == "FromProcess"
    result = run_in(project, SETTINGS_CODE, files={".env": "ENVIRONMENT=production\n", ".env.staging": "APP_NAME=Staging\n"}, env={"ENVIRONMENT": "staging"}, root=scratch)
    assert result["env"] == "staging" and result["app"] == "Staging"


def test_missing_environment_specific_file_is_fine(project: Path, scratch: Path) -> None:
    assert run_in(project, SETTINGS_CODE, files={".env": "ENVIRONMENT=staging\nAPP_NAME=Base\n"}, root=scratch)["app"] == "Base"
    assert run_in(project, SETTINGS_CODE, root=scratch)["app"] == "Blog API"  # no files at all


def test_malformed_but_text_environment_file_is_tolerated(project: Path, scratch: Path) -> None:
    garbage = "this is not\n=== an env file\n\n  \nKEY\nAPP_NAME=Ok\n"
    assert run_in(project, SETTINGS_CODE, files={".env": garbage}, root=scratch)["app"] == "Ok"


def test_undecodable_environment_file_is_reported_without_leaking_content(project: Path, scratch: Path) -> None:
    code = """
        from config.settings import resolve_env_files, _require_text_files
        try:
            _require_text_files(resolve_env_files(ROOT))
        except ValueError as exc:
            print(json.dumps(str(exc)))
    """
    message = run_in(project, code, files={".env.development": b"\xff\xfe\x00SECRET=hunter2\xff"}, root=scratch)
    assert message == "Environment file '.env.development' is not readable UTF-8 text."


def test_invalid_environment_name_is_rejected_by_settings(project: Path, scratch: Path) -> None:
    code = """
        from config.settings import ProjectSettings, resolve_env_files
        try:
            ProjectSettings(_env_file=resolve_env_files(ROOT))
        except Exception as exc:
            print(json.dumps(type(exc).__name__))
    """
    assert run_in(project, code, files={".env": "ENVIRONMENT=../../x\n"}, root=scratch) == "ValidationError"


def test_process_environment_selects_the_file_the_framework_also_loads(project: Path) -> None:
    """ENVIRONMENT only in .env: the settings module publishes it so the framework picks the same file."""
    code = """
        import os
        from config.settings import get_project_settings
        s = get_project_settings()
        print(json.dumps([os.environ.get("ENVIRONMENT"), s.ENVIRONMENT, s.APP_NAME]))
    """
    files = {".env": "ENVIRONMENT=production\n", ".env.production": "APP_NAME=Prod\n"}
    assert run_in(project, code, files=files) == ["production", "production", "Prod"]


def test_a_real_environment_variable_is_never_overwritten_by_dotenv(project: Path) -> None:
    code = """
        import os
        from config.settings import get_project_settings
        print(json.dumps([os.environ.get("ENVIRONMENT"), get_project_settings().ENVIRONMENT]))
    """
    assert run_in(project, code, files={".env": "ENVIRONMENT=production\n"}, env={"ENVIRONMENT": "testing"}) == ["testing", "testing"]


def test_paths_are_resolved_from_the_project_directory_not_the_working_directory(project: Path, tmp_path: Path) -> None:
    (project / ".env").write_text("ENVIRONMENT=staging\n")
    script = (f"import sys, json; sys.path.insert(0, {str(project)!r})\nfrom config.settings import resolve_env_files\n"
              "print(json.dumps([str(p) for p in resolve_env_files()]))")
    env = {k: v for k, v in os.environ.items() if k != "ENVIRONMENT"} | {"FRAMEWORK_PATH": str(ROOT), "FRAMEWORK_MODULES": "[]"}
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, check=False)
    assert json.loads(result.stdout.strip().splitlines()[-1]) == [str(project / ".env"), str(project / ".env.staging")], result.stderr[-800:]
    (project / ".env").unlink()


def test_no_third_party_dependency_was_added(project: Path) -> None:
    text = (project / "config" / "settings.py").read_text()
    imports = {line.split()[1].split(".")[0] for line in text.splitlines() if line.startswith(("import ", "from "))}
    assert imports <= {"functools", "os", "pathlib", "re", "typing", "config", "fastapi_modular_framework", "pydantic_settings"}


def test_generated_core_only_application_starts_in_production(project: Path) -> None:
    """End to end: ENVIRONMENT=production only in .env, no database credentials, no JWT secret."""
    code = """
        from fastapi.testclient import TestClient
        from blog_api.main import app
        with TestClient(app) as client:
            print(json.dumps([client.get("/api/v1/health").status_code, client.get("/api/v1/health/app").json()["environment"],
                              [type(p).__name__ for p in app.state.providers.providers]]))
    """
    files = {".env": "ENVIRONMENT=production\nFRAMEWORK_MODULES=[]\n"}
    assert run_in(project, code, files=files, env={"FRAMEWORK_MODULES": "[]"}) == [200, "production", ["CoreServiceProvider"]]


def test_last_assignment_wins_even_when_it_is_empty(project: Path, scratch: Path) -> None:
    for content in ("ENVIRONMENT=production\nENVIRONMENT=\n", 'ENVIRONMENT=production\nENVIRONMENT=""\n', "ENVIRONMENT=production\nexport ENVIRONMENT=  # none\n"):
        assert run_in(project, FILES_CODE, files={".env": content}, root=scratch) == ["development", [".env", ".env.development"]], content
    # and a later non-empty value still replaces an earlier empty one
    assert run_in(project, FILES_CODE, files={".env": "ENVIRONMENT=\nENVIRONMENT=staging\n"}, root=scratch)[0] == "staging"
