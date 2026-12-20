"""Phase 2 / task 2.10: ``fastapi-modular check --deploy``."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.services.deploy_check import CHECK_IDS, run_deploy_checks
from fastapi_modular_framework.core.config import Settings, get_settings

runner = CliRunner()
SECRET = "Zx9-very-private-signing-key-0123456789abcdefghij"
DB_PASSWORD = "db-password-that-must-never-leak"
STRONG = {"JWT_SECRET_KEY": SECRET}


@pytest.fixture(autouse=True)
def clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no stray .env
    for key in list(__import__("os").environ):
        if key.split("_")[0] in {"ENVIRONMENT", "JWT", "DEBUG", "CORS", "RATE", "ENABLE", "FRAMEWORK", "CACHE", "SCHEDULER", "DATABASE"}:
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def settings(**kw: object) -> Settings:
    kw.setdefault("FRAMEWORK_MODULES", ["core", "database", "auth"])
    return Settings(_env_file=None, **kw)  # type: ignore[arg-type]


def result(report, check_id: str):  # type: ignore[no-untyped-def]
    return next(c for c in report.checks if c.id == check_id)


def prod(**kw: object) -> Settings:
    base = {"ENVIRONMENT": "production", "DATABASE_URL": "postgresql+psycopg://u:" + DB_PASSWORD + "@db/x",
            "RATE_LIMIT_ENABLED": True, "FRAMEWORK_MODULES": ["core", "database", "auth", "rate_limiting"], **STRONG}
    base.update(kw)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


def test_all_eight_checks_exist() -> None:
    assert CHECK_IDS == ("environment", "jwt_secret", "debug", "docs", "auth_rate_limit", "memory_drivers", "cors", "production_consistency")
    report = run_deploy_checks(settings())
    assert [c.id for c in report.checks] == list(CHECK_IDS)


def test_good_production_config_has_no_failures() -> None:
    report = run_deploy_checks(prod())
    assert report.exit_code == 0
    assert not [c for c in report.checks if c.status == "FAIL"]
    assert [c.id for c in report.checks if c.status == "WARN"] == ["memory_drivers"]


# --- environment -----------------------------------------------------------


def test_environment_development_warns() -> None:
    assert result(run_deploy_checks(settings(ENVIRONMENT="development")), "environment").status == "WARN"


def test_environment_production_passes() -> None:
    assert result(run_deploy_checks(prod()), "environment").status == "PASS"


# --- jwt secret -----------------------------------------------------------


def test_jwt_placeholder_fails_when_not_dev() -> None:
    s = settings(ENVIRONMENT="development")  # allowed to load, placeholder
    assert result(run_deploy_checks(s), "jwt_secret").status == "WARN"
    forced = s.model_copy(update={"ENVIRONMENT": "production"})
    assert result(run_deploy_checks(forced), "jwt_secret").status == "FAIL"


def test_jwt_short_secret_warns() -> None:
    s = prod().model_copy(update={"JWT_SECRET_KEY": __import__("pydantic").SecretStr("short-but-not-a-placeholder-9")})
    assert result(run_deploy_checks(s), "jwt_secret").status == "WARN"


def test_jwt_strong_secret_passes() -> None:
    assert result(run_deploy_checks(prod()), "jwt_secret").status == "PASS"


def test_jwt_not_applicable_without_auth() -> None:
    s = settings(FRAMEWORK_MODULES=["core"])
    c = result(run_deploy_checks(s), "jwt_secret")
    assert c.status == "PASS" and "not applicable" in c.message.lower()


# --- debug / docs / cors ------------------------------------------------------


def test_debug_fail_in_production_warn_elsewhere() -> None:
    dev = settings(DEBUG=True)
    assert result(run_deploy_checks(dev), "debug").status == "WARN"
    assert result(run_deploy_checks(prod().model_copy(update={"DEBUG": True})), "debug").status == "FAIL"
    assert result(run_deploy_checks(prod()), "debug").status == "PASS"


def test_docs_exposed_in_production_warns() -> None:
    assert result(run_deploy_checks(prod()), "docs").status == "PASS"
    assert result(run_deploy_checks(prod(ENABLE_DOCS=True)), "docs").status == "WARN"
    assert result(run_deploy_checks(settings()), "docs").status == "PASS"


def test_cors_checks() -> None:
    assert result(run_deploy_checks(prod()), "cors").status == "PASS"
    assert result(run_deploy_checks(prod(CORS_ORIGINS="https://app.example.com")), "cors").status == "PASS"
    assert result(run_deploy_checks(prod(CORS_ORIGINS="http://app.example.com")), "cors").status == "WARN"
    wild = prod().model_copy(update={"CORS_ORIGINS": "*"})
    assert result(run_deploy_checks(wild), "cors").status == "FAIL"
    assert result(run_deploy_checks(settings(CORS_ORIGINS="*")), "cors").status == "WARN"


# --- rate limiting --------------------------------------------------------------


def test_auth_rate_limit_fail_in_production_warn_elsewhere() -> None:
    off_prod = prod(RATE_LIMIT_ENABLED=False, FRAMEWORK_MODULES=["core", "database", "auth"])
    assert result(run_deploy_checks(off_prod), "auth_rate_limit").status == "FAIL"
    assert run_deploy_checks(off_prod).exit_code == 1
    assert result(run_deploy_checks(settings(ENVIRONMENT="staging", **STRONG)), "auth_rate_limit").status == "WARN"
    assert result(run_deploy_checks(settings()), "auth_rate_limit").status == "WARN"
    assert result(run_deploy_checks(prod()), "auth_rate_limit").status == "PASS"


def test_auth_rate_limit_flag_on_activates_module_and_passes() -> None:
    s = prod(FRAMEWORK_MODULES=["core", "database", "auth"])  # the flag itself activates the module
    assert result(run_deploy_checks(s), "auth_rate_limit").status == "PASS"


def test_auth_rate_limit_not_applicable_without_auth() -> None:
    s = settings(FRAMEWORK_MODULES=["core"])
    assert result(run_deploy_checks(s), "auth_rate_limit").status == "PASS"


# --- memory drivers ---------------------------------------------------------------


def test_memory_drivers_warn_in_production_only() -> None:
    s = prod(FRAMEWORK_MODULES=["core", "database", "auth", "rate_limiting", "cache"])
    c = result(run_deploy_checks(s), "memory_drivers")
    assert c.status == "WARN" and "CACHE_DRIVER" in c.message and "RATE_LIMIT_DRIVER" in c.message
    assert result(run_deploy_checks(settings()), "memory_drivers").status == "PASS"
    pytest.importorskip("redis")
    redis = prod(FRAMEWORK_MODULES=["core", "database", "auth", "rate_limiting", "cache"], CACHE_DRIVER="redis", RATE_LIMIT_DRIVER="redis")
    assert result(run_deploy_checks(redis), "memory_drivers").status == "PASS"


# --- consistency --------------------------------------------------------------------


def test_production_consistency() -> None:
    assert result(run_deploy_checks(prod()), "production_consistency").status == "PASS"
    sqlite = prod(DATABASE_URL="sqlite:///./x.db")
    assert result(run_deploy_checks(sqlite), "production_consistency").status == "WARN"
    debuglog = prod(LOG_LEVEL="DEBUG")
    assert result(run_deploy_checks(debuglog), "production_consistency").status == "WARN"


def test_core_only_project_needs_no_auth_or_database() -> None:
    s = settings(FRAMEWORK_MODULES=["core"])
    report = run_deploy_checks(s)
    assert report.exit_code == 0
    assert result(report, "production_consistency").status == "PASS"


# --- CLI ------------------------------------------------------------------------------


def invoke(*args: str):  # type: ignore[no-untyped-def]
    return runner.invoke(create_cli(), ["check", *args])


def prod_env(monkeypatch: pytest.MonkeyPatch, **extra: str) -> None:
    env = {"ENVIRONMENT": "production", "JWT_SECRET_KEY": SECRET, "DATABASE_URL": f"postgresql+psycopg://u:{DB_PASSWORD}@db/x",
           "FRAMEWORK_MODULES": '["core","database","auth","rate_limiting"]', "RATE_LIMIT_ENABLED": "true",
           **extra}
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_check_requires_deploy_flag() -> None:
    result_ = invoke()
    assert result_.exit_code == 2
    assert "--deploy" in result_.output


def test_cli_human_output_and_exit_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    prod_env(monkeypatch)
    out = invoke("--deploy")
    assert out.exit_code == 0, out.output
    assert "[PASS] jwt_secret" in out.output
    assert SECRET not in out.output and DB_PASSWORD not in out.output


def test_cli_json_output_shape_and_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    prod_env(monkeypatch)
    out = invoke("--deploy", "--json")
    assert out.exit_code == 0
    data = json.loads(out.stdout)
    assert data["environment"] == "production" and data["ok"] is True
    assert [c["id"] for c in data["checks"]] == list(CHECK_IDS)
    assert set(data["summary"]) == {"pass", "warn", "fail"}
    assert SECRET not in out.output and DB_PASSWORD not in out.output


def test_cli_blocking_failure_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    prod_env(monkeypatch, RATE_LIMIT_ENABLED="false", FRAMEWORK_MODULES='["core","database","auth"]')
    out = invoke("--deploy", "--json")
    assert out.exit_code == 1
    data = json.loads(out.stdout)
    assert data["ok"] is False
    assert next(c for c in data["checks"] if c["id"] == "auth_rate_limit")["status"] == "FAIL"


def test_cli_invalid_production_config_is_reported_per_check_without_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    prod_env(monkeypatch, JWT_SECRET_KEY="change-this-placeholder-secret-0123456789", DEBUG="true", CORS_ORIGINS="*")
    out = invoke("--deploy", "--json")
    assert out.exit_code == 1
    data = json.loads(out.stdout)
    by_id = {c["id"]: c["status"] for c in data["checks"]}
    assert by_id["environment"] == "FAIL"
    assert by_id["jwt_secret"] == "FAIL" and by_id["debug"] == "FAIL" and by_id["cors"] == "FAIL"
    assert "change-this-placeholder-secret-0123456789" not in out.output
    assert DB_PASSWORD not in out.output


def test_cli_core_only_project_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FRAMEWORK_MODULES", '["core"]')
    out = invoke("--deploy")
    assert out.exit_code == 0, out.output


def test_cli_registered_in_list() -> None:
    assert "check" in runner.invoke(create_cli(), ["list"]).output
