"""Safe settings for test applications.

``make_test_settings`` never reads ``.env`` files and pins every external service to a harmless
default; :func:`assert_safe_settings` then refuses anything that could reach a production database
or a real Redis / SMTP / SMS / push / S3 service (also when it came from environment variables).
"""

from pathlib import Path
from typing import Any

from pydantic import SecretStr

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.testing.exceptions import UnsafeTestEnvironmentError

#: Used to sign test tokens. Deliberately obvious; never a real secret.
TEST_JWT_SECRET = "test-only-jwt-secret-not-for-production-" + "x" * 8
IN_MEMORY_URL = "sqlite:///:memory:"


def make_test_settings(database_url: str | None = None, **overrides: Any) -> Settings:
    """Build :class:`Settings` from explicit values only (``.env`` ignored)."""
    values: dict[str, Any] = {
        "ENVIRONMENT": "testing",
        "DEBUG": False,
        "LOG_FORMAT": "console",
        "JWT_SECRET_KEY": SecretStr(TEST_JWT_SECRET),
        "DATABASE_URL": SecretStr(database_url or IN_MEMORY_URL),
        "CACHE_DRIVER": "memory",
        "QUEUE_ENABLED": False,
        "SCHEDULER_ENABLED": False,
        "NOTIFICATIONS_ENABLED": False,
        "NOTIFICATION_QUEUE_ENABLED": False,
        "STORAGE_ENABLED": False,
        "RATE_LIMIT_ENABLED": False,
        "RATE_LIMIT_DRIVER": "memory",
        "MAIL_DRIVER": "",
        "SMS_DRIVER": "",
        "PUSH_DRIVER": "",
        "STORAGE_S3_BUCKET": "",
        "STORAGE_S3_ACCESS_KEY": SecretStr(""),
        "STORAGE_S3_SECRET_KEY": SecretStr(""),
        "STORAGE_S3_SESSION_TOKEN": SecretStr(""),
        "STORAGE_S3_ENDPOINT": "",
        "STORAGE_S3_PUBLIC_URL": "",
        "PUSH_FCM_CREDENTIALS_FILE": "",
    }
    values.update(overrides)
    if isinstance(values.get("DATABASE_URL"), str):
        values["DATABASE_URL"] = SecretStr(values["DATABASE_URL"])
    return Settings(_env_file=None, **values)


def _production_url(reference: Settings | None) -> str | None:
    """The database the application's *own* settings point at (what a careless test could hit)."""
    from fastapi_modular_framework.core import config

    try:
        return (reference or config.settings).sqlalchemy_database_url
    except Exception:  # noqa: BLE001 - unconfigured settings simply mean there is nothing to protect
        return None


#: Real-cloud credential variables that SDKs read from the process environment on their own.
CLOUD_CREDENTIAL_ENV = (
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE",
    "GOOGLE_APPLICATION_CREDENTIALS", "AZURE_STORAGE_CONNECTION_STRING",
)


def assert_safe_settings(
    settings: Settings, *, allow_external_database: bool = False, reference: Settings | None = None
) -> None:
    """Raise :class:`UnsafeTestEnvironmentError` unless ``settings`` are safe for tests.

    ``reference`` is the application's *original* configuration (the production database and JWT secret to
    protect). It defaults to ``fastapi_modular_framework.core.config.settings``; callers that temporarily replace that object (``run_cli``)
    must pass the original, otherwise the settings under test would be compared with themselves.
    """
    problems: list[str] = []
    if settings.ENVIRONMENT != "testing":
        problems.append("ENVIRONMENT must be 'testing'")

    url = settings.sqlalchemy_database_url
    protected = _production_url(reference)
    if url.startswith("sqlite"):
        if url == protected and ":memory:" not in url:
            problems.append("the database is the same SQLite file the application's own settings use")
    elif not allow_external_database:
        problems.append("only SQLite databases are allowed (pass allow_external_database=True for a dedicated test database)")
    else:
        from sqlalchemy.engine import make_url

        name = (make_url(url).database or "").lower()
        if "test" not in name:
            problems.append("an external test database must have 'test' in its name")
        if url == protected:
            problems.append("the database is the one the application's own settings use")

    from fastapi_modular_framework.core import config

    real_secret = (reference or config.settings).JWT_SECRET_KEY.get_secret_value()
    secret = settings.JWT_SECRET_KEY.get_secret_value()
    if secret == real_secret and secret != TEST_JWT_SECRET:
        problems.append("the JWT secret equals the application's real secret")
    if settings.CACHE_DRIVER == "redis":
        problems.append("CACHE_DRIVER=redis")
    if settings.QUEUE_ENABLED and settings.QUEUE_DRIVER == "redis":
        problems.append("QUEUE_DRIVER=redis")
    if settings.RATE_LIMIT_ENABLED and settings.RATE_LIMIT_DRIVER == "redis":
        problems.append("RATE_LIMIT_DRIVER=redis")
    if settings.SCHEDULER_ENABLED and settings.SCHEDULER_LOCK_DRIVER == "redis":
        problems.append("SCHEDULER_LOCK_DRIVER=redis")
    if settings.MAIL_DRIVER or settings.SMS_DRIVER or settings.PUSH_DRIVER or settings.PUSH_FCM_CREDENTIALS_FILE:
        problems.append("a real MAIL/SMS/PUSH driver is configured (use the fake notification manager)")
    s3_secrets = (settings.STORAGE_S3_ACCESS_KEY, settings.STORAGE_S3_SECRET_KEY, settings.STORAGE_S3_SESSION_TOKEN)
    if (
        settings.STORAGE_S3_BUCKET or settings.STORAGE_S3_ENDPOINT or settings.STORAGE_S3_PUBLIC_URL
        or any(secret_value.get_secret_value() for secret_value in s3_secrets)
    ):
        problems.append("S3 storage or cloud credentials are configured (use FakeStorage)")
    if problems:
        raise UnsafeTestEnvironmentError("Refusing to create a test application: " + "; ".join(problems) + ".")


def temporary_sqlite_url(directory: Path, name: str = "test.db") -> str:
    return f"sqlite:///{directory / name}"
