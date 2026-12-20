"""STEP 9 Phase 2 - task 2.8: a second, per-account login bucket and the startup warning (SEC-03)."""

from collections.abc import Iterator
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.testing.application import close_test_application, create_test_application

LOGIN = "/api/v1/auth/login"
SECRET = "k9Zp-q2Vw8Xr4Lm7Ns1Bt6Yc3Hd5Jf0Gx-unit-test-only"



@pytest.fixture(autouse=True)
def _enable_framework_loggers():
    """Alembic's fileConfig (run by earlier migration tests) disables pre-existing loggers; re-enable them here."""
    for name, lg in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger) and name.startswith("fastapi_modular_framework"):
            lg.disabled = False
    yield


@pytest.fixture
def app() -> Iterator[FastAPI]:
    application = create_test_application(
        FRAMEWORK_MODULES=["core", "database", "auth", "rate_limiting"],
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_DEFAULT_LIMIT=1000,
        ARGON2_MEMORY_COST=8192,
        ARGON2_TIME_COST=1,
        ARGON2_PARALLELISM=1,
    )
    yield application
    close_test_application(application)


def from_ip(app: FastAPI, ip: str, **headers: str) -> TestClient:
    return TestClient(app, client=(ip, 50_000), headers=headers)


def attempt(client: TestClient, email: str, password: str = "wrong-password-1") -> int:
    return client.post(LOGIN, json={"email": email, "password": password}).status_code


def test_the_account_bucket_is_shared_across_client_addresses(app: FastAPI) -> None:
    statuses = [attempt(from_ip(app, f"198.51.100.{n}"), "victim@example.com") for n in range(1, 8)]
    assert statuses[:5] == [401] * 5  # five different addresses, one attempt each: no IP bucket is exhausted
    assert statuses[5:] == [429, 429]  # but the account is


def test_the_ip_bucket_is_preserved(app: FastAPI) -> None:
    client = from_ip(app, "203.0.113.9")
    statuses = [attempt(client, f"user{n}@example.com") for n in range(7)]  # a different account every time
    assert statuses[:5] == [401] * 5 and statuses[5:] == [429, 429]


def test_other_accounts_and_addresses_are_not_affected(app: FastAPI) -> None:
    for n in range(6):
        attempt(from_ip(app, f"198.51.100.{n + 1}"), "victim@example.com")
    assert attempt(from_ip(app, "192.0.2.50"), "bystander@example.com") == 401
    assert attempt(from_ip(app, "192.0.2.51"), "victim@example.com") == 429


def test_the_bucket_key_is_the_normalised_address(app: FastAPI) -> None:
    variants = ["Victim@Example.com", "  victim@example.com ", "VICTIM@EXAMPLE.COM", "victim@example.com", "vICtim@example.com"]
    for n, email in enumerate(variants):
        assert attempt(from_ip(app, f"198.51.100.{n + 1}"), email) == 401
    assert attempt(from_ip(app, "198.51.100.99"), " Victim@example.com") == 429


def test_forwarded_headers_are_not_trusted_for_either_bucket(app: FastAPI) -> None:
    peer = "203.0.113.20"
    statuses = [attempt(from_ip(app, peer, **{"X-Forwarded-For": f"10.0.0.{n}"}), f"u{n}@example.com") for n in range(7)]
    assert statuses[:5] == [401] * 5 and statuses[5:] == [429, 429]  # spoofing the header buys no fresh IP bucket
    spoof = [attempt(from_ip(app, f"198.51.100.{n + 1}", **{"X-Forwarded-For": "1.2.3.4"}), "victim2@example.com") for n in range(6)]
    assert spoof[-1] == 429  # nor does it split the account bucket


def test_unknown_and_invalid_addresses_are_handled_safely(app: FastAPI) -> None:
    client = from_ip(app, "198.51.100.200")
    assert client.post(LOGIN, json={"email": "not-an-email", "password": "x"}).status_code == 422  # rejected before any bucket
    assert client.post(LOGIN, json={"password": "x"}).status_code == 422
    assert client.post(LOGIN, json={"email": "ghost@example.com"}).status_code == 422
    statuses = [attempt(from_ip(app, f"198.51.100.{n + 1}"), "ghost@example.com") for n in range(6)]
    assert statuses == [401] * 5 + [429]  # a non-existent account is limited exactly like a real one


def test_the_denial_is_a_normal_429_without_leaking_the_address(app: FastAPI) -> None:
    for n in range(5):
        attempt(from_ip(app, f"198.51.100.{n + 1}"), "victim@example.com")
    response = from_ip(app, "198.51.100.77").post(LOGIN, json={"email": "victim@example.com", "password": "x"})
    assert response.status_code == 429 and response.json()["error_code"] == "TOO_MANY_REQUESTS"
    assert "victim@example.com" not in response.text and "Retry-After" in response.headers


def test_the_key_never_contains_the_raw_address(app: FastAPI) -> None:
    from fastapi_modular_framework.rate_limiting.dependencies import account_key
    from fastapi_modular_framework.rate_limiting.manager import RateLimitManager

    manager = app.state.container.resolve(RateLimitManager)
    key = account_key(manager, "login", "Victim@Example.com")
    assert "victim" not in key.lower() and key.startswith(f"{manager.prefix}:rate_limit:login:")
    assert key == account_key(manager, "login", " victim@example.com ")


def test_disabled_rate_limiting_never_limits_logins() -> None:
    application = create_test_application(FRAMEWORK_MODULES=["core", "database", "auth"], ARGON2_MEMORY_COST=8192, ARGON2_TIME_COST=1, ARGON2_PARALLELISM=1)
    try:
        client = TestClient(application)
        assert {attempt(client, "victim@example.com") for _ in range(8)} == {401}
    finally:
        close_test_application(application)


# -- startup warning -------------------------------------------------------------------------------
def build(*modules: str, environment: str = "development", **extra: object) -> Settings:
    values = {"ENVIRONMENT": environment, "FRAMEWORK_MODULES": list(modules), "DATABASE_URL": "sqlite://", "JWT_SECRET_KEY": SECRET}
    values.update(extra)
    if environment == "production":
        values.setdefault("DATABASE_PASSWORD", "x")
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and "RATE_LIMIT_ENABLED" in r.getMessage()]


@pytest.mark.parametrize("environment", ["development", "staging", "production"])
def test_startup_warns_once_when_auth_is_active_and_rate_limiting_is_off(caplog: pytest.LogCaptureFixture, environment: str) -> None:
    with caplog.at_level(logging.WARNING):
        create_application(build("core", "database", "auth", environment=environment))
    found = warnings(caplog)
    assert len(found) == 1 and "login" in found[0].lower() and SECRET not in caplog.text


def test_no_warning_when_rate_limiting_is_on_or_auth_is_off(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        create_application(build("core", "database", "auth", "rate_limiting", RATE_LIMIT_ENABLED=True))
        create_application(build("core"))
        create_application(build("core", "database"))
    assert warnings(caplog) == []


def test_rate_limiting_is_not_enabled_automatically() -> None:
    assert build("core", "database", "auth").RATE_LIMIT_ENABLED is False
    assert Settings(_env_file=None).RATE_LIMIT_ENABLED is False  # type: ignore[arg-type]
