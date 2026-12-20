"""Tests for configuration validation and secret hygiene."""

from pydantic import SecretStr, ValidationError
import pytest

from fastapi_modular_framework.core.config import Settings, resolve_env_files
from tests.helpers import make_settings

STRONG_SECRET = SecretStr("9f8e7d6c5b4a3928172635445362718099aabbccddeeff")


def _production(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "ENVIRONMENT": "production",
        "DEBUG": False,
        "DATABASE_PASSWORD": SecretStr("db-password"),
        "JWT_SECRET_KEY": STRONG_SECRET,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_valid_production_settings() -> None:
    assert _production().is_production


def test_production_rejects_debug() -> None:
    with pytest.raises(ValidationError, match="DEBUG must be disabled"):
        _production(DEBUG=True)


def test_production_requires_database_password_or_url() -> None:
    with pytest.raises(ValidationError, match="DATABASE_PASSWORD"):
        _production(DATABASE_PASSWORD=SecretStr(""))
    assert _production(
        DATABASE_PASSWORD=SecretStr(""),
        DATABASE_URL=SecretStr("postgresql+psycopg://u:p@h/db"),
    )


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        _production(CORS_ORIGINS="*")


def test_credentials_with_wildcard_cors_rejected_everywhere() -> None:
    with pytest.raises(ValidationError, match="CORS_ALLOW_CREDENTIALS"):
        make_settings(CORS_ORIGINS="*", CORS_ALLOW_CREDENTIALS=True)


def test_invalid_environment_log_level_and_format_rejected() -> None:
    with pytest.raises(ValidationError):
        make_settings(ENVIRONMENT="qa")
    with pytest.raises(ValidationError):
        make_settings(LOG_LEVEL="LOUD")
    with pytest.raises(ValidationError):
        make_settings(LOG_FORMAT="xml")


def test_cors_origins_parsed_from_comma_separated_string() -> None:
    s = make_settings(CORS_ORIGINS=" https://a.com, https://b.com ,")
    assert s.cors_origins == ["https://a.com", "https://b.com"]
    assert make_settings().cors_origins == []


def test_log_format_auto_depends_on_environment() -> None:
    assert make_settings(LOG_FORMAT="auto").resolved_log_format == "console"
    assert _production(LOG_FORMAT="auto").resolved_log_format == "json"
    assert _production(LOG_FORMAT="console").resolved_log_format == "console"


def test_secrets_never_appear_in_repr_dump_or_summary() -> None:
    s = make_settings(DATABASE_PASSWORD=SecretStr("hunter2-db"))
    blob = repr(s) + str(s.model_dump()) + str(s.safe_summary())
    assert "hunter2-db" not in blob
    assert s.JWT_SECRET_KEY.get_secret_value() not in blob
    assert "hunter2-db" in s.sqlalchemy_database_url  # still usable internally


def test_env_specific_file_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "Production")
    assert [p.name for p in resolve_env_files()] == [".env", ".env.production"]
    monkeypatch.delenv("ENVIRONMENT")
    assert [p.name for p in resolve_env_files()] == [".env", ".env.development"]
