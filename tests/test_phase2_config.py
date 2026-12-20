"""STEP 9 Phase 2 - tasks 2.3 (placeholder JWT secret) and 2.7 (API docs default)."""

import logging

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings

PLACEHOLDER = "dev-only-change-this-secret-key-at-least-32-chars"
CUSTOM = "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"
AUTH = ["core", "database", "auth"]



@pytest.fixture(autouse=True)
def _enable_framework_loggers():
    """Alembic's fileConfig (run by earlier migration tests) disables pre-existing loggers; re-enable them here."""
    for name, lg in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger) and name.startswith("fastapi_modular_framework"):
            lg.disabled = False
    yield


def build(environment: str, *, secret: str | None = None, **extra: object) -> Settings:
    values: dict[str, object] = {
        "ENVIRONMENT": environment,
        "FRAMEWORK_MODULES": AUTH,
        "DATABASE_URL": "sqlite://",
        "LOG_FORMAT": "console",
    }
    if secret is not None:
        values["JWT_SECRET_KEY"] = secret
    values.update(extra)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


# -- 2.3 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("environment", ["staging", "production"])
def test_placeholder_secret_is_rejected_in_staging_and_production(environment: str) -> None:
    with pytest.raises(ValidationError) as caught:
        build(environment)
    text = str(caught.value)
    assert "JWT_SECRET_KEY" in text
    assert "token_urlsafe" in text  # explains how to configure a secure secret
    assert PLACEHOLDER not in text


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_weak_marker_secret_is_rejected_without_echoing_it(environment: str) -> None:
    weak = "please-change-this-before-going-live-0000000"
    with pytest.raises(ValidationError) as caught:
        build(environment, secret=weak)
    assert weak not in str(caught.value)


@pytest.mark.parametrize("environment", ["development", "testing"])
def test_placeholder_secret_is_allowed_in_development_and_testing(environment: str) -> None:
    assert build(environment).ENVIRONMENT == environment


@pytest.mark.parametrize("environment", ["development", "testing", "staging", "production"])
def test_custom_secret_is_accepted_everywhere(environment: str) -> None:
    extra = {"DATABASE_PASSWORD": "db-pass"} if environment == "production" else {}
    settings = build(environment, secret=CUSTOM, **extra)
    assert settings.JWT_SECRET_KEY.get_secret_value() == CUSTOM


def test_core_only_staging_does_not_need_a_jwt_secret() -> None:
    settings = Settings(_env_file=None, ENVIRONMENT="staging", FRAMEWORK_MODULES=["core"])  # type: ignore[arg-type]
    assert settings.ENVIRONMENT == "staging"


def test_development_with_placeholder_warns_exactly_once(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        create_application(build("development"))
    hits = [r for r in caplog.records if "JWT_SECRET_KEY" in r.getMessage() and r.levelno == logging.WARNING]
    assert len(hits) == 1
    assert PLACEHOLDER not in caplog.text


def test_no_secret_warning_with_a_custom_secret_or_without_auth(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        create_application(build("development", secret=CUSTOM))
        create_application(Settings(_env_file=None, ENVIRONMENT="development", FRAMEWORK_MODULES=["core"]))  # type: ignore[arg-type]
    assert not [r for r in caplog.records if "JWT_SECRET_KEY" in r.getMessage()]


def test_generated_project_settings_share_the_same_validation() -> None:
    """The project's settings subclass the framework's ``Settings`` and do not redefine the secret/docs rules."""
    from pathlib import Path

    import fastapi_modular_framework

    template = Path(fastapi_modular_framework.__file__).parent / "cli" / "templates" / "project" / "settings.py.tpl"
    text = template.read_text()
    assert "class ProjectSettings(Settings)" in text
    assert "JWT_SECRET_KEY" not in text and "ENABLE_DOCS" not in text and "validate_production_security" not in text


def test_generated_env_example_does_not_force_docs_on() -> None:
    from pathlib import Path

    import fastapi_modular_framework

    template = Path(fastapi_modular_framework.__file__).parent / "cli" / "templates" / "project" / "env.example.tpl"
    active = [line for line in template.read_text().splitlines() if line.strip().startswith("ENABLE_DOCS")]
    assert active == []  # an uncommented ENABLE_DOCS=True would re-enable docs in a copied production .env


# -- 2.7 ---------------------------------------------------------------------------------------
def docs_status(settings: Settings) -> list[int]:
    client = TestClient(create_application(settings))
    return [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")]


def core_only(environment: str, **extra: object) -> Settings:
    return Settings(_env_file=None, ENVIRONMENT=environment, FRAMEWORK_MODULES=["core"], **extra)  # type: ignore[arg-type]


def test_docs_are_disabled_by_default_in_production() -> None:
    assert docs_status(core_only("production")) == [404, 404, 404]


def test_explicit_enable_docs_true_enables_them_in_production() -> None:
    assert docs_status(core_only("production", ENABLE_DOCS=True)) == [200, 200, 200]


@pytest.mark.parametrize("environment", ["development", "testing", "staging"])
def test_docs_default_is_unchanged_outside_production(environment: str) -> None:
    assert docs_status(core_only(environment)) == [200, 200, 200]


def test_explicit_enable_docs_false_disables_them_in_development() -> None:
    assert docs_status(core_only("development", ENABLE_DOCS=False)) == [404, 404, 404]


def test_docs_enabled_property_follows_the_same_policy() -> None:
    assert core_only("production").docs_enabled is False
    assert core_only("production", ENABLE_DOCS=True).docs_enabled is True
    assert core_only("development").docs_enabled is True
